"""Aggregation layer for the main operations dashboard.

Every section is computed defensively: a missing app, empty table or bad row
must never break the dashboard — it degrades to an empty/zero panel instead.
All queries are strictly scoped to the user's school.
"""
import json
import logging
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Avg, Count, F, Q, Sum
from django.urls import reverse
from django.utils import timezone

from .models import (
    AcademicTerm, ActivityLog, Assessment, Attendance, Fine, Borrowing,
    GradeDefinition, Mark, Notification, PasswordResetRequest, SchoolEvent,
    StreamDefinition, Student, StudentFee, SubjectAssignment, TeacherProfile,
    Transaction, User,
)

logger = logging.getLogger(__name__)


def _safe(fn, default):
    """Run a section builder; on any failure return the default and log."""
    try:
        return fn()
    except Exception:
        logger.exception("dashboard section failed: %s", getattr(fn, '__name__', fn))
        return default


# ----------------------------------------------------------------------
# SVG helpers — server-generated sparklines/area charts (no JS chart lib)
# ----------------------------------------------------------------------
def sparkline_points(values, width=64, height=24, pad=2):
    """Normalize a numeric series into an SVG polyline points string."""
    vals = [float(v or 0) for v in values]
    if len(vals) < 2:
        vals = vals * 2 or [0, 0]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    step = (width - pad * 2) / (len(vals) - 1)
    pts = []
    for i, v in enumerate(vals):
        x = pad + i * step
        y = pad + (1 - (v - lo) / span) * (height - pad * 2)
        pts.append(f"{x:.1f},{y:.1f}")
    return ' '.join(pts)


def area_chart_paths(values, width=560, height=140, pad=6):
    """Build (line_path, area_path, dots) for the finance trend chart."""
    vals = [float(v or 0) for v in values]
    if len(vals) < 2:
        vals = vals * 2 or [0, 0]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    step = (width - pad * 2) / (len(vals) - 1)

    def pt(i, v):
        x = pad + i * step
        y = pad + (1 - (v - lo) / span) * (height - pad * 2 - 14)
        return x, y

    coords = [pt(i, v) for i, v in enumerate(vals)]
    line = 'M ' + ' L '.join(f"{x:.1f} {y:.1f}" for x, y in coords)
    area = (line + f" L {coords[-1][0]:.1f} {height - pad} L {coords[0][0]:.1f} {height - pad} Z")
    dots = [{'x': round(x, 1), 'y': round(y, 1), 'v': vals[i]} for i, (x, y) in enumerate(coords)]
    return {'line': line, 'area': area, 'dots': dots, 'width': width, 'height': height}


def money(value):
    """Compact KES formatting: 2.45M / 480k / 1,200."""
    v = float(value or 0)
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.2f}".rstrip('0').rstrip('.') + 'M'
    if abs(v) >= 10_000:
        return f"{v / 1_000:.0f}k"
    return f"{v:,.0f}"


def _active_term(school):
    return AcademicTerm.objects.filter(school=school, is_active=True).first()


