"""School meals management — plans, assignments, daily register, kitchen report."""
import csv
from datetime import date, timedelta

import openpyxl
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import AcademicTerm, GradeDefinition, StreamDefinition, Student
from staffops.permissions import meals_required

from .models import MealAssignment, MealAttendance, MealPlan, MealType


def _students(request):
    return (Student.objects.filter(school=request.user.school, is_alumni=False, is_removed=False)
            .select_related('grade', 'stream').order_by('first_name', 'last_name'))


def _student(request, pk):
    return get_object_or_404(Student, pk=pk, school=request.user.school)


def _posted_pk(request, name):
    try:
        return int(request.POST.get(name) or '')
    except (TypeError, ValueError):
        return None


def _current_term(school):
    return AcademicTerm.objects.filter(school=school, is_active=True).first()


def _assigned_qs(request):
    return (MealAssignment.objects.filter(school=request.user.school)
            .select_related('student', 'student__grade', 'student__stream', 'plan', 'term'))


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------

@meals_required
def dashboard(request):
    school = request.user.school
    today = date.today()
    assignments = _assigned_qs(request).filter(is_active=True)
    served_today = MealAttendance.objects.filter(school=school, date=today)
    per_meal = dict(served_today.values_list('meal_type').annotate(n=Count('id')))
    term = _current_term(school)
    revenue = (assignments.filter(term=term).aggregate(t=Sum('plan__term_fee'))['t']
               if term else None)
    return render(request, 'meals/dashboard.html', {
        'active': 'meals', 'tab': 'dashboard', 'today': today, 'term': term,
        'total_plans': MealPlan.objects.filter(school=school, is_active=True).count(),
        'total_students': assignments.count(),
        'served': {m: per_meal.get(m, 0) for m, _ in MealType.choices},
        'allergic': assignments.filter(has_allergy=True).count(),
        'revenue': revenue or 0,
        'recent_served': served_today.select_related('student', 'plan')[:10],
        'plans': MealPlan.objects.filter(school=school, is_active=True)
                .annotate(n=Count('assignments', filter=Q(assignments__is_active=True))),
    })


# --------------------------------------------------------------------------
# Meal plans
# --------------------------------------------------------------------------

@meals_required
def plans(request):
    qs = (MealPlan.objects.filter(school=request.user.school)
          .annotate(n=Count('assignments', filter=Q(assignments__is_active=True))))
    edit_plan = None
    if request.GET.get('edit'):
        edit_plan = MealPlan.objects.filter(pk=request.GET['edit'],
                                            school=request.user.school).first()
    return render(request, 'meals/plans.html', {
        'active': 'meals', 'tab': 'plans', 'plans': qs, 'edit_plan': edit_plan,
        'plan_types': MealPlan.PlanType.choices, 'meal_types': MealType.choices,
    })


def _fill_plan(request, plan):
    plan.name = request.POST.get('name', '').strip()
    plan.code = request.POST.get('code', '').strip().upper()
    plan.plan_type = request.POST.get('plan_type') or 'LUNCH_ONLY'
    plan.custom_meals = ','.join(
        m for m in request.POST.getlist('custom_meals')
        if m in MealType.values)
    plan.term_fee = request.POST.get('term_fee') or 0
    plan.daily_rate = request.POST.get('daily_rate') or 0
    plan.description = request.POST.get('description', '').strip()
    plan.is_active = bool(request.POST.get('is_active'))
    return plan


@require_POST
@meals_required
def plan_save(request, pk=None):
    school = request.user.school
    plan = get_object_or_404(MealPlan, pk=pk, school=school) if pk else None
    plan = _fill_plan(request, plan or MealPlan(school=school))
    if not plan.name:
        messages.error(request, 'Plan name is required.')
        return redirect('meals:plans')
    plan.save()
    log_activity(request, f'{"Updated" if pk else "Created"} meal plan {plan.name}',
                 category='UPDATE' if pk else 'CREATE')
    messages.success(request, f'Meal plan "{plan.name}" saved.')
    return redirect('meals:plans')


