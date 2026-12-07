"""Watchman / Security Officer — visitor register and student movement log."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    GradeDefinition, Notification, OpsRole, SchoolBranding, Student,
    SupportStaffProfile, User,
)
from portal.notifications import notify

from .models import (
    LeaveOutSheet, MovementCorrection, StudentMovement, Visitor,
)
from .permissions import ops_required
from .views import _student_json

DUPLICATE_WINDOW = timedelta(minutes=5)


def _gate_home():
    return redirect('staffops:dashboard')


# ----------------------------------------------------------------------
# Visitor register
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.WATCHMAN)
def visitor_list(request):
    school = request.user.school
    inside = Visitor.objects.filter(school=school, time_out__isnull=True)
    day = parse_date(request.GET.get('date', '') or '')
    history = Visitor.objects.filter(school=school, time_out__isnull=False)
    if day:
        history = history.filter(time_in__date=day)
    else:
        history = history.filter(time_in__date=timezone.localdate())
    q = request.GET.get('q', '').strip()
    if q:
        history = history.filter(Q(full_name__icontains=q) | Q(phone__icontains=q)
                                 | Q(person_visiting__icontains=q) | Q(vehicle_reg__icontains=q))
    return render(request, 'staffops/gate_visitors.html', {
        'inside': inside, 'history': history[:300], 'q': q, 'date': day,
        'active': 'ops_visitors',
    })


@login_required
@ops_required(OpsRole.WATCHMAN)
def visitor_checkin(request):
    if request.method == 'POST':
        full_name = request.POST.get('full_name', '').strip()
        purpose = request.POST.get('purpose', '').strip()
        person_visiting = request.POST.get('person_visiting', '').strip()
        if not (full_name and purpose and person_visiting):
            messages.error(request, 'Visitor name, host and purpose are required.')
        else:
            visitor = Visitor.objects.create(
                school=request.user.school,
                full_name=full_name,
                phone=request.POST.get('phone', '').strip(),
                id_number=request.POST.get('id_number', '').strip(),
                person_visiting=person_visiting,
                purpose=purpose,
                vehicle_reg=request.POST.get('vehicle_reg', '').strip(),
                remarks=request.POST.get('remarks', '').strip(),
                recorded_by=request.user,
            )
            log_activity(request, f'Visitor check-in: {visitor.full_name}', category='CREATE')
            messages.success(request, f'{visitor.full_name} checked in at {timezone.localtime(visitor.time_in):%H:%M}.')
            return redirect('staffops:gate_visitors')
    return render(request, 'staffops/gate_visitor_form.html', {'active': 'ops_visitors'})


@login_required
@require_POST
@ops_required(OpsRole.WATCHMAN)
def visitor_checkout(request, pk):
    visitor = get_object_or_404(Visitor, pk=pk, school=request.user.school)
    if visitor.time_out is not None:
        messages.info(request, f'{visitor.full_name} was already checked out.')
    else:
        visitor.time_out = timezone.now()
        visitor.checked_out_by = request.user
        visitor.save(update_fields=['time_out', 'checked_out_by'])
        log_activity(request, f'Visitor check-out: {visitor.full_name}', category='UPDATE')
        messages.success(request, f'{visitor.full_name} checked out at {timezone.localtime(visitor.time_out):%H:%M}.')
    return redirect('staffops:gate_visitors')


# ----------------------------------------------------------------------
# Student movement register
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.WATCHMAN)
def movement_register(request):
    """Record a student entering or leaving — searchable picker + direction."""
    school = request.user.school
    preselect = None
    student = None
    auth_sheet = None
    last_direction = None

    sid = request.GET.get('student') or request.POST.get('student_id')
    if sid:
        student = Student.objects.filter(
            pk=sid, school=school, is_alumni=False, is_removed=False
        ).select_related('grade', 'stream').first()
        if student:
            preselect = _student_json(student)
            auth_sheet = LeaveOutSheet.active_for_student(student)
            last = (StudentMovement.objects.filter(school=school, student=student)
                    .order_by('-timestamp').first())
            last_direction = last.direction if last else None

    if request.method == 'POST':
        direction = request.POST.get('direction')
        remarks = request.POST.get('remarks', '').strip()
        override = request.POST.get('override') == '1'

        if not student:
            messages.error(request, 'Pick a student first.')
        elif direction not in StudentMovement.Direction.values:
            messages.error(request, 'Choose Entering or Leaving.')
        else:
            dup = StudentMovement.objects.filter(
                school=school, student=student, direction=direction,
                timestamp__gte=timezone.now() - DUPLICATE_WINDOW,
            ).exists()
            if dup:
                messages.warning(
                    request,
                    f'{student.first_name} was already recorded {dict(StudentMovement.Direction.choices)[direction].lower()} a few minutes ago — duplicate ignored.')
                return redirect(f"{request.path}?student={student.pk}")

            if direction == StudentMovement.Direction.OUT and not auth_sheet and not override:
                messages.warning(
                    request,
                    f'No approved leave-out sheet covers {student.first_name} right now. '
                    'Confirm below to release anyway (admins will be notified).')
                return render(request, 'staffops/gate_movement.html', {
                    'preselect': preselect, 'auth_sheet': auth_sheet,
                    'last_direction': last_direction,
                    'need_override': True, 'direction': direction, 'remarks': remarks,
                    'active': 'ops_movement',
                })

            mv = StudentMovement.objects.create(
                school=school, student=student, direction=direction,
                leave_out=auth_sheet if direction == StudentMovement.Direction.OUT else None,
                no_authorization_override=(
                    direction == StudentMovement.Direction.OUT and not auth_sheet),
                remarks=remarks, recorded_by=request.user,
            )

            if direction == StudentMovement.Direction.OUT:
                if auth_sheet:
                    auth_sheet.status = LeaveOutSheet.Status.RELEASED
                    auth_sheet.released_by = request.user
                    auth_sheet.released_at = timezone.now()
                    auth_sheet.save(update_fields=['status', 'released_by', 'released_at', 'updated_at'])
                else:
                    _notify_unauthorized_exit(request, student, mv)
            else:
                _mark_returned(request, student)

            log_activity(
                request,
                f'Student movement: {student.first_name} {student.last_name} '
                f'({student.admission_number}) {direction}'
                + (' — OVERRIDE, no leave-out' if mv.no_authorization_override else ''),
                category='CREATE')
            messages.success(
                request,
                f'{student.first_name} {student.last_name} recorded '
                f'{"entering" if direction == "IN" else "leaving"} at {timezone.localtime(mv.timestamp):%H:%M}.')
            return redirect('staffops:gate_movement')

    return render(request, 'staffops/gate_movement.html', {
        'preselect': preselect, 'auth_sheet': auth_sheet,
        'last_direction': last_direction, 'active': 'ops_movement',
    })


def _notify_unauthorized_exit(request, student, movement):
    secretaries = SupportStaffProfile.objects.filter(
        school=request.user.school, ops_role=OpsRole.SECRETARY,
        revoked_at__isnull=True).select_related('user')
    admins = User.objects.filter(school=request.user.school, role=User.Role.ADMIN)
    notify(
        request.user.school, list(secretaries) + list(admins),
        title='Student left without leave-out authorization',
        body=(f'{student.first_name} {student.last_name} ({student.admission_number}) '
              f'was released at the gate by {request.user.get_full_name() or request.user.username} '
              'with no approved leave-out sheet.'),
        kind=Notification.Kind.GENERIC,
        dedupe_key=f'unauth-exit-{movement.pk}', actor=request.user)


def _mark_returned(request, student):
    sheet = (LeaveOutSheet.objects.filter(
        student=student, status=LeaveOutSheet.Status.RELEASED)
        .order_by('-released_at').first())
    if sheet:
        sheet.status = LeaveOutSheet.Status.RETURNED
        sheet.returned_at = timezone.now()
        sheet.save(update_fields=['status', 'returned_at', 'updated_at'])


# ----------------------------------------------------------------------
# Movement history & reports
# ----------------------------------------------------------------------

def _current_status(school):
    """Latest movement per student → who's inside / outside right now."""
    from django.db.models import OuterRef, Subquery
    latest = (StudentMovement.objects.filter(school=school, student=OuterRef('student'))
              .order_by('-timestamp', '-pk'))
    moves = (StudentMovement.objects.filter(school=school, pk=Subquery(latest.values('pk')[:1]))
             .select_related('student', 'student__grade', 'student__stream', 'recorded_by')
             .order_by('student__first_name', 'student__last_name'))
    inside, outside = [], []
    for mv in moves:
        (inside if mv.direction == StudentMovement.Direction.IN else outside).append(mv)
    return inside, outside