# ----------------------------------------------------------------------
# Section builders
# ----------------------------------------------------------------------
def _finance(school, today):
    fees = StudentFee.objects.filter(school=school)
    txns = Transaction.objects.filter(school=school)

    total_billed = fees.aggregate(s=Sum('amount_due'))['s'] or Decimal('0')
    total_collected = fees.aggregate(s=Sum('amount_paid'))['s'] or Decimal('0')

    # Outstanding = positive balances only; credits tracked separately.
    bal_rows = list(fees.values('amount_due', 'amount_paid'))
    outstanding = sum(
        (r['amount_due'] or 0) - (r['amount_paid'] or 0) for r in bal_rows
        if (r['amount_due'] or 0) - (r['amount_paid'] or 0) > 0)
    credits = -sum(
        (r['amount_due'] or 0) - (r['amount_paid'] or 0) for r in bal_rows
        if (r['amount_due'] or 0) - (r['amount_paid'] or 0) < 0)
    collection_rate = round(float(total_collected) / float(total_billed) * 100, 1) if total_billed else 0

    month_start = today.replace(day=1)
    collected_month = txns.filter(
        verified=True, date__date__gte=month_start).aggregate(s=Sum('amount'))['s'] or Decimal('0')

    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    collected_prev = txns.filter(
        verified=True, date__date__gte=prev_month_start,
        date__date__lte=prev_month_end).aggregate(s=Sum('amount'))['s'] or Decimal('0')
    mom_delta = None
    if collected_prev:
        mom_delta = round((float(collected_month) - float(collected_prev)) / float(collected_prev) * 100)

    # Monthly trend — last 6 calendar months.
    buckets = {}
    six_back = (month_start - timedelta(days=1)).replace(day=1)
    for _ in range(4):  # step back until 6 months total
        six_back = (six_back - timedelta(days=1)).replace(day=1) if len(buckets) else six_back
        buckets[(six_back.year, six_back.month)] = 0.0
        if len(buckets) >= 5:
            break
    months = []
    cur = month_start
    for _ in range(6):
        months.append((cur.year, cur.month))
        cur = (cur - timedelta(days=1)).replace(day=1)
    months.reverse()
    first_month = date(months[0][0], months[0][1], 1)
    month_sums = {k: 0.0 for k in months}
    for d, amt in txns.filter(verified=True, date__date__gte=first_month).values_list('date', 'amount'):
        key = (d.year, d.month)
        if key in month_sums:
            month_sums[key] += float(amt)
    trend_labels = [date(y, m, 1).strftime('%b') for y, m in months]
    trend_values = [month_sums[k] for k in months]
    chart = area_chart_paths(trend_values)

    # 14-day collections sparkline.
    daily = []
    start = today - timedelta(days=13)
    day_sums = {start + timedelta(days=i): 0.0 for i in range(14)}
    for d, amt in txns.filter(verified=True, date__date__gte=start).values_list('date', 'amount'):
        dd = d.date() if hasattr(d, 'date') else d
        if dd in day_sums:
            day_sums[dd] += float(amt)
    daily = [day_sums[start + timedelta(days=i)] for i in range(14)]

    # Aging buckets on open invoices.
    now = timezone.now()
    aging = [0.0, 0.0, 0.0, 0.0]
    for f in fees.filter(status__in=('UNPAID', 'PARTIAL')).values('created_at', 'amount_due', 'amount_paid'):
        bal = float((f['amount_due'] or 0) - (f['amount_paid'] or 0))
        if bal <= 0:
            continue
        age = (now - f['created_at']).days if f['created_at'] else 0
        idx = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
        aging[idx] += bal
    aging_total = sum(aging) or 1.0
    aging_rows = [
        {'label': '0–30d', 'amount': aging[0], 'pct': round(aging[0] / aging_total * 100), 'color': '#fbbf24'},
        {'label': '31–60d', 'amount': aging[1], 'pct': round(aging[1] / aging_total * 100), 'color': '#f59e0b'},
        {'label': '61–90d', 'amount': aging[2], 'pct': round(aging[2] / aging_total * 100), 'color': '#f97316'},
        {'label': '90d+', 'amount': aging[3], 'pct': round(aging[3] / aging_total * 100), 'color': '#f43f5e'},
    ]

    top_debtors = list(
        fees.values('student__first_name', 'student__last_name', 'student__admission_number')
            .annotate(due=Sum('amount_due'), paid=Sum('amount_paid'))
            .annotate(bal=F('due') - F('paid'))
            .filter(bal__gt=0).order_by('-bal')[:3]
    )
    unverified_count = txns.filter(verified=False).count()
    unverified_total = txns.filter(verified=False).aggregate(s=Sum('amount'))['s'] or Decimal('0')

    return {
        'has_data': bool(total_billed),
        'total_billed': total_billed,
        'total_collected': total_collected,
        'collected_month': collected_month,
        'collected_month_display': money(collected_month),
        'mom_delta': mom_delta,
        'outstanding': outstanding,
        'outstanding_display': money(outstanding),
        'credits': credits,
        'collection_rate': collection_rate,
        'ring_dash': round(collection_rate / 100 * 176, 1),  # 2πr, r=28
        'trend_labels': trend_labels,
        'trend_values': trend_values,
        'chart': chart,
        'chart_json': json.dumps({'dots': chart['dots'], 'labels': trend_labels,
                                  'width': chart['width'], 'height': chart['height']}),
        'daily_spark': sparkline_points(daily),
        'aging': aging_rows,
        'top_debtors': [
            {'name': f"{d['student__first_name']} {d['student__last_name']}",
             'adm': d['student__admission_number'], 'bal': d['bal'],
             'bal_display': money(d['bal'])}
            for d in top_debtors
        ],
        'unverified_count': unverified_count,
        'unverified_total': unverified_total,
    }


