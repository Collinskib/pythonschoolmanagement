"""KPSEA / KJSEA / KSSEA national assessment document registers.

These modules do not create or alter official results — they record what the
school received, who each document was issued to, and what remains outstanding.
"""
import csv
import io
from datetime import date, timedelta

import openpyxl
from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import GradeDefinition, Notification, User
from portal.notifications import notify
from portal.views import admin_required, staff_required

from .models import AssessmentCohort, AssessmentRecord, Discrepancy

UNCOLLECTED_ALERT_DAYS = 30
DISCREPANCY_ALERT_DAYS = 7


def _level(level):
    level = (level or '').upper()
    if level not in AssessmentCohort.Level.values:
        return None
    return level


def _cohort(request, level, pk):
    return get_object_or_404(AssessmentCohort, pk=pk,
                             school=request.user.school, level=level)


def _is_admin(request):
    return request.user.role == User.Role.ADMIN


# --------------------------------------------------------------------------
# Module dashboard + cohorts
# --------------------------------------------------------------------------

@staff_required
def module_dashboard(request, level):
    level = _level(level)
    if not level:
        return redirect('certificates:manage_dashboard')
    school = request.user.school
    records = AssessmentRecord.objects.filter(school=school, cohort__level=level)
    counts = dict(records.values_list('status').annotate(n=Count('id')))
    received = sum(counts.get(s, 0) for s in ('RECEIVED', 'VERIFIED', 'ISSUED', 'ARCHIVED'))
    issued = counts.get('ISSUED', 0) + counts.get('ARCHIVED', 0)
    today = date.today()
    uncollected_old = records.filter(
        status__in=['RECEIVED', 'VERIFIED'],
        received_on__lt=today - timedelta(days=UNCOLLECTED_ALERT_DAYS))
    old_discrepancies = Discrepancy.objects.filter(
        school=school, record__cohort__level=level, status='OPEN',
        created_at__lt=timezone.now() - timedelta(days=DISCREPANCY_ALERT_DAYS))
    cohorts = (AssessmentCohort.objects
               .filter(school=school, level=level)
               .annotate(n=Count('records'),
                         n_issued=Count('records', filter=Q(records__status__in=['ISSUED', 'ARCHIVED'])))
               )
    return render(request, 'certificates/manage/module_dashboard.html', {
        'active': 'certificates', 'tab': level.lower(), 'is_admin': _is_admin(request),
        'level': level, 'level_label': dict(AssessmentCohort.Level.choices)[level],
        'counts': counts, 'total_records': records.count(),
        'received': received, 'issued': issued,
        'uncollected': max(received - issued, 0),
        'n_discrepancies': Discrepancy.objects.filter(
            school=school, record__cohort__level=level, status='OPEN').count(),
        'uncollected_old': uncollected_old[:10],
        'old_discrepancies': old_discrepancies[:10],
        'cohorts': cohorts,
        'grade_hint': {'KPSEA': 'Grade 6', 'KJSEA': 'Grade 9', 'KSSEA': 'Grade 12'}[level],
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
    })


@require_POST
@admin_required
def cohort_create(request, level):
    level = _level(level)
    if not level:
        return redirect('certificates:manage_dashboard')
    year = request.POST.get('year', '').strip()
    if not year.isdigit():
        messages.error(request, 'Enter a valid cohort year.')
        return redirect('certificates:module_dashboard', level=level)
    cohort, created = AssessmentCohort.objects.get_or_create(
        school=request.user.school, level=level, year=int(year),
        defaults={
            'grade_id': request.POST.get('grade') or None,
            'delivery_note': request.FILES.get('delivery_note'),
            'created_by': request.user,
        })
    log_activity(request, f'{"Opened" if created else "Reopened"} cohort {cohort}',
                 category='CREATE')
    return redirect('certificates:cohort_detail', level=level, pk=cohort.pk)


# --------------------------------------------------------------------------
# Register (cohort detail)
# --------------------------------------------------------------------------