@require_POST
@meals_required
def plan_delete(request, pk):
    plan = get_object_or_404(MealPlan, pk=pk, school=request.user.school)
    if plan.assignments.exists():
        plan.is_active = False
        plan.save(update_fields=['is_active'])
        messages.warning(request, 'Plan has assigned students — deactivated instead of deleted.')
    else:
        plan.delete()
        log_activity(request, f'Deleted meal plan {plan.name}', category='DELETE')
        messages.success(request, 'Meal plan deleted.')
    return redirect('meals:plans')


# --------------------------------------------------------------------------
# Assignments
# --------------------------------------------------------------------------

@meals_required
def assignments(request):
    qs = _assigned_qs(request)
    plan_id = request.GET.get('plan', '')
    term_id = request.GET.get('term', '')
    stream_id = request.GET.get('stream', '')
    q = request.GET.get('q', '').strip()
    if plan_id:
        qs = qs.filter(plan_id=plan_id)
    if term_id:
        qs = qs.filter(term_id=term_id)
    if stream_id:
        qs = qs.filter(student__stream_id=stream_id)
    if q:
        qs = qs.filter(Q(student__first_name__icontains=q)
                       | Q(student__last_name__icontains=q)
                       | Q(student__admission_number__icontains=q))
    school = request.user.school
    edit_a = None
    if request.GET.get('edit'):
        edit_a = MealAssignment.objects.filter(pk=request.GET['edit'],
                                             school=school).first()
    return render(request, 'meals/assignments.html', {
        'active': 'meals', 'tab': 'assignments', 'assignments': qs[:400],
        'edit_a': edit_a,
        'plans': MealPlan.objects.filter(school=school, is_active=True),
        'terms': AcademicTerm.objects.filter(school=school).order_by('-year', 'name'),
        'streams': StreamDefinition.objects.filter(school=school).select_related('grade'),
        'students': _students(request)[:600],
        'f_plan': plan_id, 'f_term': term_id, 'f_stream': stream_id, 'f_q': q,
        'current_term': _current_term(school),
    })


@require_POST
@meals_required
def assignment_save(request, pk=None):
    school = request.user.school
    assignment = (get_object_or_404(MealAssignment, pk=pk, school=school)
                  if pk else None)
    plan = MealPlan.objects.filter(pk=_posted_pk(request, 'plan'),
                                   school=school).first()
    if plan is None:
        messages.error(request, 'Pick a meal plan to assign.')
        return redirect('meals:assignments')
    if assignment is None:
        student = Student.objects.filter(pk=_posted_pk(request, 'student'),
                                         school=school).first()
        if student is None:
            messages.error(request, 'Pick a learner to assign the plan to.')
            return redirect('meals:assignments')
        assignment = MealAssignment(
            school=school, plan=plan, student=student,
            assigned_by=request.user)
    else:
        assignment.plan = plan
    term_pk = _posted_pk(request, 'term')
    assignment.term_id = (term_pk
                          if AcademicTerm.objects.filter(pk=term_pk, school=school).exists()
                          else None)
    assignment.has_allergy = bool(request.POST.get('has_allergy'))
    assignment.allergy_details = request.POST.get('allergy_details', '').strip()
    assignment.is_active = bool(request.POST.get('is_active'))
    dupe = MealAssignment.objects.filter(
        school=school, student=assignment.student, plan=plan,
        term_id=assignment.term_id, is_active=True)
    if assignment.pk:
        dupe = dupe.exclude(pk=assignment.pk)
    if dupe.exists() and assignment.is_active:
        messages.warning(request, 'That learner already has this plan for the term.')
        return redirect('meals:assignments')
    assignment.save()
    log_activity(request,
                 f'{"Updated" if pk else "Assigned"} meal plan {plan.name} → {assignment.student}',
                 category='UPDATE' if pk else 'CREATE')
    messages.success(request, f'{assignment.student.first_name} → {plan.name}.')
    return redirect('meals:assignments')


@require_POST
@meals_required
def assignment_delete(request, pk):
    assignment = get_object_or_404(MealAssignment, pk=pk, school=request.user.school)
    log_activity(request, f'Removed meal assignment {assignment}', category='DELETE')
    assignment.delete()
    messages.success(request, 'Assignment removed.')
    return redirect('meals:assignments')