def _attendance(school, today):
    qs = Attendance.objects.filter(school=school)
    if not qs.exists():
        return {'has_data': False}

    # Most recent marked date (today if marked, otherwise latest).
    latest = qs.filter(date__lte=today).order_by('-date').values_list('date', flat=True).first()
    if not latest:
        return {'has_data': False}
    rows = qs.filter(date=latest).values('status').annotate(c=Count('id'))
    counts = {'P': 0, 'A': 0, 'L': 0}
    for r in rows:
        counts[r['status']] = r['c']
    total = sum(counts.values()) or 1
    rate = round((counts['P'] + counts['L']) / total * 100, 1)

    # 14-day trend of attendance rate.
    start = today - timedelta(days=13)
    trend_rows = qs.filter(date__gte=start, date__lte=today).values('date', 'status').annotate(c=Count('id'))
    by_day = {}
    for r in trend_rows:
        d = by_day.setdefault(r['date'], {'P': 0, 'A': 0, 'L': 0})
        d[r['status']] = r['c']
    trend = []
    for i in range(14):
        day = start + timedelta(days=i)
        d = by_day.get(day)
        if d and sum(d.values()):
            trend.append(round((d['P'] + d['L']) / sum(d.values()) * 100, 1))
        else:
            trend.append(None)
    # Sparkline needs numbers — carry last known value forward over gaps.
    filled, last = [], 0.0
    for v in trend:
        if v is not None:
            last = v
        filled.append(last)

    # Yesterday rate for delta.
    yday_rate = None
    if len(trend) >= 2 and trend[-2] is not None and trend[-1] is not None:
        yday_rate = round(trend[-1] - trend[-2], 1)

    # Heatmap: per-class presence on the latest marked date.
    heat_rows = (qs.filter(date=latest)
                 .values('stream_id', 'stream__name', 'stream__grade__name', 'stream__grade__sequence', 'status')
                 .annotate(c=Count('id')))
    classes = {}
    for r in heat_rows:
        key = r['stream_id']
        c = classes.setdefault(key, {
            'name': r['stream__name'] or '—',
            'grade': r['stream__grade__name'] or '',
            'seq': r['stream__grade__sequence'] or 0,
            'P': 0, 'A': 0, 'L': 0,
        })
        c[r['status']] = r['c']
    heatmap = []
    for c in sorted(classes.values(), key=lambda x: (x['seq'], x['name'])):
        tot = c['P'] + c['A'] + c['L']
        pct = round((c['P'] + c['L']) / tot * 100) if tot else 0
        label = f"{c['grade']} {c['name']}".strip()
        heatmap.append({'label': label, 'pct': pct,
                        'level': 'high' if pct >= 90 else 'mid' if pct >= 75 else 'low'})

    unmarked = 0
    if latest == today:
        marked_streams = set(classes.keys())
        total_streams = StreamDefinition.objects.filter(school=school).count()
        unmarked = max(total_streams - len(marked_streams), 0)

    return {
        'has_data': True,
        'date': latest,
        'is_today': latest == today,
        'present': counts['P'], 'absent': counts['A'], 'late': counts['L'],
        'rate': rate,
        'delta': yday_rate,
        'trend': trend,
        'spark': sparkline_points(filled),
        'heatmap': heatmap[:24],
        'unmarked_streams': unmarked,
    }


def _academics(school, today):
    assessments = Assessment.objects.filter(school=school, is_active=True).prefetch_related('applicable_grades')
    if not assessments.exists():
        return {'has_data': False}

    # Prefer the assessment with the nearest upcoming deadline; else latest created.
    upcoming = [a for a in assessments if a.deadline and a.deadline >= today]
    current = min(upcoming, key=lambda a: a.deadline) if upcoming else assessments.order_by('-created_at').first()
    if not current:
        return {'has_data': False}

    applicable_ids = set(current.applicable_grades.values_list('id', flat=True))
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams').order_by('sequence')
    if applicable_ids:
        grades = grades.filter(id__in=applicable_ids)

    student_counts = (Student.objects.filter(school=school, is_alumni=False, is_removed=False)
                      .values('stream_id').annotate(c=Count('id')))
    stream_students = {r['stream_id']: r['c'] for r in student_counts}

    assignments = (SubjectAssignment.objects.filter(school=school)
                   .exclude(subject__name__icontains='test')
                   .values('grade_id', 'subject_id'))
    grade_subjects = {}
    for a in assignments:
        grade_subjects.setdefault(a['grade_id'], set()).add(a['subject_id'])

    mark_counts = (Mark.objects.filter(school=school, assessment=current)
                   .values('student__stream_id', 'subject_id').annotate(c=Count('id')))
    marks_map = {(m['student__stream_id'], m['subject_id']): m['c'] for m in mark_counts}

    rows, total_entered, total_expected = [], 0, 0
    for grade in grades:
        subjects = grade_subjects.get(grade.id) or set()
        n_subjects = len(subjects)
        if not n_subjects:
            continue
        entered = expected = 0
        gcount = 0
        for stream in grade.streams.all():
            scount = stream_students.get(stream.id, 0)
            gcount += scount
            expected += scount * n_subjects
            entered += sum(marks_map.get((stream.id, sid), 0) for sid in subjects)
        if expected:
            rows.append({'label': grade.name, 'pct': min(round(entered / expected * 100), 100),
                         'entered': entered, 'expected': expected})
            total_entered += entered
            total_expected += expected
    overall_pct = round(total_entered / total_expected * 100) if total_expected else 0

    # CBC performance-level distribution from this assessment's marks.
    cbc = {'EE': 0, 'ME': 0, 'AE': 0, 'BE': 0}
    for m in Mark.objects.filter(school=school, assessment=current).values('score', 'max_score')[:5000]:
        if not m['max_score']:
            continue
        pct = float(m['score']) / float(m['max_score']) * 100
        band = 'EE' if pct >= 80 else 'ME' if pct >= 60 else 'AE' if pct >= 40 else 'BE'
        cbc[band] += 1
    cbc_total = sum(cbc.values()) or 1
    cbc_rows = [
        {'band': 'EE', 'count': cbc['EE'], 'pct': round(cbc['EE'] / cbc_total * 100), 'color': '#10b981'},
        {'band': 'ME', 'count': cbc['ME'], 'pct': round(cbc['ME'] / cbc_total * 100), 'color': '#0ea5e9'},
        {'band': 'AE', 'count': cbc['AE'], 'pct': round(cbc['AE'] / cbc_total * 100), 'color': '#f59e0b'},
        {'band': 'BE', 'count': cbc['BE'], 'pct': round(cbc['BE'] / cbc_total * 100), 'color': '#f43f5e'},
    ]

    days_left = (current.deadline - today).days if current.deadline else None
    return {
        'has_data': True,
        'assessment': current,
        'days_left': days_left,
        'deadline_soon': days_left is not None and days_left <= 2,
        'rows': rows[:8],
        'overall_pct': overall_pct,
        'cbc': cbc_rows,
        'has_cbc': bool(sum(cbc.values())),
    }


