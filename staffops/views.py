"""Staffops core: role router, per-role dashboards, leave-out sheets."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    OpsRole, SchoolBranding, Student, SupportStaffProfile, User, Newsletter,
)

from .models import (
    InventoryItem, LeaveOutSheet, ShortageRequest, StudentMovement, Visitor,
)
from .permissions import can_leaveout, ops_required, ops_role


# ----------------------------------------------------------------------
# Role router & dashboards
# ----------------------------------------------------------------------

@login_required
def home(request):
    """Send each signed-in user to the dashboard for their assigned ops role."""
    user = request.user
    if user.role != User.Role.SUPPORT_STAFF:
        return redirect('portal:dashboard')
    role = ops_role(user)
    if not role:
        messages.info(request, "No operations role has been assigned to you yet. Contact your administrator.")
        return redirect('portal:support_staff_home')
    return redirect('staffops:dashboard')


@login_required
def dashboard(request):
    """The single support-staff dashboard, rendered per assigned ops role."""
    role = ops_role(request.user)
    if request.user.role != User.Role.SUPPORT_STAFF or not role:
        if request.user.role == User.Role.ADMIN:
            return redirect('staffops:admin_dashboard')
        messages.info(request, "No operations role has been assigned to you yet.")
        return redirect('portal:support_staff_home')

    ctx = {'ops_role': role, 'ops_role_label': OpsRole(role).label, 'active': 'ops'}
    today = timezone.localdate()
    school = request.user.school

    if role == OpsRole.SECRETARY:
        ctx.update(
            draft_newsletters=Newsletter.objects.filter(school=school, is_published=False, is_archived=False).count(),
            published_newsletters=Newsletter.live_qs(school).count(),
            pending_leaveouts=LeaveOutSheet.objects.filter(school=school, status=LeaveOutSheet.Status.PENDING).count(),
            out_today=LeaveOutSheet.objects.filter(school=school, status=LeaveOutSheet.Status.RELEASED).count(),
            recent_leaveouts=LeaveOutSheet.objects.filter(school=school).select_related('student')[:6],
            recent_newsletters=Newsletter.objects.filter(school=school, is_archived=False)[:6],
        )
    elif role == OpsRole.WATCHMAN:
        ctx.update(
            visitors_inside=Visitor.objects.filter(school=school, time_out__isnull=True).select_related()[:10],
            visitors_inside_count=Visitor.objects.filter(school=school, time_out__isnull=True).count(),
            in_today=StudentMovement.objects.filter(school=school, direction=StudentMovement.Direction.IN, timestamp__date=today).count(),
            out_today=StudentMovement.objects.filter(school=school, direction=StudentMovement.Direction.OUT, timestamp__date=today).count(),
            recent_movements=StudentMovement.objects.filter(school=school).select_related('student', 'student__grade', 'student__stream')[:10],
        )
    elif role == OpsRole.STOREKEEPER:
        items = InventoryItem.objects.filter(school=school, is_active=True)
        ctx.update(
            item_count=items.count(),
            low_items=[i for i in items if i.is_low][:10],
            low_count=sum(1 for i in items if i.is_low),
            pending_shortages=ShortageRequest.objects.filter(
                school=school, status__in=ShortageRequest.OPEN_STATUSES
            ).select_related('item', 'reported_by')[:10],
            pending_shortage_count=ShortageRequest.objects.filter(
                school=school, status=ShortageRequest.Status.PENDING).count(),
        )
        from .models import InventoryTransaction
        ctx['recent_txns'] = (InventoryTransaction.objects.filter(school=school)
                              .select_related('item', 'department')[:10])
    elif role == OpsRole.COOK:
        mine = ShortageRequest.objects.filter(school=school, reported_by=request.user)
        ctx.update(
            my_requests=mine.select_related('item')[:10],
            pending_count=mine.filter(status=ShortageRequest.Status.PENDING).count(),
            approved_count=mine.filter(status__in=(ShortageRequest.Status.APPROVED, ShortageRequest.Status.PARTIAL)).count(),
            fulfilled_count=mine.filter(status=ShortageRequest.Status.FULFILLED).count(),
            rejected_count=mine.filter(status=ShortageRequest.Status.REJECTED).count(),
        )
    elif role == OpsRole.BURSAR:
        ctx['finance_url'] = 'portal:finance_dashboard'
        ctx['students_url'] = 'staffops:student_directory'
    elif role == OpsRole.LIBRARIAN:
        ctx['library_url'] = 'portal:library_dashboard'
        ctx['students_url'] = 'staffops:student_directory'
    elif role == OpsRole.NURSE:
        ctx['health_url'] = 'health:dashboard'
        ctx['students_url'] = 'staffops:student_directory'
    elif role == OpsRole.FARM_MANAGER:
        ctx['students_url'] = 'staffops:student_directory'

    return render(request, f'staffops/dash_{role.lower()}.html', ctx)


@login_required
def admin_dashboard(request):
    """Admin overview of the operations module (who holds which role)."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: administrators only.")
        return redirect('portal:dashboard')
    school = request.user.school
    staff = (SupportStaffProfile.objects.filter(school=school)
             .select_related('user').order_by('full_name'))
    role_map = {}
    for profile in staff:
        if profile.ops_role:
            role_map.setdefault(profile.ops_role, []).append(profile)
    return render(request, 'staffops/admin_dashboard.html', {
        'staff': staff,
        'role_map': role_map,
        'ops_roles': OpsRole.choices,
        'active': 'ops',
    })