@staff_required
def cohort_detail(request, level, pk):
    level = _level(level)
    cohort = _cohort(request, level, pk)
    records = cohort.records.select_related('student', 'verified_by').prefetch_related('discrepancies')
    status = request.GET.get('status', '')
    stream = request.GET.get('stream', '').strip()
    q = request.GET.get('q', '').strip()
    if status:
        records = records.filter(status=status)
    if stream:
        records = records.filter(stream_label__icontains=stream)
    if q:
        records = records.filter(
            Q(learner_name__icontains=q) | Q(index_no__icontains=q)
            | Q(admission_no__icontains=q))
    counts = dict(cohort.records.values_list('status').annotate(n=Count('id')))
    streams = (cohort.records.exclude(stream_label='')
               .values_list('stream_label', flat=True).distinct())
    return render(request, 'certificates/manage/cohort_detail.html', {
        'active': 'certificates', 'tab': level.lower(), 'is_admin': _is_admin(request),
        'level': level, 'cohort': cohort, 'records': records[:500],
        'counts': counts, 'statuses': AssessmentRecord.Status.choices,
        'streams': streams, 'f_status': status, 'f_stream': stream, 'f_q': q,
        'id_types': AssessmentRecord.IdType.choices,
        'open_discrepancies': Discrepancy.objects.filter(
            record__cohort=cohort, status='OPEN').select_related('record'),
    })


def _read_register_rows(upload):
    """name, index_no, admission_no, stream — CSV or XLSX."""
    if upload.name.lower().endswith('.xlsx'):
        ws = openpyxl.load_workbook(upload).active
        data = [[str(c.value or '').strip() for c in row] for row in ws.iter_rows()]
    else:
        data = list(csv.reader(io.TextIOWrapper(upload.file, encoding='utf-8-sig')))
    rows = []
    for i, row in enumerate(data):
        if not row or not any(row):
            continue
        if i == 0 and row[0].lower() in ('name', 'learner_name', 'learner'):
            continue
        rows.append({
            'name': row[0],
            'index_no': row[1] if len(row) > 1 else '',
            'adm': row[2] if len(row) > 2 else '',
            'stream': row[3] if len(row) > 3 else '',
        })
    return rows


@require_POST
@admin_required
def cohort_import(request, level, pk):
    level = _level(level)
    cohort = _cohort(request, level, pk)
    upload = request.FILES.get('roster')
    created = skipped = 0
    if upload:
        from portal.models import Student
        students = {s.admission_number.lower(): s for s in
                    Student.objects.filter(school=request.user.school)}
        for row in _read_register_rows(upload):
            if not row['name']:
                continue
            if row['index_no']:
                dupe = cohort.records.filter(index_no=row['index_no']).exists()
            else:
                dupe = cohort.records.filter(
                    learner_name__iexact=row['name'], admission_no=row['adm']).exists()
            if dupe:
                skipped += 1
                continue
            AssessmentRecord.objects.create(
                school=request.user.school, cohort=cohort,
                student=students.get(row['adm'].lower()),
                learner_name=row['name'], index_no=row['index_no'],
                admission_no=row['adm'], stream_label=row['stream'])
            created += 1
    log_activity(request, f'Imported {created} register rows into {cohort}',
                 details=f'{skipped} duplicates skipped', category='CREATE')
    messages.success(request, f'Imported {created} record(s); {skipped} duplicate(s) skipped.')
    return redirect('certificates:cohort_detail', level=level, pk=pk)


@require_POST
@admin_required
def cohort_receive(request, level, pk):
    """Log arrival of documents — marks selected/all REGISTERED records received."""
    level = _level(level)
    cohort = _cohort(request, level, pk)
    received_on = request.POST.get('received_on') or str(date.today())
    received_by = request.POST.get('received_by', '').strip() \
        or (request.user.get_full_name() or request.user.username)
    condition = request.POST.get('condition', '').strip() or 'Good'
    if request.FILES.get('delivery_note'):
        cohort.delivery_note = request.FILES['delivery_note']
        cohort.save(update_fields=['delivery_note'])
    ids = [i for i in request.POST.getlist('records') if i.isdigit()]
    qs = cohort.records.filter(status='REGISTERED')
    if ids:
        qs = qs.filter(pk__in=ids)
    n = qs.update(status='RECEIVED', received_on=received_on,
                  received_by=received_by, receive_condition=condition)
    log_activity(request, f'Received {n} documents for {cohort}',
                 details=f'Condition: {condition}', category='UPDATE')
    messages.success(request, f'{n} document(s) marked received.')
    return redirect('certificates:cohort_detail', level=level, pk=pk)