def _attention(school, today, is_admin):
    """The needs-attention queue — actionable items only, ordered by severity."""
    items = []

    def add(severity, icon, label, detail, url_name, category, count=None):
        try:
            url = reverse(url_name)
        except Exception:
            url = '#'
        items.append({'severity': severity, 'icon': icon, 'label': label,
                      'detail': detail, 'url': url, 'category': category, 'count': count})

    # Unverified payments — money is stuck in reconciliation.
    unverified = Transaction.objects.filter(school=school, verified=False)
    uv_count = unverified.count()
    if uv_count:
        uv_total = unverified.aggregate(s=Sum('amount'))['s'] or 0
        add('high', 'cash', 'Unverified payments',
            f'KES {money(uv_total)} waiting to be reconciled', 'portal:finance_dashboard', 'Finance', uv_count)

    # Missing marks for the nearest-deadline assessment.
    assessments = Assessment.objects.filter(school=school, is_active=True)
    upcoming = assessments.filter(deadline__gte=today).order_by('deadline').first()
    if upcoming:
        days_left = (upcoming.deadline - today).days
        entered = Mark.objects.filter(school=school, assessment=upcoming).count()
        if entered == 0 or days_left <= 3:
            sev = 'high' if days_left <= 1 else 'mid'
            add(sev, 'pencil', f'Marks entry — {upcoming.name}',
                f'Deadline in {days_left}d' if days_left else 'Deadline today',
                'portal:marks_completion', 'Academics')

    # Draft exam schedules.
    try:
        from .models_portals import ExamSchedule
        drafts = ExamSchedule.objects.filter(school=school, status='DRAFT').count()
        if drafts:
            add('mid', 'calendar', 'Draft exam schedules',
                'Publish so teachers can plan invigilation', 'portal:schedule_list', 'Academics', drafts)
    except Exception:
        pass

    # Admissions pipeline.
    try:
        from .models_portals import AdmissionApplication, AdmissionEnquiry
        apps = AdmissionApplication.objects.filter(school=school, status__in=['APPLIED', 'APPROVED']).count()
        if apps:
            add('mid', 'user-plus', 'Applications awaiting review',
                'Applicants are waiting for a decision', 'portal:admissions_dashboard', 'Admissions', apps)
        enq = AdmissionEnquiry.objects.filter(school=school, status='NEW').count()
        if enq:
            add('low', 'inbox', 'New admission enquiries',
                'Follow up while interest is warm', 'portal:admissions_dashboard', 'Admissions', enq)
    except Exception:
        pass

    if is_admin:
        resets = PasswordResetRequest.objects.filter(
            school=school, status=PasswordResetRequest.Status.PENDING).count()
        if resets:
            add('mid', 'key', 'Staff password reset requests',
                'Verify the requester in person first', 'portal:password_reset_requests', 'Operations', resets)

        try:
            from payroll.models import LeaveRequest
            leaves = LeaveRequest.objects.filter(school=school, status='PENDING').count()
            if leaves:
                add('low', 'clock', 'Leave requests pending',
                    'Staff are waiting for approval', 'payroll:leave_list', 'Operations', leaves)
        except Exception:
            pass

        try:
            from certificates.models import Certificate
            certs = Certificate.objects.filter(school=school, status='PENDING').count()
            if certs:
                add('low', 'award', 'Certificates pending approval',
                    'Review and approve for issue', 'certificates:manage_dashboard', 'Operations', certs)
        except Exception:
            pass

        try:
            from staffops.models import LeaveOutSheet
            out = LeaveOutSheet.objects.filter(school=school, status='PENDING').count()
            if out:
                add('low', 'gate', 'Leave-out sheets pending',
                    'Students waiting at the gate', 'staffops:leaveout_list', 'Operations', out)
        except Exception:
            pass

    order = {'high': 0, 'mid': 1, 'low': 2}
    items.sort(key=lambda i: order.get(i['severity'], 3))
    return items