@login_required
@ops_required(OpsRole.WATCHMAN, OpsRole.SECRETARY)
def movement_history(request):
    school = request.user.school
    day = parse_date(request.GET.get('date', '') or '') or timezone.localdate()
    direction = request.GET.get('direction', '')
    grade_id = request.GET.get('grade', '')
    q = request.GET.get('q', '').strip()

    moves = (StudentMovement.objects.filter(school=school, timestamp__date=day)
             .select_related('student', 'student__grade', 'student__stream', 'recorded_by'))
    if direction in StudentMovement.Direction.values:
        moves = moves.filter(direction=direction)
    if grade_id:
        moves = moves.filter(student__grade_id=grade_id)
    if q:
        moves = moves.filter(Q(student__first_name__icontains=q)
                             | Q(student__last_name__icontains=q)
                             | Q(student__admission_number__icontains=q))
    moves = moves[:500]

    inside, outside = _current_status(school)
    return render(request, 'staffops/gate_history.html', {
        'moves': moves, 'date': day, 'direction': direction, 'q': q,
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'grade_id': grade_id,
        'inside_count': len(inside), 'outside_count': len(outside),
        'in_today': sum(1 for m in moves if m.direction == 'IN'),
        'out_today': sum(1 for m in moves if m.direction == 'OUT'),
        'active': 'ops_history',
    })


