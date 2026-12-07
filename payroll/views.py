import json
import math
from decimal import Decimal, InvalidOperation
from datetime import date, timedelta
from functools import wraps

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum, Avg, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import TeacherProfile, User

from .models import (
    MONTH_RE,
    PAYROLL_ROLES,
    LeaveRequest,
    PayrollApprover,
    PayrollItem,
    PayrollNotification,
    PayrollRecord,
    StaffAttendance,
    StaffDepartment,
    StaffEmployment,
    employee_display_name,
    is_leave_approver,
    is_payroll_approver,
    notify,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def admin_required(view_func):
    """Authenticated school administrator only."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role != User.Role.ADMIN:
            messages.error(request, "Access Denied: This page is for administrators only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def staff_member_required(view_func):
    """Authenticated teacher / support staff / admin (i.e. an employable user)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role not in PAYROLL_ROLES:
            messages.error(request, "Access Denied: This area is for school staff only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def leave_approver_required(view_func):
    """Admin, or a staff member designated to approve leave."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role in PAYROLL_ROLES and is_leave_approver(request.user):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Access Denied: you are not a designated leave approver.")
        return redirect('portal:dashboard')
    return _wrapped


def payroll_approver_required(view_func):
    """Admin, or a staff member designated to approve payroll."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role in PAYROLL_ROLES and is_payroll_approver(request.user):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Access Denied: you are not a designated payroll approver.")
        return redirect('portal:dashboard')
    return _wrapped


def _dec(value, default=Decimal('0')):
    """Safely parse a decimal from form input."""
    try:
        val = Decimal(str(value).replace(',', '').strip())
        return val if val >= 0 else default
    except (InvalidOperation, TypeError, ValueError):
        return default


def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _eligible_employees(school):
    """All users in the school who can be paid (admins, teachers, support staff)."""
    return (
        User.objects.filter(school=school, role__in=PAYROLL_ROLES)
        .select_related('teacher_profile', 'support_staff_profile', 'employment', 'employment__department')
        .order_by('first_name', 'last_name', 'username')
    )


def _ensure_employments(school):
    """Lazily create employment records for staff users that don't have one yet."""
    employments = {
        e.user_id: e
        for e in StaffEmployment.objects.filter(school=school).select_related('department', 'user')
    }
    employees = []
    for user in _eligible_employees(school):
        emp = employments.get(user.id)
        if emp is None:
            emp = StaffEmployment.objects.create(school=school, user=user)
            employments[user.id] = emp
        employees.append(emp)
    return employees


def _notify_admins(school, title, message, link=''):
    for admin in User.objects.filter(school=school, role=User.Role.ADMIN, is_active=True):
        notify(school, admin, title, message, link)


def _notify_leave_approvers(school, title, message, link=''):
    recipients = {u.id: u for u in User.objects.filter(school=school, role=User.Role.ADMIN, is_active=True)}
    recipients.update({
        u.id: u for u in User.objects.filter(
            school=school, is_active=True, payroll_approvals__approve_leaves=True)
    })
    for u in recipients.values():
        notify(school, u, title, message, link)


def _notify_payroll_approvers(school, title, message, link=''):
    recipients = {u.id: u for u in User.objects.filter(school=school, role=User.Role.ADMIN, is_active=True)}
    recipients.update({
        u.id: u for u in User.objects.filter(
            school=school, is_active=True, payroll_approvals__approve_payroll=True)
    })
    for u in recipients.values():
        notify(school, u, title, message, link)


def _unread_notifications(request):
    if request.user.is_authenticated and getattr(request.user, 'school_id', None):
        return PayrollNotification.objects.filter(user=request.user, is_read=False).count()
    return 0


def _employee_or_404(request, user_id):
    return get_object_or_404(User, pk=user_id, school=request.user.school, role__in=PAYROLL_ROLES)


def _record_or_404(request, pk):
    return get_object_or_404(
        PayrollRecord.objects.select_related('employee', 'approved_by', 'generated_by')
        .prefetch_related('items'),
        pk=pk, school=request.user.school,
    )


# ----------------------------------------------------------------------
# Dashboard
# ----------------------------------------------------------------------
@login_required
@staff_member_required
def payroll_home(request):
    """Dispatch hub: admins see the payroll control centre, staff see their own HR page."""
    if request.user.role == User.Role.ADMIN:
        return _admin_dashboard(request)
    return _employee_dashboard(request)


def _admin_dashboard(request):
    school = request.user.school
    today = timezone.localdate()
    current_month = today.strftime('%Y-%m')

    employments = StaffEmployment.objects.filter(school=school, is_active=True).select_related('user')
    staff_count = _eligible_employees(school).count()

    month_records = PayrollRecord.objects.filter(school=school, month=current_month)
    month_stats = month_records.aggregate(total=Sum('net_pay'), count=Count('id'))

    pending_leaves = LeaveRequest.objects.filter(school=school, status=LeaveRequest.Status.PENDING).count()
    pending_approval = PayrollRecord.objects.filter(school=school, status=PayrollRecord.Status.PENDING).count()

    today_att = StaffAttendance.objects.filter(school=school, date=today)
    att_summary = {row['status']: row['n'] for row in today_att.values('status').annotate(n=Count('id'))}
    att_marked = sum(att_summary.values())

    recent_records = (
        PayrollRecord.objects.filter(school=school)
        .select_related('employee')
        .order_by('-month', '-generated_at')[:8]
    )

    # Payroll trend — net totals for the last 6 months
    months = []
    y, mo = today.year, today.month
    for _ in range(6):
        months.append((y, mo))
        mo -= 1
        if mo == 0:
            mo, y = 12, y - 1
    months.reverse()
    totals = dict(
        PayrollRecord.objects.filter(school=school, month__in=[f'{y}-{m:02d}' for y, m in months])
        .values_list('month').annotate(t=Sum('net_pay')).values_list('month', 't')
    )
    max_total = max(totals.values(), default=Decimal('0')) or Decimal('1')
    trend = [
        {
            'key': f'{y}-{m:02d}',
            'label': date(y, m, 1).strftime('%b'),
            'total': totals.get(f'{y}-{m:02d}', Decimal('0')),
            'pct': int((totals.get(f'{y}-{m:02d}', Decimal('0')) / max_total) * 100),
        }
        for y, m in months
    ]

    departments = (
        StaffDepartment.objects.filter(school=school)
        .annotate(emp_count=Count('employees'), total_salary=Sum('employees__basic_salary'))
    )

    return render(request, 'payroll/dashboard_admin.html', {
        'active': 'payroll',
        'staff_count': staff_count,
        'active_employments': employments.count(),
        'month_label': date(today.year, today.month, 1).strftime('%B %Y'),
        'current_month': current_month,
        'month_total': month_stats['total'] or Decimal('0'),
        'month_count': month_stats['count'] or 0,
        'pending_leaves': pending_leaves,
        'pending_approval': pending_approval,
        'att_summary': att_summary,
        'att_marked': att_marked,
        'recent_records': recent_records,
        'trend': trend,
        'departments': departments,
        'unread_notifications': _unread_notifications(request),
    })


def _employee_dashboard(request):
    user = request.user
    school = user.school
    today = timezone.localdate()

    employment = getattr(user, 'employment', None)

    # Attendance stats — last 30 days
    since = today - timedelta(days=30)
    att = StaffAttendance.objects.filter(employee=user, date__gte=since)
    marked = att.count()
    present_score = sum(
        1 if a.status == StaffAttendance.Status.PRESENT else
        0.5 if a.status == StaffAttendance.Status.HALF_DAY else 0
        for a in att
    )
    att_pct = round((present_score / marked) * 100) if marked else None

    # Leave stats — approved days this year + pending count
    year_start = today.replace(month=1, day=1)
    approved = LeaveRequest.objects.filter(employee=user, status=LeaveRequest.Status.APPROVED, start_date__gte=year_start)
    leave_days = sum(l.days for l in approved)
    pending_leave_count = LeaveRequest.objects.filter(employee=user, status=LeaveRequest.Status.PENDING).count()
    my_leaves = LeaveRequest.objects.filter(employee=user).order_by('-created_at')[:5]

    # Payslips — only released/paid are visible to the employee
    payslips = PayrollRecord.objects.filter(
        employee=user, status__in=[PayrollRecord.Status.RELEASED, PayrollRecord.Status.PAID]
    ).order_by('-month')[:6]

    today_att = StaffAttendance.objects.filter(employee=user, date=today).first()

    return render(request, 'payroll/dashboard_employee.html', {
        'active': 'payroll',
        'employment': employment,
        'today_att': today_att,
        'clock_state': _clock_state(today_att),
        'att_pct': att_pct,
        'att_marked': marked,
        'leave_days': leave_days,
        'pending_leave_count': pending_leave_count,
        'my_leaves': my_leaves,
        'payslips': payslips,
        'unread_notifications': _unread_notifications(request),
    })


# ----------------------------------------------------------------------
# Staff directory & employment records
# ----------------------------------------------------------------------
@login_required
@admin_required
def staff_directory(request):
    school = request.user.school
    employees = _ensure_employments(school)

    role_filter = request.GET.get('role', '')
    dept_filter = request.GET.get('department', '')
    query = request.GET.get('q', '').strip()

    if role_filter:
        employees = [e for e in employees if e.user.role == role_filter]
    if dept_filter:
        employees = [e for e in employees if str(e.department_id or '') == dept_filter]
    if query:
        q = query.lower()
        employees = [e for e in employees if q in employee_display_name(e.user).lower() or q in e.employee_number.lower()]

    departments = StaffDepartment.objects.filter(school=school)

    return render(request, 'payroll/staff_list.html', {
        'active': 'payroll',
        'employees': employees,
        'departments': departments,
        'role_filter': role_filter,
        'dept_filter': dept_filter,
        'query': query,
        'role_choices': [(r, l) for r, l in User.Role.choices if r in PAYROLL_ROLES],
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
def employment_edit(request, pk):
    employment = get_object_or_404(
        StaffEmployment.objects.select_related('user'), pk=pk, school=request.user.school
    )
    departments = StaffDepartment.objects.filter(school=request.user.school)

    if request.method == 'POST':
        employment.job_title = request.POST.get('job_title', '').strip()
        employment.employee_number = request.POST.get('employee_number', '').strip() or employment.employee_number
        employment.employment_type = request.POST.get('employment_type') or employment.employment_type
        employment.basic_salary = _dec(request.POST.get('basic_salary'))
        employment.is_active = request.POST.get('is_active') == 'on'
        dept_id = request.POST.get('department')
        employment.department = StaffDepartment.objects.filter(pk=dept_id, school=request.user.school).first() if dept_id else None
        joining = _parse_date(request.POST.get('joining_date'))
        if joining:
            employment.joining_date = joining
        employment.mpesa_number = request.POST.get('mpesa_number', '').strip()
        employment.bank_name = request.POST.get('bank_name', '').strip()
        employment.bank_account = request.POST.get('bank_account', '').strip()
        employment.kra_pin = request.POST.get('kra_pin', '').strip()
        employment.nssf_number = request.POST.get('nssf_number', '').strip()
        employment.shif_number = request.POST.get('shif_number', '').strip()
        try:
            employment.save()
            log_activity(request, f"Updated employment record for {employment.name}", category='UPDATE')
            messages.success(request, f"Employment details updated for {employment.name}.")
            return redirect('payroll:staff_directory')
        except ValidationError as e:
            messages.error(request, '; '.join(m for msgs in e.message_dict.values() for m in msgs))

    return render(request, 'payroll/employment_form.html', {
        'active': 'payroll',
        'employment': employment,
        'departments': departments,
        'employment_types': StaffEmployment.EmploymentType.choices,
        'unread_notifications': _unread_notifications(request),
    })


# ----------------------------------------------------------------------
# Departments
# ----------------------------------------------------------------------
@login_required
@admin_required
def departments(request):
    school = request.user.school
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        if name:
            _, created = StaffDepartment.objects.get_or_create(school=school, name=name, defaults={'description': description})
            if created:
                log_activity(request, f"Created department '{name}'", category='CREATE')
                messages.success(request, f"Department '{name}' created.")
            else:
                messages.warning(request, f"Department '{name}' already exists.")
        return redirect('payroll:departments')

    dept_list = (
        StaffDepartment.objects.filter(school=school)
        .annotate(
            emp_count=Count('employees', filter=Q(employees__is_active=True)),
            total_salary=Sum('employees__basic_salary', filter=Q(employees__is_active=True)),
            avg_salary=Avg('employees__basic_salary', filter=Q(employees__is_active=True)),
        )
    )
    unassigned = StaffEmployment.objects.filter(school=school, is_active=True, department__isnull=True).count()

    return render(request, 'payroll/departments.html', {
        'active': 'payroll',
        'departments': dept_list,
        'unassigned': unassigned,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
@require_POST
def department_delete(request, pk):
    dept = get_object_or_404(StaffDepartment, pk=pk, school=request.user.school)
    name = dept.name
    dept.delete()
    log_activity(request, f"Deleted department '{name}'", category='DELETE')
    messages.success(request, f"Department '{name}' deleted.")
    return redirect('payroll:departments')


# ----------------------------------------------------------------------
# Attendance
# ----------------------------------------------------------------------
@login_required
@admin_required
def attendance_mark(request):
    school = request.user.school
    mark_date = _parse_date(request.GET.get('date') or request.POST.get('date')) or timezone.localdate()
    employments = _ensure_employments(school)

    existing = {
        a.employee_id: a
        for a in StaffAttendance.objects.filter(school=school, date=mark_date)
    }

    if request.method == 'POST':
        saved = 0
        with transaction.atomic():
            for emp in employments:
                status = request.POST.get(f'status_{emp.user_id}')
                if status not in StaffAttendance.Status.values:
                    continue
                hours_raw = request.POST.get(f'hours_{emp.user_id}', '').strip()
                remarks = request.POST.get(f'remarks_{emp.user_id}', '').strip()[:255]
                StaffAttendance.objects.update_or_create(
                    school=school,
                    employee=emp.user,
                    date=mark_date,
                    defaults={
                        'status': status,
                        'working_hours': _dec(hours_raw) if hours_raw else None,
                        'remarks': remarks,
                        'marked_by': request.user,
                    },
                )
                saved += 1
        log_activity(request, f"Marked staff attendance for {mark_date} ({saved} employees)", category='UPDATE')
        messages.success(request, f"Attendance saved for {mark_date:%d %b %Y} — {saved} staff marked.")
        return redirect(f"{request.path}?date={mark_date.isoformat()}")

    rows = [(emp, existing.get(emp.user_id)) for emp in employments]

    return render(request, 'payroll/attendance_mark.html', {
        'active': 'payroll',
        'rows': rows,
        'mark_date': mark_date,
        'statuses': StaffAttendance.Status.choices,
        'unread_notifications': _unread_notifications(request),
    })


# ----------------------------------------------------------------------
# Self-service time clock (clock in / clock out)
# ----------------------------------------------------------------------
FACE_MATCH_THRESHOLD = 0.55  # Euclidean distance between 128-d descriptors


def _employment_for(school, user):
    """Fetch or lazily create the employment record for a staff user."""
    emp = getattr(user, 'employment', None)
    if emp is None:
        emp, _ = StaffEmployment.objects.get_or_create(school=school, user=user)
    return emp


def _record_punch(request, action, method):
    """
    Apply a clock-in / clock-out for the current user today.
    Returns (StaffAttendance|None, ok, message).
    """
    user = request.user
    now = timezone.now()
    today = timezone.localdate()

    att, _ = StaffAttendance.objects.get_or_create(
        school=user.school, employee=user, date=today,
        defaults={'status': StaffAttendance.Status.PRESENT, 'marked_by': user},
    )

    if action == 'in':
        if att.clock_in:
            return att, False, f"Already clocked in at {timezone.localtime(att.clock_in):%H:%M}."
        att.clock_in = now
        att.clock_in_method = method
        if att.status in (StaffAttendance.Status.ABSENT, StaffAttendance.Status.ON_LEAVE,
                          StaffAttendance.Status.HOLIDAY, StaffAttendance.Status.HALF_DAY):
            att.remarks = ((att.remarks + ' ' if att.remarks else '') + f'(clocked in {now:%H:%M})')[:255]
        att.status = StaffAttendance.Status.PRESENT
        att.save(update_fields=['clock_in', 'clock_in_method', 'status', 'remarks'])
        return att, True, f"Clocked in at {now:%H:%M}."

    if action == 'out':
        if not att.clock_in:
            return att, False, "Clock in first before clocking out."
        if att.clock_out:
            return att, False, f"Already clocked out at {timezone.localtime(att.clock_out):%H:%M}."
        att.clock_out = now
        att.clock_out_method = method
        worked = (now - att.clock_in).total_seconds() / 3600
        att.working_hours = Decimal(str(round(min(worked, 24), 1)))
        if worked < 4:
            att.status = StaffAttendance.Status.HALF_DAY
        else:
            att.status = StaffAttendance.Status.PRESENT
        att.save(update_fields=['clock_out', 'clock_out_method', 'working_hours', 'status'])
        return att, True, f"Clocked out at {now:%H:%M} — {att.working_hours}h worked."

    return att, False, "Unknown clock action."


def _clock_state(att):
    if not att or not att.clock_in:
        return 'out'
    if att.clock_out:
        return 'done'
    return 'in'


def _clock_unlocked(request):
    """True once the staff member has unlocked today's time clock (face scan or fallback)."""
    return request.session.get('clock_unlocked') == timezone.localdate().isoformat()


def _unlock_clock(request):
    request.session['clock_unlocked'] = timezone.localdate().isoformat()


def _valid_descriptor(value):
    return (
        isinstance(value, list) and len(value) == 128
        and all(isinstance(v, (int, float)) and math.isfinite(v) for v in value)
    )


@login_required
@staff_member_required
def time_clock(request):
    """Staff self-service clock in/out page (manual button or Face ID)."""
    user = request.user
    today = timezone.localdate()
    att = StaffAttendance.objects.filter(employee=user, date=today).first()
    employment = _employment_for(user.school, user)
    recent = StaffAttendance.objects.filter(employee=user).exclude(date=today).order_by('-date')[:7]

    return render(request, 'payroll/clock.html', {
        'active': 'payroll',
        'today_att': att,
        'clock_state': _clock_state(att),
        'clock_unlocked': _clock_unlocked(request),
        'face_enrolled': bool(employment.face_descriptor),
        'recent': recent,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@staff_member_required
@require_POST
def clock_unlock_fallback(request):
    """Unlock the time clock without a face scan (camera missing / Face ID not set up)."""
    _unlock_clock(request)
    log_activity(request, "Unlocked time clock without Face ID", category='SECURITY')
    return redirect('payroll:time_clock')


@login_required
@staff_member_required
@require_POST
def clock_punch(request):
    """Manual clock in/out via the on-page button. Requires the clock to be unlocked first."""
    if not _clock_unlocked(request):
        messages.error(request, "The time clock is locked — scan your face or choose 'Continue without Face ID' first.")
        return redirect('payroll:time_clock')
    att, ok, msg = _record_punch(request, request.POST.get('action'), StaffAttendance.ClockMethod.MANUAL)
    if ok:
        log_activity(request, f"Clocked {'in' if request.POST.get('action') == 'in' else 'out'} (button)", category='UPDATE')
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('payroll:time_clock')


@login_required
@staff_member_required
@require_POST
def face_enroll(request):
    """Store the staff member's face descriptor (sent by face-api.js in the browser)."""
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'message': 'Invalid request.'}, status=400)

    if not _valid_descriptor(payload.get('descriptor')):
        return JsonResponse({'ok': False, 'message': 'No face detected properly. Try again in good light.'}, status=400)

    emp = _employment_for(request.user.school, request.user)
    emp.face_descriptor = payload['descriptor']
    emp.face_enrolled_at = timezone.now()
    emp.save(update_fields=['face_descriptor', 'face_enrolled_at', 'updated_at'])
    _unlock_clock(request)  # a successful capture also verifies them for today
    log_activity(request, "Enrolled Face ID for time clock", category='UPDATE')
    return JsonResponse({'ok': True, 'message': 'Face ID set up — time clock unlocked.'})


@login_required
@staff_member_required
@require_POST
def face_verify(request):
    """Verify the scanned face and unlock the time clock (no punch recorded)."""
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'message': 'Invalid request.'}, status=400)

    descriptor = payload.get('descriptor')
    if not _valid_descriptor(descriptor):
        return JsonResponse({'ok': False, 'message': 'No face detected. Hold still and try again.'}, status=400)

    emp = _employment_for(request.user.school, request.user)
    if not _valid_descriptor(emp.face_descriptor):
        return JsonResponse({'ok': False, 'message': 'Face ID not set up yet.', 'needs_enroll': True}, status=400)

    distance = math.sqrt(sum((a - b) ** 2 for a, b in zip(descriptor, emp.face_descriptor)))
    if distance > FACE_MATCH_THRESHOLD:
        log_activity(request, f"Face ID unlock rejected (distance {distance:.3f})", category='SECURITY')
        return JsonResponse({'ok': False, 'message': 'Face not recognised. Move closer / improve lighting.'}, status=403)

    _unlock_clock(request)
    log_activity(request, f"Unlocked time clock via Face ID (distance {distance:.3f})", category='UPDATE')
    return JsonResponse({'ok': True, 'message': f"Verified — welcome, {employee_display_name(request.user)}."})


@login_required
@staff_member_required
@require_POST
def face_punch(request):
    """Verify the scanned face against the stored descriptor, then punch in/out."""
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'message': 'Invalid request.'}, status=400)

    descriptor = payload.get('descriptor')
    if not _valid_descriptor(descriptor):
        return JsonResponse({'ok': False, 'message': 'No face detected. Hold still and try again.'}, status=400)

    emp = _employment_for(request.user.school, request.user)
    if not _valid_descriptor(emp.face_descriptor):
        return JsonResponse({'ok': False, 'message': 'Face ID not set up yet.', 'needs_enroll': True}, status=400)

    distance = math.sqrt(sum((a - b) ** 2 for a, b in zip(descriptor, emp.face_descriptor)))
    if distance > FACE_MATCH_THRESHOLD:
        log_activity(request, f"Face ID clock attempt rejected (distance {distance:.3f})", category='SECURITY')
        return JsonResponse({'ok': False, 'message': 'Face not recognised. Move closer / improve lighting, or use the button.'}, status=403)

    # Auto-decide: not in → clock in; in but not out → clock out
    action = 'out' if _clock_state(
        StaffAttendance.objects.filter(employee=request.user, date=timezone.localdate()).first()
    ) == 'in' else 'in'
    att, ok, msg = _record_punch(request, action, StaffAttendance.ClockMethod.FACE)
    status = 200 if ok else 409
    if ok:
        _unlock_clock(request)
        log_activity(request, f"Clocked {action} via Face ID (distance {distance:.3f})", category='UPDATE')
    return JsonResponse({
        'ok': ok, 'message': msg,
        'action': action if ok else None,
        'clock_in': timezone.localtime(att.clock_in).strftime('%H:%M') if att and att.clock_in else None,
        'clock_out': timezone.localtime(att.clock_out).strftime('%H:%M') if att and att.clock_out else None,
        'working_hours': str(att.working_hours) if att and att.working_hours is not None else None,
    }, status=status)


@login_required
@staff_member_required
def attendance_history(request):
    school = request.user.school
    is_admin = request.user.role == User.Role.ADMIN

    records = StaffAttendance.objects.filter(school=school).select_related('employee', 'employee__teacher_profile', 'employee__support_staff_profile')
    employees = _eligible_employees(school)

    employee_id = request.GET.get('employee', '')
    if not is_admin:
        records = records.filter(employee=request.user)
    elif employee_id:
        records = records.filter(employee_id=employee_id)

    date_from = _parse_date(request.GET.get('from'))
    date_to = _parse_date(request.GET.get('to'))
    if date_from:
        records = records.filter(date__gte=date_from)
    if date_to:
        records = records.filter(date__lte=date_to)

    summary = {row['status']: row['n'] for row in records.values('status').annotate(n=Count('id'))}
    records = records.order_by('-date')[:300]

    return render(request, 'payroll/attendance_history.html', {
        'active': 'payroll',
        'records': records,
        'employees': employees,
        'is_admin': is_admin,
        'summary': summary,
        'employee_id': employee_id,
        'date_from': request.GET.get('from', ''),
        'date_to': request.GET.get('to', ''),
        'unread_notifications': _unread_notifications(request),
    })


# ----------------------------------------------------------------------
# Leave management
# ----------------------------------------------------------------------
@login_required
@staff_member_required
def leave_list(request):
    school = request.user.school
    is_admin = request.user.role == User.Role.ADMIN
    can_decide = is_leave_approver(request.user)

    leaves = (
        LeaveRequest.objects.filter(school=school)
        .select_related('employee', 'employee__teacher_profile', 'employee__support_staff_profile', 'decided_by')
    )
    status_filter = request.GET.get('status', '')
    if can_decide:
        if status_filter:
            leaves = leaves.filter(status=status_filter)
        my_leaves = LeaveRequest.objects.filter(employee=request.user)
    else:
        leaves = leaves.filter(employee=request.user)
        my_leaves = leaves

    return render(request, 'payroll/leaves.html', {
        'active': 'payroll',
        'leaves': leaves,
        'my_leaves': my_leaves,
        'is_admin': is_admin,
        'can_decide': can_decide,
        'status_filter': status_filter,
        'statuses': LeaveRequest.Status.choices,
        'leave_types': LeaveRequest.LeaveType.choices,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@staff_member_required
@require_POST
def leave_apply(request):
    leave_type = request.POST.get('leave_type') or LeaveRequest.LeaveType.ANNUAL
    start = _parse_date(request.POST.get('start_date'))
    end = _parse_date(request.POST.get('end_date'))
    reason = request.POST.get('reason', '').strip()

    if not (start and end and reason):
        messages.error(request, "Please provide a leave type, date range, and reason.")
    elif end < start:
        messages.error(request, "End date cannot be before the start date.")
    else:
        leave = LeaveRequest.objects.create(
            school=request.user.school, employee=request.user,
            leave_type=leave_type, start_date=start, end_date=end, reason=reason,
        )
        log_activity(request, f"Applied for {leave.get_leave_type_display()} ({start} → {end})", category='CREATE')
        _notify_leave_approvers(
            request.user.school,
            'Leave Request',
            f"{employee_display_name(request.user)} applied for {leave.get_leave_type_display()} ({leave.days} day(s)).",
            '/payroll/leaves/',
        )
        messages.success(request, "Leave request submitted for approval.")
    return redirect('payroll:leave_list')


@login_required
@leave_approver_required
@require_POST
def leave_decide(request, pk):
    leave = get_object_or_404(LeaveRequest, pk=pk, school=request.user.school)
    action = request.POST.get('action')
    if leave.status != LeaveRequest.Status.PENDING:
        messages.warning(request, "This leave request has already been decided.")
    elif action not in ('approve', 'reject'):
        messages.error(request, "Invalid action.")
    else:
        leave.status = LeaveRequest.Status.APPROVED if action == 'approve' else LeaveRequest.Status.REJECTED
        leave.decided_by = request.user
        leave.decided_at = timezone.now()
        leave.save(update_fields=['status', 'decided_by', 'decided_at'])
        log_activity(request, f"{leave.get_status_display()} leave for {leave.employee_name}", category='UPDATE')
        notify(
            request.user.school, leave.employee,
            f"Leave {leave.get_status_display()}",
            f"Your {leave.get_leave_type_display()} request ({leave.start_date:%d %b} → {leave.end_date:%d %b}) was {leave.get_status_display().lower()}.",
            '/payroll/leaves/',
        )
        messages.success(request, f"Leave request {leave.get_status_display().lower()}.")
    return redirect('payroll:leave_list')


@login_required
@staff_member_required
@require_POST
def leave_cancel(request, pk):
    leave = get_object_or_404(LeaveRequest, pk=pk, school=request.user.school, employee=request.user)
    if leave.status == LeaveRequest.Status.PENDING:
        leave.status = LeaveRequest.Status.CANCELLED
        leave.save(update_fields=['status'])
        messages.success(request, "Leave request cancelled.")
    else:
        messages.error(request, "Only pending requests can be cancelled.")
    return redirect('payroll:leave_list')


@login_required
@staff_member_required
def leave_letter_pdf(request, pk):
    """Printable 'leave granted' letter for an approved request (FB-2026-00064)."""
    leave = get_object_or_404(
        LeaveRequest.objects.select_related('school', 'employee', 'decided_by'), pk=pk,
        school=request.user.school)
    allowed = leave.employee_id == request.user.id or is_leave_approver(request.user)
    if not allowed:
        messages.error(request, "Access Denied.")
        return redirect('payroll:leave_list')
    if leave.status != LeaveRequest.Status.APPROVED:
        messages.error(request, "Only granted leave can be downloaded.")
        return redirect('payroll:leave_list')

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as rl_canvas

    school = leave.school
    from portal.models import SchoolBranding
    branding = SchoolBranding.objects.filter(school=school).first()

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = (
        f'inline; filename="leave-{leave.employee.username}-{leave.start_date}.pdf"')
    c = rl_canvas.Canvas(response, pagesize=A4)
    w, h = A4
    margin = 22 * mm
    y = h - margin

    # Official letterhead: logo, school name and contact line — same header
    # the rest of the system's documents use.
    if branding and branding.logo:
        try:
            c.drawImage(branding.logo.path, margin, y - 18 * mm,
                        width=18 * mm, height=18 * mm,
                        preserveAspectRatio=True, mask='auto')
        except Exception:
            pass

    display_name = (
        (branding.report_card_name if branding and branding.report_card_name
         else school.name) or 'School').upper()
    c.setFont('Helvetica-Bold', 15)
    c.drawCentredString(w / 2, y - 6 * mm, display_name)

    contact = []
    if school.motto:
        contact.append(school.motto)
    if school.address:
        contact.append(school.address.replace('\n', ' ').strip())
    if school.phone:
        contact.append(f"Tel: {school.phone}")
    if school.contact_email:
        contact.append(school.contact_email)
    if school.website:
        contact.append(school.website)
    if contact:
        c.setFont('Helvetica', 8)
        c.drawCentredString(w / 2, y - 11 * mm, "  •  ".join(contact))
    y -= 20 * mm
    c.setLineWidth(1)
    c.line(margin, y, w - margin, y)
    y -= 12 * mm

    c.setFont('Helvetica-Bold', 13)
    c.drawCentredString(w / 2, y, 'LEAVE GRANTED')
    c.setLineWidth(0.8)
    c.line(margin + 45 * mm, y - 2 * mm, w - margin - 45 * mm, y - 2 * mm)
    y -= 12 * mm

    c.setFont('Helvetica', 11)
    c.drawString(margin, y, f"Date: {timezone.localdate():%d %B %Y}")
    y -= 10 * mm
    body = (
        f"This is to confirm that {leave.employee_name} has been granted "
        f"{leave.get_leave_type_display().lower()} for {leave.days} day(s), "
        f"from {leave.start_date:%d %B %Y} to {leave.end_date:%d %B %Y}."
    )
    if leave.reason:
        body += f" Reason: {leave.reason}"
    if leave.decided_by_id:
        body += f" Approved by {employee_display_name(leave.decided_by)}."
    text = c.beginText(margin, y)
    text.setFont('Helvetica', 11)
    text.setLeading(16)
    for line in _wrap_lines(body, 88):
        text.textLine(line)
    y -= 11 * mm + 16 * len(_wrap_lines(body, 88))
    c.drawText(text)

    y = margin + 45 * mm
    c.setFont('Helvetica', 11)
    c.drawString(margin, y, '_______________________')
    c.drawString(w / 2, y, '_______________________')
    c.setFont('Helvetica', 9)
    c.drawString(margin, y - 6 * mm, 'Approved by')
    c.drawString(w / 2, y - 6 * mm, 'Employee signature')
    c.setFont('Helvetica', 8)
    c.drawCentredString(w / 2, margin, f"Generated by Mwalimu Ease on {timezone.localtime():%d %b %Y %H:%M}")
    from portal.pdf_brand import add_pdf_watermark_and_footer
    add_pdf_watermark_and_footer(c, school)
    c.showPage()
    c.save()
    return response


def _wrap_lines(text, width):
    words, lines, line = text.split(), [], ''
    for word in words:
        if len(line) + len(word) + 1 > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return lines or ['']


# ----------------------------------------------------------------------
# Designated approvers — admin assigns who approves leave / payroll
# ----------------------------------------------------------------------
@login_required
@admin_required
def approvers(request):
    school = request.user.school
    if request.method == 'POST':
        user = _employee_or_404(request, request.POST.get('user_id'))
        if user.role == User.Role.ADMIN:
            messages.error(request, "Administrators already approve everything — no need to assign them.")
        else:
            PayrollApprover.objects.update_or_create(
                school=school, user=user,
                defaults={
                    'approve_leaves': request.POST.get('approve_leaves') == 'on',
                    'approve_payroll': request.POST.get('approve_payroll') == 'on',
                    'created_by': request.user,
                })
            log_activity(request, f"Assigned approver rights to {employee_display_name(user)}", category='UPDATE')
            messages.success(request, f"Approver rights saved for {employee_display_name(user)}.")
        return redirect('payroll:approvers')

    return render(request, 'payroll/approvers.html', {
        'active': 'payroll',
        'approvers': PayrollApprover.objects.filter(school=school).select_related('user'),
        'staff': _eligible_employees(school).exclude(role=User.Role.ADMIN),
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
@require_POST
def approver_delete(request, pk):
    approver = get_object_or_404(PayrollApprover, pk=pk, school=request.user.school)
    name = employee_display_name(approver.user)
    approver.delete()
    log_activity(request, f"Removed approver rights from {name}", category='DELETE')
    messages.success(request, f"Approver rights removed from {name}.")
    return redirect('payroll:approvers')


# ----------------------------------------------------------------------
# Payroll records
# ----------------------------------------------------------------------
@login_required
@payroll_approver_required
def payroll_records(request):
    school = request.user.school
    records = (
        PayrollRecord.objects.filter(school=school)
        .select_related('employee', 'employee__teacher_profile', 'employee__support_staff_profile')
        .order_by('-month', 'employee__first_name')
    )

    month_filter = request.GET.get('month', '')
    status_filter = request.GET.get('status', '')
    if month_filter and MONTH_RE.match(month_filter):
        records = records.filter(month=month_filter)
    if status_filter:
        records = records.filter(status=status_filter)

    totals = records.aggregate(gross=Sum('gross_pay'), net=Sum('net_pay'), ded=Sum('total_deductions'))
    available_months = (
        PayrollRecord.objects.filter(school=school)
        .order_by('-month').values_list('month', flat=True).distinct()
    )

    return render(request, 'payroll/records.html', {
        'active': 'payroll',
        'records': records,
        'totals': totals,
        'month_filter': month_filter,
        'status_filter': status_filter,
        'statuses': PayrollRecord.Status.choices,
        'available_months': available_months,
        'current_month': timezone.localdate().strftime('%Y-%m'),
        'is_admin': request.user.role == User.Role.ADMIN,
        'unread_notifications': _unread_notifications(request),
    })


def _save_items(record, post):
    """Replace a record's line items from form arrays and recalc totals."""
    names = post.getlist('earning_name[]')
    amounts = post.getlist('earning_amount[]')
    ded_names = post.getlist('deduction_name[]')
    ded_amounts = post.getlist('deduction_amount[]')

    items = []
    for name, amount in zip(names, amounts):
        name = (name or '').strip()
        if name and str(amount).strip():
            items.append(PayrollItem(school=record.school, record=record, kind=PayrollItem.Kind.EARNING, name=name, amount=_dec(amount)))
    for name, amount in zip(ded_names, ded_amounts):
        name = (name or '').strip()
        if name and str(amount).strip():
            items.append(PayrollItem(school=record.school, record=record, kind=PayrollItem.Kind.DEDUCTION, name=name, amount=_dec(amount)))

    if not items:
        raise ValidationError('Add at least one earning or deduction line.')

    record.items.all().delete()
    PayrollItem.objects.bulk_create(items)
    record.recalc_totals()


@login_required
@admin_required
def payroll_generate(request):
    school = request.user.school
    employees = _ensure_employments(school)

    if request.method == 'POST':
        user_id = request.POST.get('employee')
        month = request.POST.get('month', '')
        employee = _employee_or_404(request, user_id)

        if not MONTH_RE.match(month):
            messages.error(request, "Please choose a valid payroll month.")
            return redirect('payroll:payroll_generate')

        record, created = PayrollRecord.objects.get_or_create(
            school=school, employee=employee, month=month,
            defaults={'generated_by': request.user},
        )
        if not created and record.status not in (PayrollRecord.Status.DRAFT, PayrollRecord.Status.PENDING):
            messages.error(request, f"That payslip is already {record.get_status_display()} and cannot be edited.")
            return redirect('payroll:payslip', pk=record.pk)

        record.notes = request.POST.get('notes', '').strip()[:255]
        try:
            with transaction.atomic():
                record.save()
                _save_items(record, request.POST)
        except ValidationError as e:
            messages.error(request, e.messages[0] if e.messages else str(e))
            return redirect('payroll:payroll_generate')

        action = 'Generated' if created else 'Updated'
        log_activity(request, f"{action} payslip for {record.employee_name} — {record.month_label}", category='CREATE' if created else 'UPDATE')
        messages.success(request, f"Payslip {action.lower()} for {record.employee_name} ({record.month_label}).")
        return redirect('payroll:payslip', pk=record.pk)

    # Pre-fill support: ?employee=<id>&month=YYYY-MM
    pre_emp = request.GET.get('employee', '')
    pre_month = request.GET.get('month', timezone.localdate().strftime('%Y-%m'))

    return render(request, 'payroll/generate.html', {
        'active': 'payroll',
        'employees': employees,
        'pre_employee': pre_emp,
        'pre_month': pre_month,
        'record': None,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
def payroll_edit(request, pk):
    record = _record_or_404(request, pk)
    if record.status not in (PayrollRecord.Status.DRAFT, PayrollRecord.Status.PENDING):
        messages.error(request, f"This payslip is {record.get_status_display()} and can no longer be edited.")
        return redirect('payroll:payslip', pk=record.pk)

    if request.method == 'POST':
        record.notes = request.POST.get('notes', '').strip()[:255]
        try:
            with transaction.atomic():
                record.save()
                _save_items(record, request.POST)
        except ValidationError as e:
            messages.error(request, e.messages[0] if e.messages else str(e))
            return redirect('payroll:payroll_edit', pk=record.pk)
        log_activity(request, f"Edited payslip for {record.employee_name} — {record.month_label}", category='UPDATE')
        messages.success(request, "Payslip updated.")
        return redirect('payroll:payslip', pk=record.pk)

    employees = _ensure_employments(request.user.school)
    return render(request, 'payroll/generate.html', {
        'active': 'payroll',
        'employees': employees,
        'record': record,
        'pre_employee': str(record.employee_id),
        'pre_month': record.month,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
@require_POST
def payroll_bulk_generate(request):
    """Create draft payslips (basic salary only) for all active employees for a month."""
    school = request.user.school
    month = request.POST.get('month', '')
    if not MONTH_RE.match(month):
        messages.error(request, "Choose a valid month for the bulk run.")
        return redirect('payroll:payroll_records')

    employments = StaffEmployment.objects.filter(school=school, is_active=True).select_related('user')
    if not employments.exists():
        employments = StaffEmployment.objects.filter(
            pk__in=[e.pk for e in _ensure_employments(school)]
        ).select_related('user')

    created = 0
    skipped = 0
    with transaction.atomic():
        for emp in employments:
            if PayrollRecord.objects.filter(school=school, employee=emp.user, month=month).exists():
                skipped += 1
                continue
            record = PayrollRecord.objects.create(
                school=school, employee=emp.user, month=month, generated_by=request.user,
            )
            PayrollItem.objects.create(
                school=school, record=record, kind=PayrollItem.Kind.EARNING,
                name='Basic Salary', amount=emp.basic_salary,
            )
            record.recalc_totals()
            created += 1

    log_activity(request, f"Bulk payroll run for {month}: {created} created, {skipped} skipped", category='CREATE')
    messages.success(request, f"Bulk run complete — {created} draft payslip(s) created, {skipped} already existed.")
    return redirect(f"{reverse('payroll:payroll_records')}?month={month}")


@login_required
@staff_member_required
@require_POST
def payroll_transition(request, pk, action):
    # Admins run the full lifecycle; designated approvers may only approve/reject.
    if request.user.role != User.Role.ADMIN:
        if action not in ('approve', 'revert') or not is_payroll_approver(request.user):
            messages.error(request, "Access Denied: you are not a designated payroll approver.")
            return redirect('portal:dashboard')
    record = _record_or_404(request, pk)
    try:
        if action == 'submit':
            record.submit()
            msg = 'submitted for approval'
            _notify_payroll_approvers(
                record.school, 'Payslip Awaiting Approval',
                f"Payslip for {record.employee_name} ({record.month_label}) was submitted for approval.",
                '/payroll/records/?status=PENDING')
        elif action == 'approve':
            record.approve(request.user)
            msg = 'approved'
        elif action == 'release':
            record.release()
            msg = 'released to the employee'
            notify(record.school, record.employee, 'Payslip Released',
                   f"Your payslip for {record.month_label} is now available.", f'/payroll/payslip/{record.pk}/')
        elif action == 'pay':
            method = request.POST.get('payment_method', '')
            reference = request.POST.get('payment_reference', '').strip()[:100]
            record.mark_paid(method=method, reference=reference)
            msg = 'marked as paid'
            notify(record.school, record.employee, 'Salary Paid',
                   f"Your salary for {record.month_label} has been marked as paid.", f'/payroll/payslip/{record.pk}/')
        elif action == 'revert':
            if record.status == PayrollRecord.Status.PAID:
                raise ValidationError('Paid payslips cannot be reverted.')
            record.status = PayrollRecord.Status.DRAFT
            record.save(update_fields=['status', 'updated_at'])
            msg = 'reverted to draft'
        else:
            raise ValidationError('Unknown payroll action.')
    except ValidationError as e:
        messages.error(request, e.messages[0] if e.messages else str(e))
        return redirect('payroll:payroll_records')

    log_activity(request, f"Payslip for {record.employee_name} ({record.month_label}) {msg}", category='UPDATE')
    messages.success(request, f"Payslip for {record.employee_name} {msg}.")
    return redirect(request.POST.get('next') or 'payroll:payroll_records')


@login_required
@admin_required
@require_POST
def payroll_delete(request, pk):
    record = _record_or_404(request, pk)
    if record.status != PayrollRecord.Status.DRAFT:
        messages.error(request, "Only draft payslips can be deleted.")
        return redirect('payroll:payroll_records')
    name, month = record.employee_name, record.month_label
    record.delete()
    log_activity(request, f"Deleted draft payslip for {name} — {month}", category='DELETE')
    messages.success(request, f"Draft payslip for {name} ({month}) deleted.")
    return redirect('payroll:payroll_records')


@login_required
@staff_member_required
def payslip(request, pk):
    record = _record_or_404(request, pk)
    is_admin = request.user.role == User.Role.ADMIN

    if not is_admin:
        if record.employee_id != request.user.id:
            messages.error(request, "Access Denied: You can only view your own payslips.")
            return redirect('payroll:payroll_home')
        if record.status not in (PayrollRecord.Status.RELEASED, PayrollRecord.Status.PAID):
            messages.error(request, "This payslip has not been released yet.")
            return redirect('payroll:payroll_home')

    employment = StaffEmployment.objects.filter(school=record.school, user=record.employee).select_related('department').first()

    return render(request, 'payroll/payslip.html', {
        'active': 'payroll',
        'record': record,
        'employment': employment,
        'is_admin': is_admin,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@staff_member_required
def my_payslips(request):
    records = PayrollRecord.objects.filter(
        employee=request.user,
        status__in=[PayrollRecord.Status.RELEASED, PayrollRecord.Status.PAID],
    ).order_by('-month')
    return render(request, 'payroll/my_payslips.html', {
        'active': 'payroll',
        'records': records,
        'unread_notifications': _unread_notifications(request),
    })


@login_required
@admin_required
def payroll_export(request):
    """Download payroll records (optionally one month) as an Excel workbook."""
    school = request.user.school
    month = request.GET.get('month', '')
    records = (
        PayrollRecord.objects.filter(school=school)
        .select_related('employee', 'employee__teacher_profile', 'employee__support_staff_profile')
        .order_by('month', 'employee__first_name')
    )
    if month and MONTH_RE.match(month):
        records = records.filter(month=month)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Payroll'
    ws.append(['Employee', 'Employee No', 'Role', 'Month', 'Gross (KES)', 'Deductions (KES)',
               'Net (KES)', 'Status', 'Payment Method', 'Reference', 'Generated'])
    for r in records:
        emp = StaffEmployment.objects.filter(user_id=r.employee_id).first()
        ws.append([
            r.employee_name,
            emp.employee_number if emp else '',
            r.employee.get_role_display(),
            r.month_label,
            float(r.gross_pay), float(r.total_deductions), float(r.net_pay),
            r.get_status_display(),
            r.get_payment_method_display() if r.payment_method else '',
            r.payment_reference,
            r.generated_at.strftime('%Y-%m-%d'),
        ])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(len(str(c.value or '')) for c in col) + 2

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    suffix = f'_{month}' if month else ''
    response['Content-Disposition'] = f'attachment; filename="payroll{suffix}.xlsx"'
    wb.save(response)
    return response


# ----------------------------------------------------------------------
# Notifications
# ----------------------------------------------------------------------
@login_required
@staff_member_required
def notifications(request):
    notes = PayrollNotification.objects.filter(user=request.user)
    notes.filter(is_read=False).update(is_read=True)
    return render(request, 'payroll/notifications.html', {
        'active': 'payroll',
        'notes': notes[:100],
        'unread_notifications': 0,
    })