@require_POST
@admin_required
def cohort_verify(request, level, pk):
    """Check names/index numbers against the register; mismatches → discrepancies."""
    level = _level(level)
    cohort = _cohort(request, level, pk)
    ids = [i for i in request.POST.getlist('records') if i.isdigit()]
    qs = cohort.records.filter(status='RECEIVED')
    if ids:
        qs = qs.filter(pk__in=ids)
    verified = flagged = 0
    for record in qs:
        problems = []
        student = record.student
        if record.admission_no and not student:
            problems.append(f'Admission number {record.admission_no} not on school register')
        if student and record.learner_name and \
                record.learner_name.lower() not in (
                    f'{student.first_name} {student.last_name}'.lower(),
                    f'{student.last_name} {student.first_name}'.lower()):
            problems.append(
                f'Name "{record.learner_name}" does not match register '
                f'"{student.first_name} {student.last_name}"')
        if student and student.assessment_number and record.index_no \
                and student.assessment_number != record.index_no:
            problems.append(
                f'Index number {record.index_no} differs from register '
                f'{student.assessment_number}')
        if problems:
            flagged += 1
            for desc in problems:
                Discrepancy.objects.get_or_create(
                    school=request.user.school, record=record, description=desc[:300],
                    defaults={'created_by': request.user})
        else:
            record.status = 'VERIFIED'
            record.verified_on = date.today()
            record.verified_by = request.user
            record.save(update_fields=['status', 'verified_on', 'verified_by'])
            verified += 1
    log_activity(request, f'Verified {verified} documents for {cohort}',
                 details=f'{flagged} discrepancies flagged', category='UPDATE')
    messages.success(request, f'{verified} verified; {flagged} flagged with discrepancies.')
    return redirect('certificates:cohort_detail', level=level, pk=pk)


# --------------------------------------------------------------------------
# Per-record lifecycle
# --------------------------------------------------------------------------

@require_POST
@admin_required
def record_issue(request, level, pk):
    record = get_object_or_404(AssessmentRecord, pk=pk, school=request.user.school)
    if record.status not in ('VERIFIED', 'RECEIVED'):
        messages.error(request, 'Only received/verified documents can be issued.')
        return redirect('certificates:cohort_detail', level=record.cohort.level,
                        pk=record.cohort_id)
    record.status = 'ISSUED'
    record.issued_on = request.POST.get('issued_on') or date.today()
    record.collector_name = request.POST.get('collector_name', '').strip()
    record.collector_relation = request.POST.get('collector_relation', '').strip()
    record.collector_id_type = request.POST.get('collector_id_type', '')
    if request.FILES.get('proof_file'):
        record.proof_file = request.FILES['proof_file']
    record.notes = request.POST.get('notes', record.notes)
    record.save()
    log_activity(request, f'Issued {record.cohort.level} document for {record.learner_name}',
                 details=f'Collector: {record.collector_name} ({record.collector_relation})',
                 category='UPDATE')
    messages.success(request, f'Document issued to {record.collector_name or "collector"}.')
    return redirect('certificates:cohort_detail', level=record.cohort.level,
                    pk=record.cohort_id)


@require_POST
@admin_required
def record_archive(request, level, pk):
    record = get_object_or_404(AssessmentRecord, pk=pk, school=request.user.school)
    record.status = 'ARCHIVED'
    record.archived_on = date.today()
    record.save(update_fields=['status', 'archived_on'])
    log_activity(request, f'Archived {record.cohort.level} record for {record.learner_name}',
                 category='UPDATE')
    return redirect('certificates:cohort_detail', level=record.cohort.level,
                    pk=record.cohort_id)


# --------------------------------------------------------------------------
# Discrepancies
# --------------------------------------------------------------------------

@require_POST
@admin_required
def discrepancy_add(request, level, pk):
    record = get_object_or_404(AssessmentRecord, pk=pk, school=request.user.school)
    desc = request.POST.get('description', '').strip()
    if desc:
        Discrepancy.objects.create(school=request.user.school, record=record,
                                   description=desc[:300], created_by=request.user)
        log_activity(request, f'Discrepancy logged for {record.learner_name}',
                     details=desc[:200], category='OTHER')
        messages.success(request, 'Discrepancy logged.')
    return redirect('certificates:cohort_detail', level=record.cohort.level,
                    pk=record.cohort_id)