# ----------------------------------------------------------------------
# Student search (JSON) — shared by watchman & secretary pickers
# ----------------------------------------------------------------------

def _student_json(student):
    cls = ''
    if student.grade:
        cls = student.grade.name
        if student.stream:
            cls += f' {student.stream.name}'
    return {
        'id': student.pk,
        'name': f'{student.first_name} {student.last_name}',
        'admission_number': student.admission_number,
        'klass': cls,
    }


@login_required
@ops_required(OpsRole.WATCHMAN, OpsRole.SECRETARY, OpsRole.STOREKEEPER, OpsRole.COOK,
              OpsRole.BURSAR, OpsRole.NURSE, OpsRole.FARM_MANAGER, OpsRole.LIBRARIAN)
def student_search(request):
    q = request.GET.get('q', '').strip()
    qs = (Student.objects.filter(school=request.user.school, is_alumni=False, is_removed=False)
          .select_related('grade', 'stream').order_by('first_name', 'last_name'))
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q)
                       | Q(admission_number__icontains=q))
    return JsonResponse({'students': [_student_json(s) for s in qs[:25]]})


# ----------------------------------------------------------------------
# Secretary — Leave-Out Sheets
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.SECRETARY)
def leaveout_list(request):
    school = request.user.school
    status = request.GET.get('status', '')
    q = request.GET.get('q', '').strip()
    sheets = (LeaveOutSheet.objects.filter(school=school)
              .select_related('student', 'student__grade', 'student__stream'))
    if status in LeaveOutSheet.Status.values:
        sheets = sheets.filter(status=status)
    if q:
        sheets = sheets.filter(
            Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_number__icontains=q) | Q(reference__icontains=q)
            | Q(collected_by__icontains=q))
    return render(request, 'staffops/leaveout_list.html', {
        'sheets': sheets[:300], 'status': status, 'q': q,
        'statuses': LeaveOutSheet.Status.choices, 'active': 'ops_leaveout',
    })


@login_required
@ops_required(OpsRole.SECRETARY)
def leaveout_form(request, pk=None):
    school = request.user.school
    sheet = None
    preselect = None
    sid = request.GET.get('student')
    if sid and sid.isdigit():
        st = Student.objects.filter(pk=int(sid), school=school, is_alumni=False, is_removed=False).first()
        if st:
            preselect = _student_json(st)
    if pk:
        sheet = get_object_or_404(LeaveOutSheet, pk=pk, school=school)
        if sheet.status in (LeaveOutSheet.Status.RELEASED, LeaveOutSheet.Status.RETURNED,
                            LeaveOutSheet.Status.CANCELLED):
            messages.error(request, 'This sheet can no longer be edited.')
            return redirect('staffops:leaveout_detail', pk=pk)

    if request.method == 'POST':
        student_id = (request.POST.get('student_id') or '').strip()
        student = None
        if student_id.isdigit():
            student = Student.objects.filter(pk=int(student_id), school=school,
                                             is_alumni=False, is_removed=False).first()
        reason = request.POST.get('reason', '').strip()
        departure_at = request.POST.get('departure_at', '').strip()
        expected_return_at = request.POST.get('expected_return_at', '').strip()
        collected_by = request.POST.get('collected_by', '').strip()
        collector_phone = request.POST.get('collector_phone', '').strip()
        authorized_by = request.POST.get('authorized_by', '').strip()
        remarks = request.POST.get('remarks', '').strip()
        action = request.POST.get('action', 'draft')

        from django.utils.dateparse import parse_datetime
        dep = parse_datetime(departure_at) if departure_at else None
        ret = parse_datetime(expected_return_at) if expected_return_at else None
        if dep and timezone.is_naive(dep):
            dep = timezone.make_aware(dep)
        if ret and timezone.is_naive(ret):
            ret = timezone.make_aware(ret)

        errors = []
        if student is None:
            errors.append('Pick the student from the search results before saving.')
        if not reason:
            errors.append('Reason for leaving is required.')
        if not dep:
            errors.append('Departure date & time is required.')
        if not collected_by:
            errors.append('The person collecting the student is required.')
        if not authorized_by:
            errors.append('The authorising person is required.')
        if len(reason) > 255 or len(collected_by) > 255 or len(authorized_by) > 255:
            errors.append('Reason, collector and authoriser must each be under 255 characters.')
        if len(collector_phone) > 20:
            errors.append('Collector phone must be under 20 characters.')

        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            if sheet is None:
                sheet = LeaveOutSheet(school=school, student=student,
                                      created_by=request.user)
            sheet.student = student
            sheet.reason = reason
            sheet.departure_at = dep
            sheet.expected_return_at = ret
            sheet.collected_by = collected_by
            sheet.collector_phone = collector_phone
            sheet.authorized_by = authorized_by
            sheet.remarks = remarks
            if action == 'approve':
                sheet.status = LeaveOutSheet.Status.APPROVED
                sheet.approved_by = request.user
                sheet.approved_at = timezone.now()
            sheet.save()
            verb = 'approved' if action == 'approve' else 'saved'
            log_activity(request, f"Leave-out sheet {sheet.reference} {verb} for {student}",
                         category='CREATE' if pk is None else 'UPDATE')
            messages.success(request, f'Leave-out sheet {sheet.reference} {verb}.')
            return redirect('staffops:leaveout_detail', pk=sheet.pk)

    return render(request, 'staffops/leaveout_form.html', {
        'sheet': sheet, 'active': 'ops_leaveout',
        'selected_student': _student_json(sheet.student) if sheet else preselect,
    })