def _timeline(school, today):
    """Today / upcoming operational timeline."""
    items = []

    events = SchoolEvent.objects.filter(
        school=school, start_date__lte=today + timedelta(days=7),
        start_date__gte=today).order_by('start_date')[:6]
    for e in events:
        items.append({
            'kind': 'event',
            'when': 'Today' if e.start_date == today else e.start_date.strftime('%a %d %b'),
            'title': e.title,
            'meta': e.get_event_type_display(),
            'is_today': e.start_date == today,
            'live': False,
            'sort': (e.start_date.toordinal(), 0),
        })

    try:
        from darasa.models import VcSession
        now = timezone.now()
        sessions = (VcSession.objects.filter(school=school, status__in=['SCHEDULED', 'LIVE'],
                                             start_at__date__lte=today + timedelta(days=1),
                                             start_at__date__gte=today)
                    .select_related('stream', 'subject').order_by('start_at')[:5])
        for s in sessions:
            items.append({
                'kind': 'darasa',
                'when': timezone.localtime(s.start_at).strftime('%H:%M'),
                'title': s.title,
                'meta': f"{s.stream} · virtual class",
                'is_today': s.start_at.date() == today,
                'live': s.status == 'LIVE',
                'sort': (s.start_at.date().toordinal(), int(s.start_at.strftime('%H%M'))),
            })
    except Exception:
        pass

    try:
        from .models_portals import ExamPaper
        papers = (ExamPaper.objects.filter(school=school, day__date=today)
                  .select_related('subject', 'grade', 'session').order_by('session__order')[:5])
        for p in papers:
            items.append({
                'kind': 'exam',
                'when': p.session.label if p.session else 'Today',
                'title': f"{p.subject} — {p.grade}",
                'meta': 'Exam paper',
                'is_today': True,
                'live': False,
                'sort': (today.toordinal(), getattr(p.session, 'order', 0) if p.session else 0),
            })
    except Exception:
        pass

    items.sort(key=lambda i: i.get('sort', (0, 0)))
    return items[:8]


def _panels(school, today, is_admin):
    """Secondary role-gated panel data — all aggregates, no sensitive fields."""
    p = {}

    def admissions():
        from .models_portals import AdmissionApplication, AdmissionEnquiry
        funnel = []
        enq = AdmissionEnquiry.objects.filter(school=school).count()
        stages = [('Enquiries', enq)]
        for status, label in [('APPLIED', 'Applied'), ('APPROVED', 'Approved'),
                              ('OFFERED', 'Offered'), ('ADMITTED', 'Admitted')]:
            stages.append((label, AdmissionApplication.objects.filter(school=school, status=status).count()))
        top = max((c for _, c in stages), default=0) or 1
        for label, count in stages:
            funnel.append({'label': label, 'count': count, 'pct': max(round(count / top * 100), 4)})
        return {'funnel': funnel, 'has_data': any(c for _, c in stages)}

    def exams():
        from .models_portals import ExamSchedule
        out = {
            'drafts': ExamSchedule.objects.filter(school=school, status='DRAFT').count(),
            'published': ExamSchedule.objects.filter(school=school, status='PUBLISHED').count(),
        }
        try:
            from assessments.models import ExamAttempt
            out['marking'] = ExamAttempt.objects.filter(
                school=school, status='SUBMITTED').count() if hasattr(ExamAttempt, 'school') else 0
            out['awaiting_release'] = ExamAttempt.objects.filter(school=school, status='MARKED').count()
        except Exception:
            out['marking'] = out['awaiting_release'] = 0
        out['has_data'] = bool(out['drafts'] or out['published'])
        return out

    def darasa():
        from darasa.models import VcSession
        sessions = VcSession.objects.filter(school=school, start_at__date=today)
        return {
            'today': sessions.count(),
            'live': sessions.filter(status='LIVE').count(),
            'upcoming': sessions.filter(status='SCHEDULED').count(),
            'has_data': sessions.exists(),
        }

    def hr():
        from payroll.models import StaffAttendance, LeaveRequest, PayrollRecord
        att = StaffAttendance.objects.filter(school=school, date=today)
        return {
            'present': att.filter(status='PRESENT').count(),
            'absent': att.filter(status='ABSENT').count(),
            'leaves': LeaveRequest.objects.filter(school=school, status='PENDING').count(),
            'payroll_pending': PayrollRecord.objects.filter(school=school, status='PENDING').count(),
            'has_data': att.exists(),
        }

    def library():
        borrowed = Borrowing.objects.filter(school=school, status='ISSUED').count()
        overdue = Borrowing.objects.filter(
            school=school, status='ISSUED', due_date__lt=today).count()
        fines = Fine.objects.filter(school=school, status='PENDING').aggregate(s=Sum('amount'))['s'] or 0
        return {'borrowed': borrowed, 'overdue': overdue, 'fines': fines,
                'fines_display': money(fines), 'has_data': bool(borrowed or overdue)}

    def ops():
        from staffops.models import Visitor, LeaveOutSheet
        return {
            'visitors_inside': Visitor.objects.filter(school=school, time_out__isnull=True).count(),
            'students_out': LeaveOutSheet.objects.filter(school=school, status='RELEASED').count(),
            'leaveout_pending': LeaveOutSheet.objects.filter(school=school, status='PENDING').count(),
        }

    def meals():
        from meals.models import MealAttendance
        served = MealAttendance.objects.filter(school=school, date=today)
        return {'served_today': served.count(), 'has_data': served.exists()}

    def health():
        from health.models import HealthRecord
        recs = HealthRecord.objects.filter(school=school)
        followups = recs.filter(follow_up_date=today).count() if hasattr(HealthRecord, 'follow_up_date') else 0
        return {
            'today': recs.filter(incident_at__date=today).count() if hasattr(HealthRecord, 'incident_at') else 0,
            'followups': followups,
        }

    p['admissions'] = _safe(admissions, {'has_data': False, 'funnel': []})
    p['exams'] = _safe(exams, {'has_data': False, 'drafts': 0, 'published': 0, 'marking': 0, 'awaiting_release': 0})
    p['darasa'] = _safe(darasa, {'has_data': False, 'today': 0, 'live': 0, 'upcoming': 0})
    p['library'] = _safe(library, {'has_data': False, 'borrowed': 0, 'overdue': 0, 'fines': 0, 'fines_display': '0'})
    p['meals'] = _safe(meals, {'has_data': False, 'served_today': 0})
    if is_admin:
        p['hr'] = _safe(hr, {'has_data': False, 'present': 0, 'absent': 0, 'leaves': 0, 'payroll_pending': 0})
        p['ops'] = _safe(ops, {'visitors_inside': 0, 'students_out': 0, 'leaveout_pending': 0})
        p['health'] = _safe(health, {'today': 0, 'followups': 0})
    return p