# --------------------------------------------------------------------------
# Daily register
# --------------------------------------------------------------------------

@meals_required
def daily(request):
    school = request.user.school
    day = request.GET.get('date') or str(date.today())
    qs = (MealAssignment.objects.filter(school=school, is_active=True)
          .select_related('student', 'student__grade', 'student__stream', 'plan')
          .order_by('student__grade__sequence', 'student__stream__name',
                    'student__first_name'))
    term = _current_term(school)
    if term and not request.GET.get('all_terms'):
        qs = qs.filter(Q(term=term) | Q(term__isnull=True))
    served = set(MealAttendance.objects.filter(school=school, date=day)
                 .values_list('student_id', 'meal_type'))
    rows = [{'assignment': a, 'meals': a.plan.meal_types,
             'served': {m: (a.student_id, m) in served for m in a.plan.meal_types}}
            for a in qs]
    counts = dict(MealAttendance.objects.filter(school=school, date=day)
                  .values_list('meal_type').annotate(n=Count('id')))
    return render(request, 'meals/daily.html', {
        'active': 'meals', 'tab': 'daily', 'rows': rows, 'day': day,
        'counts': counts, 'meal_types': MealType.choices, 'term': term,
        'all_terms': bool(request.GET.get('all_terms')),
    })


@require_POST
@meals_required
def daily_save(request):
    school = request.user.school
    day = parse_date(request.POST.get('date') or '') or date.today()
    served_keys = set(request.POST.getlist('served'))  # "studentId:MEAL"
    plan_map = {a.student_id: a.plan_id for a in
                MealAssignment.objects.filter(school=school, is_active=True)}
    # Only learners of this school may appear in the register — crafted ids
    # from another tenant are dropped.
    valid_ids = set(
        Student.objects.filter(school=school).values_list('id', flat=True))
    created = 0
    with transaction.atomic():
        for key in served_keys:
            student_id, _, meal = key.partition(':')
            if (not student_id.isdigit() or meal not in MealType.values
                    or int(student_id) not in valid_ids):
                continue
            _, was_created = MealAttendance.objects.get_or_create(
                school=school, student_id=int(student_id), date=day, meal_type=meal,
                defaults={'plan_id': plan_map.get(int(student_id)),
                          'served_by': request.user})
            created += int(was_created)
        # Un-serve: remove rows unticked in this submission for today
        keep = {(int(k.split(':')[0]), k.split(':')[1]) for k in served_keys
                if k.split(':')[0].isdigit()}
        for att in MealAttendance.objects.filter(school=school, date=day):
            if (att.student_id, att.meal_type) not in keep:
                att.delete()
    log_activity(request, f'Saved meal register for {day}',
                 details=f'{len(keep)} servings marked, {created} new', category='UPDATE')
    messages.success(request, f'Register saved for {day} — {len(keep)} servings.')
    return redirect(f'/meals/daily/?date={day}')


# --------------------------------------------------------------------------
# Kitchen report + export
# --------------------------------------------------------------------------

@meals_required
def kitchen_report(request):
    school = request.user.school
    day = request.GET.get('date') or str(date.today())
    term = _current_term(school)
    assignments = (MealAssignment.objects.filter(school=school, is_active=True)
                   .select_related('student', 'student__grade', 'student__stream', 'plan'))
    if term and not request.GET.get('all_terms'):
        assignments = assignments.filter(Q(term=term) | Q(term__isnull=True))

    expected = {m: [] for m, _ in MealType.choices}
    allergies = []
    for a in assignments:
        for m in a.plan.meal_types:
            expected[m].append(a)
        if a.has_allergy:
            allergies.append(a)
    served_counts = dict(MealAttendance.objects.filter(school=school, date=day)
                         .values_list('meal_type').annotate(n=Count('id')))
    return render(request, 'meals/kitchen_report.html', {
        'active': 'meals', 'tab': 'reports', 'day': day, 'term': term,
        'expected': expected, 'served': served_counts,
        'meal_types': MealType.choices, 'allergies': allergies,
    })