@login_required
@ops_required(OpsRole.WATCHMAN, OpsRole.SECRETARY)
def movement_present(request):
    """Live inside/outside board derived from each student's latest movement."""
    inside, outside = _current_status(request.user.school)
    return render(request, 'staffops/gate_present.html', {
        'inside': inside, 'outside': outside,
        'active': 'ops_history',
    })


@login_required
@ops_required(OpsRole.WATCHMAN, OpsRole.SECRETARY)
def movement_print(request):
    """Printable daily movement report."""
    school = request.user.school
    day = parse_date(request.GET.get('date', '') or '') or timezone.localdate()
    moves = (StudentMovement.objects.filter(school=school, timestamp__date=day)
             .select_related('student', 'student__grade', 'student__stream', 'recorded_by')
             .order_by('timestamp'))
    return render(request, 'staffops/gate_print.html', {
        'moves': moves, 'date': day, 'school': school,
        'branding': SchoolBranding.objects.filter(school=school).first(),
        'now': timezone.localtime(),
    })


# ----------------------------------------------------------------------
# Movement corrections — ADMIN only, audited
# ----------------------------------------------------------------------

@login_required
def movement_correct(request, pk):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: only administrators can correct movement records.')
        return redirect('staffops:movement_history')
    movement = get_object_or_404(
        StudentMovement.objects.select_related('student'), pk=pk, school=request.user.school)

    if request.method == 'POST':
        field = request.POST.get('field')
        new_value = request.POST.get('new_value', '').strip()
        reason = request.POST.get('reason', '').strip()
        if not reason:
            messages.error(request, 'A reason is required for every correction.')
        elif field == 'timestamp':
            parsed = parse_datetime(new_value)
            if not parsed:
                messages.error(request, 'Enter a valid date & time.')
            else:
                if timezone.is_naive(parsed):
                    parsed = timezone.make_aware(parsed)
                MovementCorrection.objects.create(
                    school=request.user.school, movement=movement, field='timestamp',
                    old_value=movement.timestamp.isoformat(), new_value=parsed.isoformat(),
                    reason=reason, corrected_by=request.user)
                if movement.original_timestamp is None:
                    movement.original_timestamp = movement.timestamp
                movement.timestamp = parsed
                movement.timestamp_adjusted = True
                movement.save(update_fields=['original_timestamp', 'timestamp',
                                             'timestamp_adjusted'])
                log_activity(request, f'Corrected movement #{movement.pk} timestamp → {parsed:%Y-%m-%d %H:%M} ({reason})', category='UPDATE')
                messages.success(request, 'Timestamp corrected.')
        elif field == 'direction':
            if new_value not in StudentMovement.Direction.values:
                messages.error(request, 'Invalid direction.')
            else:
                MovementCorrection.objects.create(
                    school=request.user.school, movement=movement, field='direction',
                    old_value=movement.direction, new_value=new_value,
                    reason=reason, corrected_by=request.user)
                movement.direction = new_value
                movement.save(update_fields=['direction'])
                log_activity(request, f'Corrected movement #{movement.pk} direction → {new_value} ({reason})', category='UPDATE')
                messages.success(request, 'Direction corrected.')
        elif field == 'remarks':
            MovementCorrection.objects.create(
                school=request.user.school, movement=movement, field='remarks',
                old_value=movement.remarks, new_value=new_value,
                reason=reason, corrected_by=request.user)
            movement.remarks = new_value
            movement.save(update_fields=['remarks'])
            log_activity(request, f'Corrected movement #{movement.pk} remarks ({reason})', category='UPDATE')
            messages.success(request, 'Remarks corrected.')
        return redirect('staffops:movement_history')

    return render(request, 'staffops/gate_correct.html', {
        'movement': movement,
        'corrections': movement.corrections.all()[:20],
    })