@login_required
@ops_required(OpsRole.SECRETARY, OpsRole.WATCHMAN)
def leaveout_detail(request, pk):
    sheet = get_object_or_404(
        LeaveOutSheet.objects.select_related('student', 'student__grade',
                                             'student__stream', 'created_by'),
        pk=pk, school=request.user.school)
    return render(request, 'staffops/leaveout_detail.html', {
        'sheet': sheet, 'active': 'ops_leaveout',
        'can_edit': can_leaveout(request.user),
        'branding': SchoolBranding.objects.filter(school=request.user.school).first(),
        'print_mode': request.GET.get('print') == '1',
    })


@login_required
@require_POST
@ops_required(OpsRole.SECRETARY)
def leaveout_action(request, pk):
    """Approve / cancel a sheet (release is done by the watchman at the gate)."""
    school = request.user.school
    sheet = get_object_or_404(LeaveOutSheet, pk=pk, school=school)
    action = request.POST.get('action')

    if action == 'approve' and sheet.status == LeaveOutSheet.Status.PENDING:
        sheet.status = LeaveOutSheet.Status.APPROVED
        sheet.approved_by = request.user
        sheet.approved_at = timezone.now()
        sheet.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])
        log_activity(request, f'Approved leave-out {sheet.reference}', category='UPDATE')
        messages.success(request, f'{sheet.reference} approved.')
    elif action == 'cancel' and sheet.status in (LeaveOutSheet.Status.PENDING,
                                                 LeaveOutSheet.Status.APPROVED):
        sheet.status = LeaveOutSheet.Status.CANCELLED
        sheet.save(update_fields=['status', 'updated_at'])
        log_activity(request, f'Cancelled leave-out {sheet.reference}', category='UPDATE')
        messages.success(request, f'{sheet.reference} cancelled.')
    elif action == 'returned' and sheet.status == LeaveOutSheet.Status.RELEASED:
        sheet.status = LeaveOutSheet.Status.RETURNED
        sheet.returned_at = timezone.now()
        sheet.save(update_fields=['status', 'returned_at', 'updated_at'])
        log_activity(request, f'{sheet.student} returned — {sheet.reference}', category='UPDATE')
        messages.success(request, f'{sheet.student.first_name} marked as returned.')
    else:
        messages.error(request, 'That action is not valid for this sheet.')
    return redirect('staffops:leaveout_detail', pk=pk)


# ----------------------------------------------------------------------
# View-only student directory — shared by ops roles (login-update
# blueprint: bursar, secretary, farm manager, nurse etc. can LOOK at the
# student list; admitting students stays on the main school account).
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.SECRETARY, OpsRole.BURSAR, OpsRole.FARM_MANAGER, OpsRole.NURSE,
              OpsRole.STOREKEEPER, OpsRole.COOK, OpsRole.LIBRARIAN)
def secretary_students(request):
    q = request.GET.get('q', '').strip()
    students = (Student.objects.filter(school=request.user.school, is_alumni=False, is_removed=False)
                .select_related('grade', 'stream').order_by('first_name', 'last_name'))
    if q:
        students = students.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q)
                                   | Q(admission_number__icontains=q))
    return render(request, 'staffops/secretary_students.html', {
        'students': students[:200], 'q': q, 'active': 'ops_students',
    })