@meals_required
def pdf_export(request, kind):
    """Printable PDF of plans, assignments, the daily register, or the kitchen
    report — mirrors the on-screen filters of each page."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = request.user.school
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))
    cell = ParagraphStyle('MealCell', fontSize=8.5, leading=11)
    hcell = ParagraphStyle('MealCellH', parent=cell, fontName='Helvetica-Bold', textColor=colors.white)

    def doc_response(title, filename):
        resp = HttpResponse(content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="{filename}"'
        doc = SimpleDocTemplate(resp, pagesize=A4, topMargin=14*mm, bottomMargin=14*mm, title=title)
        els = [
            Paragraph(f"<b>{school.name}</b>", styles['Title']),
            Paragraph(f"{school.address or ''} &nbsp;|&nbsp; {school.contact_email or ''} &nbsp;|&nbsp; {school.phone or ''}", styles['Small']),
            Spacer(1, 4),
            Paragraph(f"<b>{title}</b>", styles['Heading2']),
            Spacer(1, 8),
        ]
        return resp, doc, els

    def grid(headers, rows):
        data = ([[Paragraph(str(h), hcell) for h in headers]]
                + [[Paragraph('' if c is None else str(c), cell) for c in r] for r in rows])
        t = Table(data, repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#d5d8dc')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f7f8f9')]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return t

    term = _current_term(school)
    day = request.GET.get('date') or str(date.today())

    if kind == 'plans':
        qs = (MealPlan.objects.filter(school=school)
              .annotate(n=Count('assignments', filter=Q(assignments__is_active=True))))
        resp, doc, els = doc_response(f"Meal plans — {timezone.now():%d/%m/%Y}", 'meal_plans.pdf')
        els.append(grid(
            ['Plan', 'Code', 'Type', 'Meals', 'Term fee', 'Daily rate', 'Diners', 'Active'],
            [[p.name, p.code or '—', p.get_plan_type_display(), p.meal_types_display(),
              f'{p.term_fee:,.2f}', f'{p.daily_rate:,.2f}', p.n,
              'Yes' if p.is_active else 'No'] for p in qs]))

    elif kind == 'assignments':
        qs = _assigned_qs(request)
        if request.GET.get('plan'):
            qs = qs.filter(plan_id=request.GET['plan'])
        if request.GET.get('term'):
            qs = qs.filter(term_id=request.GET['term'])
        if request.GET.get('stream'):
            qs = qs.filter(student__stream_id=request.GET['stream'])
        q = request.GET.get('q', '').strip()
        if q:
            qs = qs.filter(Q(student__first_name__icontains=q)
                           | Q(student__last_name__icontains=q)
                           | Q(student__admission_number__icontains=q))
        resp, doc, els = doc_response(f"Meal assignments — {timezone.now():%d/%m/%Y}", 'meal_assignments.pdf')
        els.append(grid(
            ['Student', 'Adm no', 'Class', 'Plan', 'Term', 'Allergy', 'Active'],
            [[f'{a.student.first_name} {a.student.last_name}',
              a.student.admission_number,
              f'{a.student.grade or ""} {a.student.stream or ""}'.strip(),
              a.plan.name, str(a.term or '—'),
              a.allergy_details or ('Yes' if a.has_allergy else ''),
              'Yes' if a.is_active else 'No'] for a in qs[:1000]]))

    elif kind == 'daily':
        qs = (MealAssignment.objects.filter(school=school, is_active=True)
              .select_related('student', 'student__grade', 'student__stream', 'plan')
              .order_by('student__grade__sequence', 'student__stream__name',
                        'student__first_name'))
        if term and not request.GET.get('all_terms'):
            qs = qs.filter(Q(term=term) | Q(term__isnull=True))
        served = set(MealAttendance.objects.filter(school=school, date=day)
                     .values_list('student_id', 'meal_type'))
        counts = dict(MealAttendance.objects.filter(school=school, date=day)
                      .values_list('meal_type').annotate(n=Count('id')))
        resp, doc, els = doc_response(f"Daily meal register — {day}", f'meal_register_{day}.pdf')
        els.append(Paragraph(
            'Served: ' + ', '.join(f'{label} {counts.get(k, 0)}' for k, label in MealType.choices),
            styles['Small']))
        els.append(Spacer(1, 8))
        meal_codes = [k for k, _ in MealType.choices]
        els.append(grid(
            ['Student', 'Adm no', 'Class', 'Plan'] + [label for _, label in MealType.choices],
            [[f'{a.student.first_name} {a.student.last_name}',
              a.student.admission_number,
              f'{a.student.grade or ""} {a.student.stream or ""}'.strip(),
              a.plan.name]
             + ['✓' if (a.student_id, m) in served else '—' for m in meal_codes]
             for a in qs]))

    elif kind == 'kitchen':
        assignments = (MealAssignment.objects.filter(school=school, is_active=True)
                       .select_related('student', 'student__grade', 'student__stream', 'plan'))
        if term and not request.GET.get('all_terms'):
            assignments = assignments.filter(Q(term=term) | Q(term__isnull=True))
        expected = {m: [] for m, _ in MealType.choices}
        allergies = []
        for a in assignments:
            for m in a.plan.meal_types:
                expected[m].append(a)
            if a.has_allergy:
                allergies.append(a)
        served_counts = dict(MealAttendance.objects.filter(school=school, date=day)
                             .values_list('meal_type').annotate(n=Count('id')))
        resp, doc, els = doc_response(f"Kitchen report — {day}", f'kitchen_report_{day}.pdf')
        for k, label in MealType.choices:
            diners = expected[k]
            els.append(Paragraph(
                f"<b>{label}</b> — {len(diners)} expected, {served_counts.get(k, 0)} served",
                styles['Heading3']))
            els.append(grid(
                ['Student', 'Adm no', 'Class', 'Plan', 'Allergy'],
                [[f'{a.student.first_name} {a.student.last_name}',
                  a.student.admission_number,
                  f'{a.student.grade or ""} {a.student.stream or ""}'.strip(),
                  a.plan.name,
                  a.allergy_details or ('Yes' if a.has_allergy else '')] for a in diners]))
            els.append(Spacer(1, 10))
        if allergies:
            els.append(Paragraph(f"<b>Allergy watch ({len(allergies)})</b>", styles['Heading3']))
            els.append(grid(
                ['Student', 'Class', 'Details'],
                [[f'{a.student.first_name} {a.student.last_name}',
                  f'{a.student.grade or ""} {a.student.stream or ""}'.strip(),
                  a.allergy_details or '—'] for a in allergies]))

    else:
        raise Http404

    els.append(Spacer(1, 10))
    els.append(Paragraph(f"Generated {timezone.now():%d/%m/%Y %H:%M} · {school.name}", styles['Small']))
    from portal.pdf_brand import pdf_page_fn
    _pdf_page = pdf_page_fn(school)
    doc.build(els, onFirstPage=_pdf_page, onLaterPages=_pdf_page)
    log_activity(request, f'Exported meals {kind} PDF', category='OTHER')
    return resp


@meals_required
def export(request):
    school = request.user.school
    fmt = request.GET.get('format', 'csv')
    qs = _assigned_qs(request)
    if request.GET.get('plan'):
        qs = qs.filter(plan_id=request.GET['plan'])
    if request.GET.get('term'):
        qs = qs.filter(term_id=request.GET['term'])
    headers = ['Student', 'Admission no', 'Class', 'Plan', 'Term',
               'Allergy', 'Term fee', 'Active']
    rows = [[f'{a.student.first_name} {a.student.last_name}',
             a.student.admission_number,
             f'{a.student.grade} {a.student.stream or ""}'.strip(),
             a.plan.name, str(a.term or ''),
             a.allergy_details or ('Yes' if a.has_allergy else ''),
             str(a.plan.term_fee), 'Yes' if a.is_active else 'No']
            for a in qs]
    log_activity(request, 'Exported meal assignments', category='OTHER')
    if fmt == 'xlsx':
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Meal assignments'
        ws.append(headers)
        for row in rows:
            ws.append(row)
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = 'attachment; filename="meal_assignments.xlsx"'
        wb.save(response)
        return response
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="meal_assignments.csv"'
    w = csv.writer(response)
    w.writerow(headers)
    w.writerows(rows)
    return response