def _activities(school, limit=7):
    rows = (ActivityLog.objects.filter(school=school)
            .select_related('user').order_by('-created_at')[:limit])
    out = []
    now = timezone.now()
    for a in rows:
        delta = now - a.created_at
        if delta.days >= 1:
            rel = f"{delta.days}d ago"
        elif delta.seconds >= 3600:
            rel = f"{delta.seconds // 3600}h ago"
        elif delta.seconds >= 60:
            rel = f"{delta.seconds // 60}m ago"
        else:
            rel = 'just now'
        cat_icon = {'CREATE': 'plus', 'UPDATE': 'pencil', 'DELETE': 'trash'}.get(a.category, 'dot')
        out.append({
            'actor': a.actor_name or (str(a.user) if a.user else 'System'),
            'action': a.action,
            'rel': rel,
            'icon': cat_icon,
            'category': a.category,
        })
    return out



def _onboarding(user, school, student_count, teacher_count):
    """Database-driven first-run activation checklist for school admins."""
    grade_count = GradeDefinition.objects.filter(school=school).count()
    stream_count = StreamDefinition.objects.filter(school=school).count()
    structure_done = grade_count > 0 and stream_count > 0
    teacher_done = teacher_count > 0
    student_done = student_count > 0

    steps = [
        {
            'label': 'Register school',
            'detail': 'Your school account is created.',
            'done': True,
            'icon': 'check',
            'url': '',
        },
        {
            'label': 'Configure grades & streams',
            'detail': 'Create the classes students will be placed in.',
            'done': structure_done,
            'icon': 'settings',
            'url': reverse('portal:structure'),
        },
        {
            'label': 'Add first teacher',
            'detail': 'Create the first staff account for the school.',
            'done': teacher_done,
            'icon': 'users',
            'url': reverse('portal:add_teacher'),
        },
        {
            'label': 'Add first student',
            'detail': 'Enroll one learner manually, by upload, or by scanning a register.',
            'done': student_done,
            'icon': 'user-plus',
            'url': reverse('portal:add_student'),
        },
    ]
    current_index = next((i for i, step in enumerate(steps) if not step['done']), len(steps) - 1)
    for i, step in enumerate(steps):
        step['current'] = i == current_index and not step['done']

    completed = sum(1 for step in steps if step['done'])
    activated = teacher_done and student_done
    return {
        'show': user.role == User.Role.ADMIN and completed < len(steps),
        'activated': activated,
        'steps': steps,
        'completed': completed,
        'total': len(steps),
        'percent': round((completed / len(steps)) * 100),
        'teacher_count': teacher_count,
        'student_count': student_count,
        'grade_count': grade_count,
        'stream_count': stream_count,
    }