@require_POST
@admin_required
def discrepancy_resolve(request, level, pk):
    discrepancy = get_object_or_404(Discrepancy, pk=pk, school=request.user.school)
    discrepancy.status = 'RESOLVED'
    discrepancy.resolved_by = request.user
    discrepancy.resolved_at = timezone.now()
    discrepancy.save(update_fields=['status', 'resolved_by', 'resolved_at'])
    log_activity(request, f'Discrepancy resolved for {discrepancy.record.learner_name}',
                 category='UPDATE')
    messages.success(request, 'Discrepancy resolved.')
    return redirect('certificates:cohort_detail', level=level,
                    pk=discrepancy.record.cohort_id)


# --------------------------------------------------------------------------
# Replacement flow (lost documents)
# --------------------------------------------------------------------------

@require_POST
@staff_required
def record_replace_request(request, level, pk):
    record = get_object_or_404(AssessmentRecord, pk=pk, school=request.user.school)
    reason = request.POST.get('reason', '').strip()
    if not reason:
        messages.error(request, 'Give a reason for the replacement request.')
        return redirect('certificates:cohort_detail', level=level, pk=record.cohort_id)
    record.replacement_requested = True
    record.replacement_reason = reason[:255]
    record.save(update_fields=['replacement_requested', 'replacement_reason'])
    log_activity(request, f'Replacement requested for {record.learner_name}',
                 details=reason[:200], category='OTHER')
    admins = User.objects.filter(school=request.user.school, role='ADMIN', is_active=True)
    notify(request.user.school, admins, title='Document replacement requested',
           body=f'{record.learner_name} — {reason[:80]}',
           kind=Notification.Kind.GENERIC,
           link=f'/certificates/manage/modules/{record.cohort.level}/cohorts/{record.cohort_id}/',
           actor=request.user)
    messages.success(request, 'Replacement request sent for approval.')
    return redirect('certificates:cohort_detail', level=level, pk=record.cohort_id)


@require_POST
@admin_required
def record_replace_approve(request, level, pk):
    record = get_object_or_404(AssessmentRecord, pk=pk, school=request.user.school)
    new = AssessmentRecord.objects.create(
        school=record.school, cohort=record.cohort, student=record.student,
        learner_name=record.learner_name, index_no=record.index_no,
        admission_no=record.admission_no, stream_label=record.stream_label,
        status='REGISTERED', is_replacement=True, replaces=record,
        notes=f'Replacement for record #{record.pk}: {record.replacement_reason}')
    record.replacement_requested = False
    record.save(update_fields=['replacement_requested'])
    log_activity(request, f'Replacement approved for {record.learner_name}',
                 details=f'New record #{new.pk}', category='CREATE')
    messages.success(request, f'Replacement record #{new.pk} created.')
    return redirect('certificates:cohort_detail', level=level, pk=record.cohort_id)


# --------------------------------------------------------------------------
# Exports
# --------------------------------------------------------------------------

@admin_required
def cohort_export(request, level, pk):
    """Issuance register (Excel) — optional ?status=&from=&to= on issued_on."""
    level = _level(level)
    cohort = _cohort(request, level, pk)
    records = cohort.records.all()
    if request.GET.get('status'):
        records = records.filter(status=request.GET['status'])
    if request.GET.get('from'):
        records = records.filter(issued_on__gte=request.GET['from'])
    if request.GET.get('to'):
        records = records.filter(issued_on__lte=request.GET['to'])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f'{level} register'
    ws.append(['Learner', 'Index no', 'Admission no', 'Stream', 'Status',
               'Received on', 'Received by', 'Verified on', 'Issued on',
               'Collector', 'Relationship', 'ID type', 'Replacement', 'Notes'])
    for r in records:
        ws.append([r.learner_name, r.index_no, r.admission_no, r.stream_label,
                   r.get_status_display(),
                   r.received_on.isoformat() if r.received_on else '',
                   r.received_by,
                   r.verified_on.isoformat() if r.verified_on else '',
                   r.issued_on.isoformat() if r.issued_on else '',
                   r.collector_name, r.collector_relation,
                   r.get_collector_id_type_display() if r.collector_id_type else '',
                   'Yes' if r.is_replacement else '', r.notes])
    log_activity(request, f'Exported {cohort} register', category='OTHER')
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{level}_{cohort.year}_register.xlsx"'
    wb.save(response)
    return response