def _palette_actions(is_admin):
    """Command-palette quick actions — label, sub, keywords, group, url."""
    def act(label, sub, keywords, group, url_name, icon):
        try:
            url = reverse(url_name)
        except Exception:
            return None
        return {'label': label, 'sub': sub, 'keywords': keywords, 'group': group, 'url': url, 'icon': icon}

    actions = [
        act('Add Student', 'Enroll a new learner', 'enroll register admission new learner', 'Create', 'portal:add_student', 'user-plus'),
        act('Enter Marks', 'Record assessment scores', 'scores grades cat exam results', 'Create', 'portal:marks_entry', 'pencil'),
        act('Record Payment', 'Capture a fee payment', 'fees mpesa cash receipt money', 'Create', 'portal:record_payment', 'cash'),
        act('Add Teacher', 'Register a staff member', 'staff educator new', 'Create', 'portal:add_teacher', 'users'),
        act('Students', 'Browse the learner register', 'learners list register', 'Go to', 'portal:student_list', 'students'),
        act('Teachers', 'Staff directory', 'staff list educators', 'Go to', 'portal:teacher_list', 'users'),
        act('Finance', 'Fees, payments and balances', 'money fees outstanding billed collected', 'Go to', 'portal:finance_dashboard', 'cash'),
        act('Exam Schedules', 'Draft and publish exam timetables', 'exams invigilation papers', 'Go to', 'portal:schedule_list', 'calendar'),
        act('Assessment Reports', 'Completion and performance analytics', 'reports analysis performance', 'Go to', 'portal:marks_completion', 'chart'),
        act('Timetable', 'Lesson scheduling', 'lessons periods classes schedule', 'Go to', 'portal:timetable_master', 'calendar'),
        act('Library', 'Books, borrowing and fines', 'books borrow overdue', 'Go to', 'portal:book_list', 'book'),
        act('Admissions', 'Enquiries and applications pipeline', 'applicants enrollment funnel', 'Go to', 'portal:admissions_dashboard', 'user-plus'),
        act('Virtual Classes', 'Mwalimu Darasa live sessions', 'darasa online lessons live', 'Go to', 'darasa:dashboard', 'video'),
        act('Notifications', 'Your notification inbox', 'alerts bell messages', 'Go to', 'portal:notifications', 'bell'),
        act('School Calendar', 'Events, holidays and exam days', 'events term dates', 'Go to', 'portal:academic_calendar', 'calendar'),
    ]
    if is_admin:
        actions += [
            act('Assessment Settings', 'Configure assessments and grading', 'setup grading scale', 'Admin', 'portal:assessment_settings', 'settings'),
            act('Password Reset Requests', 'Approve staff resets', 'security staff access', 'Admin', 'portal:password_reset_requests', 'key'),
            act('Student Payments', 'Selective learner purchases', 'entitlements pro learners', 'Admin', 'portal:payments_dashboard', 'cash'),
            act('Payroll', 'Staff pay and attendance', 'salary payslip hr', 'Admin', 'payroll:payroll_home', 'users'),
            act('School Structure', 'Grades, streams and pathways', 'classes streams setup', 'Admin', 'portal:structure', 'settings'),
            act('Biometric Settings', 'Passkeys and sign-in security', 'fingerprint faceid passkey security', 'Admin', 'portal:biometric_settings', 'key'),
        ]
    return [a for a in actions if a]


# ----------------------------------------------------------------------
# Main entry point
# ----------------------------------------------------------------------
def build_dashboard_context(user, school):
    today = timezone.localdate()
    is_admin = user.role == User.Role.ADMIN

    active_term = _active_term(school)
    student_qs = Student.objects.filter(school=school, is_alumni=False, is_removed=False)
    student_count = student_qs.count()
    gender = {'M': 0, 'F': 0}
    for r in student_qs.values('gender').annotate(c=Count('id')):
        if r['gender'] in gender:
            gender[r['gender']] = r['c']

    teacher_count = TeacherProfile.objects.filter(school=school).count()
    unread_notifications = Notification.objects.filter(
        school=school, recipient=user, is_read=False).count()

    finance = _safe(lambda: _finance(school, today), {'has_data': False, 'collected_month_display': '0',
                                                      'outstanding_display': '0', 'collection_rate': 0,
                                                      'aging': [], 'top_debtors': [], 'unverified_count': 0,
                                                      'chart': area_chart_paths([0, 0]), 'trend_labels': [],
                                                      'ring_dash': 0})
    attendance = _safe(lambda: _attendance(school, today), {'has_data': False})
    academics = _safe(lambda: _academics(school, today), {'has_data': False})
    attention_items = _safe(lambda: _attention(school, today, is_admin), [])
    timeline = _safe(lambda: _timeline(school, today), [])
    panels = _safe(lambda: _panels(school, today, is_admin), {})
    activities = _safe(lambda: _activities(school), [])

    # ---- KPI strip ----
    kpis = []

    def kpi(key, label, value, icon, url_name, subtext='', delta=None, delta_dir=None,
            spark=None, color='#4F46E5', suffix='', admin_only=False, raw=None, fmt=None):
        if admin_only and not is_admin:
            return
        try:
            url = reverse(url_name)
        except Exception:
            url = '#'
        kpis.append({'key': key, 'label': label, 'value': value, 'icon': icon, 'url': url,
                     'subtext': subtext, 'delta': delta, 'delta_dir': delta_dir,
                     'spark': spark, 'color': color, 'suffix': suffix,
                     'raw': raw, 'fmt': fmt})

    hour = timezone.localtime().hour
    greeting = 'Good morning' if hour < 12 else 'Good afternoon' if hour < 17 else 'Good evening'

    kpi('students', 'Active Students', student_count, 'students', 'portal:student_list',
        subtext=f"{gender['M']}M · {gender['F']}F", color='#4F46E5', raw=student_count)

    if attendance.get('has_data'):
        kpi('attendance', 'Attendance Today' if attendance['is_today'] else 'Attendance',
            attendance['rate'], 'check', 'portal:student_list',
            raw=attendance['rate'], suffix='%',
            subtext=f"{attendance['present']}P · {attendance['late']}L · {attendance['absent']}A",
            delta=attendance.get('delta'),
            delta_dir='up' if (attendance.get('delta') or 0) >= 0 else 'down',
            spark=attendance.get('spark'), color='#10B981')

    if finance.get('has_data'):
        mom = finance.get('mom_delta')
        kpi('collected', 'Collected This Month', finance['collected_month_display'],
            'cash', 'portal:finance_dashboard',
            subtext='KES, verified payments',
            delta=mom, delta_dir='up' if (mom or 0) >= 0 else 'down',
            spark=finance.get('daily_spark'), color='#4F46E5',
            raw=float(finance.get('collected_month') or 0), fmt='money')
        kpi('outstanding', 'Outstanding Fees', finance['outstanding_display'],
            'alert', 'portal:finance_dashboard',
            subtext=f"{finance.get('collection_rate', 0)}% collection rate",
            color='#F43F5E', raw=float(finance.get('outstanding') or 0), fmt='money')

    if academics.get('has_data'):
        dl = academics.get('days_left')
        sub = f"{academics['assessment'].name}"
        if dl is not None:
            sub += f" · {'today' if dl == 0 else str(dl) + 'd left'}"
        kpi('marks', 'Marks Completion', academics['overall_pct'], 'pencil', 'portal:marks_completion',
            subtext=sub, suffix='%', color='#0EA5E9', raw=academics['overall_pct'])

    adm = panels.get('admissions') or {}
    if adm.get('has_data'):
        open_apps = sum(f['count'] for f in adm['funnel'] if f['label'] in ('Applied', 'Approved'))
        kpi('admissions', 'Open Applications', open_apps, 'user-plus', 'portal:admissions_dashboard',
            subtext='Admissions pipeline', color='#8B5CF6', raw=open_apps)

    approvals = 0
    if is_admin:
        approvals += PasswordResetRequest.objects.filter(
            school=school, status=PasswordResetRequest.Status.PENDING).count()
    approvals += sum(i.get('count') or 0 for i in attention_items if i['category'] == 'Operations')
    if approvals:
        kpi('approvals', 'Pending Approvals', approvals, 'key', 'portal:password_reset_requests' if is_admin else 'portal:dashboard',
            subtext='Need your decision', color='#F59E0B', raw=approvals)

    hrp = panels.get('hr') or {}
    if is_admin and hrp.get('has_data'):
        kpi('staff', 'Staff Present Today', hrp['present'], 'users', 'payroll:payroll_home',
            subtext=f"{hrp['absent']} absent", color='#10B981', admin_only=True, raw=hrp['present'])

    return {
        'school': school,
        'is_admin': is_admin,
        'greeting': greeting,
        'active_term': active_term,
        'today': today,
        'student_count': student_count,
        'teacher_count': teacher_count,
        'unread_notifications': unread_notifications,
        'pro_days_left': (school.pro_expiry_date - today).days
            if school.is_paid and school.pro_expiry_date else None,
        'kpis': kpis,
        'finance': finance,
        'attendance': attendance,
        'academics': academics,
        'attention_items': attention_items,
        'attention_count': len(attention_items),
        'timeline': timeline,
        'panels': panels,
        'activities': activities,
        'recent_students': student_qs.select_related('grade', 'stream').order_by('-id')[:6],
        'palette_actions': _palette_actions(is_admin),
        'onboarding': _onboarding(user, school, student_count, teacher_count),
        'pending_reset_count': PasswordResetRequest.objects.filter(
            school=school, status=PasswordResetRequest.Status.PENDING
        ).count() if is_admin else 0,
    }
