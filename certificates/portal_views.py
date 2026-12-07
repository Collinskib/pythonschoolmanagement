"""Certificate Management Portal — dashboard, lifecycle, generator, verify."""
import csv
import io
import zipfile
from datetime import date

import openpyxl
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    ActivityLog, GradeDefinition, Notification, StreamDefinition, Student,
    TeacherProfile, User,
)
from portal.notifications import notify
from portal.views import admin_required, staff_required

from .models import (
    AssessmentCohort, AssessmentRecord, Certificate, CertificateBatch,
    OfficialTemplate, Signatory,
)
from .official import (
    ensure_number, render_and_store, render_certificate_pdf, render_merged_pdf,
)

MAX_NAME_LENGTH = 60
BULK_SYNC_LIMIT = 20  # blueprint: bigger jobs should queue; we render on demand instead


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _is_admin(request):
    return request.user.role == User.Role.ADMIN


def _admin_users(school):
    return User.objects.filter(school=school, role=User.Role.ADMIN, is_active=True)


def _teacher_scope(request):
    """Class-teacher stream restriction, or None for unrestricted (admins)."""
    if _is_admin(request):
        return None
    profile = getattr(request.user, 'teacher_profile', None)
    if profile and profile.is_class_teacher and profile.assigned_grade_id:
        return {'grade_id': profile.assigned_grade_id,
                'stream_id': profile.assigned_stream_id}
    return {'grade_id': -1}  # teacher with no class assignment: no learners


def _scoped_students(request):
    qs = Student.objects.filter(school=request.user.school, is_alumni=False, is_removed=False)
    scope = _teacher_scope(request)
    if scope:
        qs = qs.filter(**{k: v for k, v in scope.items() if v})
    return qs.select_related('grade', 'stream')


def _base_url(request):
    return request.build_absolute_uri('/').rstrip('/')


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    return xff.split(',')[0].strip() if xff else request.META.get('REMOTE_ADDR', '')


def _ensure_default_templates(school):
    """Seed the five blueprint categories once per school."""
    defaults = [
        ('Official Academic', 'ACADEMIC', 'ACH', 'ACHIEVEMENT'),
        ('Official Co-Curricular', 'COCURRICULAR', 'CCA', 'APPRECIATION'),
        ('Official Graduation', 'GRADUATION', 'GRA', 'GRADUATION'),
        ('Official Leadership', 'LEADERSHIP', 'LEA', 'LEADERSHIP'),
        ('Official General', 'OTHER', 'CRT', 'APPRECIATION'),
    ]
    for name, category, code, title in defaults:
        OfficialTemplate.objects.get_or_create(
            school=school, name=name,
            defaults={'category': category, 'code': code, 'title_text': title},
        )


def _cert_pdf_gate(request, cert):
    """PDF paywall: a cert bound to a learner needs that learner's 'pro'
    coverage; a generic (no-student) cert is a school-level document."""
    from portal.payments import pdf_gate_school, pdf_gate_students
    if cert.student_id:
        return pdf_gate_students(request, [cert.student])
    return pdf_gate_school(request)


def _cert_queryset(request):
    return (Certificate.objects.filter(school=request.user.school)
            .select_related('template', 'student', 'batch')
            .prefetch_related('signatories'))


def _module_stats(school):
    """received vs issued vs uncollected per national-assessment level."""
    stats = {}
    for level, _label in AssessmentCohort.Level.choices:
        qs = AssessmentRecord.objects.filter(school=school, cohort__level=level)
        counts = dict(qs.values_list('status').annotate(n=Count('id')))
        registered = sum(counts.values())
        issued = counts.get('ISSUED', 0) + counts.get('ARCHIVED', 0)
        received = sum(counts.get(s, 0) for s in ('RECEIVED', 'VERIFIED', 'ISSUED', 'ARCHIVED'))
        stats[level] = {
            'registered': registered,
            'received': received,
            'issued': issued,
            'uncollected': received - issued if received >= issued else 0,
        }
    return stats


# --------------------------------------------------------------------------
# Dashboard & lists
# --------------------------------------------------------------------------

@staff_required
def dashboard(request):
    _ensure_default_templates(request.user.school)
    certs = _cert_queryset(request)
    counts = dict(certs.values_list('status').annotate(n=Count('id')))
    cat_counts = dict(certs.values_list('category').annotate(n=Count('id')))
    recent = certs[:8]
    pending_batch = (CertificateBatch.objects
                     .filter(school=request.user.school, status='PENDING')
                     .annotate(n=Count('certificates')))
    return render(request, 'certificates/manage/dashboard.html', {
        'active': 'certificates', 'tab': 'dashboard', 'is_admin': _is_admin(request),
        'counts': counts, 'total': certs.count(), 'cat_counts': cat_counts, 'recent': recent,
        'pending_batches': pending_batch,
        'module_stats': _module_stats(request.user.school),
        'categories': Certificate.Category.choices,
    })


@staff_required
def all_certificates(request):
    certs = _cert_queryset(request)
    status = request.GET.get('status', '')
    category = request.GET.get('category', '')
    q = request.GET.get('q', '').strip()
    if status:
        certs = certs.filter(status=status)
    if category:
        certs = certs.filter(category=category)
    if q:
        certs = certs.filter(
            Q(recipient_name__icontains=q) | Q(number__icontains=q)
            | Q(admission_no__icontains=q))
    return render(request, 'certificates/manage/all.html', {
        'active': 'certificates', 'tab': 'all', 'is_admin': _is_admin(request),
        'certificates': certs[:300],
        'statuses': Certificate.Status.choices, 'categories': Certificate.Category.choices,
        'f_status': status, 'f_category': category, 'f_q': q,
    })


@staff_required
def pending(request):
    certs = _cert_queryset(request).filter(status=Certificate.Status.PENDING)
    batches = (CertificateBatch.objects
               .filter(school=request.user.school, status=CertificateBatch.Status.PENDING)
               .annotate(n=Count('certificates')))
    return render(request, 'certificates/manage/pending.html', {
        'active': 'certificates', 'tab': 'pending', 'is_admin': _is_admin(request),
        'certificates': certs, 'batches': batches,
    })


@staff_required
def certificate_detail(request, pk):
    cert = get_object_or_404(_cert_queryset(request), pk=pk)
    return render(request, 'certificates/manage/detail.html', {
        'active': 'certificates', 'tab': 'all', 'is_admin': _is_admin(request),
        'cert': cert,
    })


# --------------------------------------------------------------------------
# Lifecycle actions
# --------------------------------------------------------------------------

def _transition(request, cert, action):
    """Blueprint lifecycle: Draft→Pending→Approved→Issued; Revoked from Approved|Issued."""
    ok, err = False, ''
    if action == 'submit' and cert.status in ('DRAFT',):
        cert.status = 'PENDING'
        ok = True
    elif action == 'approve' and cert.status == 'PENDING' and _is_admin(request):
        cert.status = 'APPROVED'
        cert.approved_by = request.user
        ok = True
    elif action == 'reject' and cert.status == 'PENDING' and _is_admin(request):
        cert.status = 'DRAFT'
        ok = True
    elif action == 'issue' and cert.status == 'APPROVED' and _is_admin(request):
        cert.status = 'ISSUED'
        cert.issued_at = timezone.now()
        cert.issued_by = request.user
        cert.collector_name = request.POST.get('collector_name', '').strip()
        ok = True
    elif action == 'revoke' and cert.status in ('APPROVED', 'ISSUED') and _is_admin(request):
        reason = request.POST.get('reason', '').strip()
        if not reason:
            err = 'A reason is required to revoke a certificate.'
        else:
            cert.status = 'REVOKED'
            cert.revoked_reason = reason
            cert.revoked_at = timezone.now()
            ok = True
    else:
        err = f'Cannot {action} a certificate in status {cert.get_status_display()}.'
    return ok, err


@require_POST
@staff_required
def certificate_action(request, pk, action):
    cert = get_object_or_404(Certificate, pk=pk, school=request.user.school)
    ok, err = _transition(request, cert, action)
    if ok:
        cert.save()
        log_activity(request, f'Certificate {action}: {cert.recipient_name}',
                     details=f'{cert.number or "unnumbered"} · {cert.get_status_display()}',
                     category='UPDATE')
        if action == 'submit':
            notify(request.user.school, _admin_users(request.user.school),
                   title='Certificate awaiting approval',
                   body=f'{cert.recipient_name} — {cert.template.name}',
                   kind=Notification.Kind.GENERIC,
                   link=reverse('certificates:manage_pending'), actor=request.user)
        elif action in ('approve', 'issue', 'revoke') and cert.created_by:
            notify(request.user.school, [cert.created_by],
                   title=f'Certificate {cert.get_status_display().lower()}',
                   body=f'{cert.number or ""} · {cert.recipient_name}',
                   kind=Notification.Kind.GENERIC,
                   link=reverse('certificates:manage_detail', args=[cert.pk]),
                   actor=request.user)
        messages.success(request, f'Certificate {cert.get_status_display().lower()}.')
    else:
        messages.error(request, err)
    return redirect(request.POST.get('next') or 'certificates:manage_detail', pk=pk)


@require_POST
@admin_required
def certificate_reissue(request, pk):
    """Corrections: revoke the old cert and create a linked draft with a new number."""
    old = get_object_or_404(Certificate, pk=pk, school=request.user.school)
    reason = request.POST.get('reason', '').strip() or f'Re-issue of {old.number or old.pk}'
    new = Certificate.objects.create(
        school=old.school, student=old.student, recipient_name=old.recipient_name,
        photo=old.photo,
        admission_no=old.admission_no, class_label=old.class_label,
        template=old.template, category=old.category, achievement=old.achievement,
        award_line=old.award_line, issue_date=date.today(), status='DRAFT',
        reissued_from=old, created_by=request.user,
    )
    new.signatories.set(old.signatories.all())
    if old.status in ('APPROVED', 'ISSUED'):
        old.status = 'REVOKED'
        old.revoked_reason = reason
        old.revoked_at = timezone.now()
        old.save(update_fields=['status', 'revoked_reason', 'revoked_at'])
    log_activity(request, f'Re-issued certificate {old.number or old.pk}',
                 details=f'New draft #{new.pk} for {new.recipient_name}', category='CREATE')
    messages.success(request, 'Re-issue draft created; the original was revoked.')
    return redirect('certificates:manage_detail', pk=new.pk)


# --------------------------------------------------------------------------
# PDF / preview
# --------------------------------------------------------------------------

@staff_required
def certificate_pdf(request, pk):
    cert = get_object_or_404(_cert_queryset(request), pk=pk)
    denied = _cert_pdf_gate(request, cert)
    if denied:
        return denied
    if cert.status == 'DRAFT':
        messages.error(request, 'Submit the certificate for approval before printing.')
        return redirect('certificates:manage_detail', pk=pk)
    render_and_store(cert, _base_url(request))
    log_activity(request, f'Printed certificate {cert.number}', category='OTHER')
    return FileResponse(cert.pdf_file.open(), as_attachment=True,
                        filename=f'{cert.number}.pdf')


@staff_required
def certificate_preview(request, pk):
    cert = get_object_or_404(_cert_queryset(request), pk=pk)
    denied = _cert_pdf_gate(request, cert)
    if denied:
        return denied
    data = render_certificate_pdf(cert, _base_url(request))
    return HttpResponse(data, content_type='application/pdf')


@require_POST
@staff_required
def preview_draft(request):
    """Unsaved live preview from the generator form."""
    template = get_object_or_404(OfficialTemplate, pk=request.POST.get('template'),
                                 school=request.user.school)
    student = None
    student_id = request.POST.get('student_id')
    if student_id:
        student = _scoped_students(request).filter(pk=student_id).first()
    cert = Certificate(
        school=request.user.school, template=template, category=template.category,
        student=student,
        recipient_name=request.POST.get('recipient_name', '').strip()
        or (f'{student.first_name} {student.last_name}' if student else 'Name Surname'),
        admission_no=request.POST.get('admission_no', '').strip(),
        achievement=request.POST.get('achievement', '').strip(),
        award_line=request.POST.get('award_line', '').strip(),
        issue_date=request.POST.get('issue_date') or date.today(),
    )
    if request.FILES.get('photo'):
        cert.photo = request.FILES['photo']
    denied = _cert_pdf_gate(request, cert)
    if denied:
        return denied
    data = render_certificate_pdf(cert, _base_url(request))
    return HttpResponse(data, content_type='application/pdf')


# --------------------------------------------------------------------------
# Generator — individual
# --------------------------------------------------------------------------

@staff_required
def generate(request):
    school = request.user.school
    _ensure_default_templates(school)
    templates = OfficialTemplate.objects.filter(school=school, is_active=True)
    students = _scoped_students(request)
    grades = GradeDefinition.objects.filter(school=school).order_by('sequence')

    if request.method == 'POST':
        template = get_object_or_404(OfficialTemplate, pk=request.POST.get('template'),
                                   school=school, is_active=True)
        student = None
        student_id = request.POST.get('student_id')
        if student_id:
            student = get_object_or_404(_scoped_students(request), pk=student_id)
        name = (student and f'{student.first_name} {student.last_name}') \
            or request.POST.get('recipient_name', '').strip()
        if not name:
            messages.error(request, 'Pick a learner or type a recipient name.')
            return redirect('certificates:manage_generate')
        if len(name) > MAX_NAME_LENGTH:
            messages.error(request, f'Name is too long (max {MAX_NAME_LENGTH} characters).')
            return redirect('certificates:manage_generate')
        issue_date = request.POST.get('issue_date') or str(date.today())
        cert = Certificate.objects.create(
            school=school, student=student, recipient_name=name,
            photo=request.FILES.get('photo'),
            admission_no=(student.admission_number if student
                          else request.POST.get('admission_no', '').strip()),
            class_label=(f'{student.grade} {student.stream or ""}'.strip() if student
                         else request.POST.get('class_label', '').strip()),
            template=template, category=template.category,
            achievement=request.POST.get('achievement', '').strip(),
            award_line=request.POST.get('award_line', '').strip(),
            issue_date=issue_date, created_by=request.user,
            status='PENDING' if request.POST.get('submit') else 'DRAFT',
        )
        cert.signatories.set(template.signatories.filter(active=True))
        log_activity(request, f'Created certificate for {name}',
                     details=template.name, category='CREATE')
        if cert.status == 'PENDING':
            notify(school, _admin_users(school), title='Certificate awaiting approval',
                   body=f'{name} — {template.name}', kind=Notification.Kind.GENERIC,
                   link=reverse('certificates:manage_pending'), actor=request.user)
            messages.success(request, 'Certificate submitted for approval.')
        else:
            messages.success(request, 'Draft saved.')
        return redirect('certificates:manage_detail', pk=cert.pk)

    return render(request, 'certificates/manage/generate.html', {
        'active': 'certificates', 'tab': 'generate', 'is_admin': _is_admin(request),
        'templates': templates, 'students': students[:500], 'grades': grades,
        'today': date.today().isoformat(),
    })


# --------------------------------------------------------------------------
# Generator — bulk
# --------------------------------------------------------------------------

def _read_upload_rows(upload):
    """Return list of dicts from a CSV/XLSX upload (admission_no|name, award?, achievement?)."""
    name = upload.name.lower()
    rows = []
    if name.endswith('.xlsx'):
        ws = openpyxl.load_workbook(upload).active
        data = [[str(c.value or '').strip() for c in row] for row in ws.iter_rows()]
    else:
        data = list(csv.reader(io.TextIOWrapper(upload.file, encoding='utf-8-sig')))
    for i, row in enumerate(data):
        if not row or not any(row):
            continue
        first = row[0].lower()
        if i == 0 and first in ('admission_no', 'adm', 'name', 'admission'):
            continue  # header
        rows.append({
            'key': row[0],
            'award': row[1] if len(row) > 1 else '',
            'achievement': row[2] if len(row) > 2 else '',
        })
    return rows


def _resolve_bulk(request, template):
    """Build review rows [{student?, name, adm, cls, award, achievement, error}]."""
    mode = request.POST.get('mode', 'stream')
    award = request.POST.get('award_line', '').strip()
    achievement = request.POST.get('achievement', '').strip()
    rows, seen = [], set()
    students = _scoped_students(request)

    def add(name, adm='', cls='', student=None, award_v=None, ach_v=None):
        name = (name or '').strip()
        key = adm or name.lower()
        err = ''
        if not name:
            err = 'Missing name'
        elif len(name) > MAX_NAME_LENGTH:
            err = f'Name too long (max {MAX_NAME_LENGTH})'
        elif key in seen:
            err = 'Duplicate in this batch'
        seen.add(key)
        rows.append({'student': student, 'name': name, 'adm': adm, 'cls': cls,
                     'award': award_v if award_v is not None else award,
                     'achievement': ach_v if ach_v is not None else achievement,
                     'error': err})

    if mode == 'stream':
        stream_id = request.POST.get('stream')
        for s in students.filter(stream_id=stream_id).order_by('first_name'):
            add(f'{s.first_name} {s.last_name}', s.admission_number,
                f'{s.grade} {s.stream or ""}'.strip(), s)
    elif mode == 'grade':
        grade_id = request.POST.get('grade')
        for s in students.filter(grade_id=grade_id).order_by('first_name'):
            add(f'{s.first_name} {s.last_name}', s.admission_number,
                f'{s.grade} {s.stream or ""}'.strip(), s)
    elif mode == 'manual':
        for s in students.filter(pk__in=request.POST.getlist('students')):
            add(f'{s.first_name} {s.last_name}', s.admission_number,
                f'{s.grade} {s.stream or ""}'.strip(), s)
    elif mode == 'text':
        for line in request.POST.get('names', '').replace('\r', '\n').split('\n'):
            if line.strip():
                add(line)
    elif mode == 'upload':
        upload = request.FILES.get('roster')
        if upload:
            for r in _read_upload_rows(upload):
                student = students.filter(admission_number__iexact=r['key']).first()
                if student:
                    add(f'{student.first_name} {student.last_name}',
                        student.admission_number,
                        f'{student.grade} {student.stream or ""}'.strip(),
                        student, r['award'] or None, r['achievement'] or None)
                else:
                    match = students.filter(
                        first_name__icontains=r['key'].split()[0] if r['key'] else ''
                    ).filter(last_name__icontains=r['key'].split()[-1] if r['key'] else '')
                    if match.exists():
                        s = match.first()
                        add(f'{s.first_name} {s.last_name}', s.admission_number,
                            f'{s.grade} {s.stream or ""}'.strip(), s,
                            r['award'] or None, r['achievement'] or None)
                    else:
                        rows.append({'student': None, 'name': r['key'], 'adm': '',
                                     'cls': '', 'award': r['award'],
                                     'achievement': r['achievement'],
                                     'error': 'Unknown admission number / name'})
    return rows


@staff_required
def bulk(request):
    school = request.user.school
    _ensure_default_templates(school)
    templates = OfficialTemplate.objects.filter(school=school, is_active=True)
    grades = GradeDefinition.objects.filter(school=school).order_by('sequence')
    students = _scoped_students(request)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    scope = _teacher_scope(request)
    if scope:
        streams = streams.filter(**{k: v for k, v in scope.items() if v})

    if request.method == 'POST' and request.POST.get('stage') == 'review':
        template = get_object_or_404(OfficialTemplate, pk=request.POST.get('template'),
                                   school=school, is_active=True)
        rows = _resolve_bulk(request, template)
        if not rows:
            messages.error(request, 'No learners matched — check your selection or file.')
            return redirect('certificates:manage_bulk')
        request.session['bulk_rows'] = [
            {k: v for k, v in r.items() if k != 'student'}
            | {'student_id': r['student'].pk if r['student'] else None}
            for r in rows
        ]
        request.session['bulk_meta'] = {
            'template': template.pk,
            'issue_date': request.POST.get('issue_date') or str(date.today()),
            'signatories': [int(s) for s in request.POST.getlist('signatories') if s.isdigit()],
        }
        errors = sum(1 for r in rows if r['error'])
        return render(request, 'certificates/manage/bulk_review.html', {
            'active': 'certificates', 'tab': 'generate', 'is_admin': _is_admin(request),
            'rows': rows, 'errors': errors, 'template': template,
            'issue_date': request.session['bulk_meta']['issue_date'],
        })

    if request.method == 'POST' and request.POST.get('stage') == 'confirm':
        rows = request.session.get('bulk_rows')
        meta = request.session.get('bulk_meta')
        if not rows or not meta:
            messages.error(request, 'Bulk session expired — start again.')
            return redirect('certificates:manage_bulk')
        template = get_object_or_404(OfficialTemplate, pk=meta['template'], school=school)
        valid = [r for r in rows if not r['error']]
        if not valid:
            messages.error(request, 'Every row has an error — nothing to create.')
            return redirect('certificates:manage_bulk')
        with transaction.atomic():
            batch = CertificateBatch.objects.create(
                school=school, template=template, created_by=request.user,
                status='PENDING',
                note=f'{len(valid)} certificate(s) · {template.name}')
            for r in valid:
                cert = Certificate.objects.create(
                    school=school, student_id=r['student_id'],
                    recipient_name=r['name'], admission_no=r['adm'],
                    class_label=r['cls'], template=template,
                    category=template.category, achievement=r['achievement'],
                    award_line=r['award'], issue_date=meta['issue_date'],
                    status='PENDING', batch=batch, created_by=request.user)
                sigs = (Signatory.objects.filter(pk__in=meta['signatories'], school=school)
                        if meta['signatories'] else template.signatories.filter(active=True))
                cert.signatories.set(sigs)
        request.session.pop('bulk_rows', None)
        request.session.pop('bulk_meta', None)
        log_activity(request, f'Bulk batch #{batch.pk} submitted',
                     details=f'{len(valid)} certificates · {template.name}', category='CREATE')
        notify(school, _admin_users(school), title='Certificate batch awaiting approval',
               body=f'Batch #{batch.pk}: {len(valid)} × {template.name}',
               kind=Notification.Kind.GENERIC,
               link=reverse('certificates:manage_pending'), actor=request.user)
        messages.success(request, f'Batch of {len(valid)} certificates submitted for approval.')
        return redirect('certificates:manage_batch', pk=batch.pk)

    signatories = Signatory.objects.filter(school=school, active=True)
    return render(request, 'certificates/manage/bulk.html', {
        'active': 'certificates', 'tab': 'generate', 'is_admin': _is_admin(request),
        'templates': templates, 'grades': grades, 'streams': streams,
        'students': students[:800], 'signatories': signatories,
        'today': date.today().isoformat(), 'is_teacher_scoped': bool(scope),
    })


@staff_required
def bulk_error_report(request):
    rows = request.session.get('bulk_rows') or []
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="bulk_errors.csv"'
    w = csv.writer(response)
    w.writerow(['name', 'admission_no', 'error'])
    for r in rows:
        if r['error']:
            w.writerow([r['name'], r['adm'], r['error']])
    return response


# --------------------------------------------------------------------------
# Batches
# --------------------------------------------------------------------------

@staff_required
def batch_detail(request, pk):
    batch = get_object_or_404(
        CertificateBatch.objects.annotate(n=Count('certificates')),
        pk=pk, school=request.user.school)
    certs = batch.certificates.select_related('template').all()
    return render(request, 'certificates/manage/batch_detail.html', {
        'active': 'certificates', 'tab': 'pending', 'is_admin': _is_admin(request),
        'batch': batch, 'certificates': certs,
    })


@require_POST
@admin_required
def batch_approve(request, pk):
    batch = get_object_or_404(CertificateBatch, pk=pk, school=request.user.school)
    n = batch.certificates.filter(status='PENDING').update(
        status='APPROVED', approved_by=request.user)
    batch.status = CertificateBatch.Status.APPROVED
    batch.save(update_fields=['status'])
    log_activity(request, f'Approved batch #{batch.pk}',
                 details=f'{n} certificates approved', category='UPDATE')
    if batch.created_by:
        notify(request.user.school, [batch.created_by],
               title='Certificate batch approved',
               body=f'Batch #{batch.pk}: {n} certificates ready to print',
               kind=Notification.Kind.GENERIC,
               link=reverse('certificates:manage_batch', args=[batch.pk]),
               actor=request.user)
    messages.success(request, f'Approved {n} certificate(s).')
    return redirect('certificates:manage_batch', pk=pk)


@staff_required
def batch_download(request, pk, kind):
    """Merged print-run PDF or a ZIP of individual PDFs (rendered on demand)."""
    batch = get_object_or_404(CertificateBatch, pk=pk, school=request.user.school)
    certs = list(batch.certificates.exclude(status__in=['DRAFT', 'REVOKED']))
    if not certs:
        messages.error(request, 'No approved certificates in this batch yet.')
        return redirect('certificates:manage_batch', pk=pk)
    from portal.payments import pdf_gate_school, pdf_gate_students
    batch_students = [c.student for c in certs]
    denied = (pdf_gate_students(request, batch_students)
              if all(batch_students) else pdf_gate_school(request))
    if denied:
        return denied
    base = _base_url(request)
    for cert in certs:
        ensure_number(cert)
    if kind == 'merged':
        data = render_merged_pdf(certs, base)
        log_activity(request, f'Merged print run batch #{batch.pk}',
                     details=f'{len(certs)} certificates', category='OTHER')
        response = HttpResponse(data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="batch_{batch.pk}_merged.pdf"'
        return response
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for cert in certs:
            data = render_certificate_pdf(cert, base)
            fname = f'{cert.admission_no or cert.number}_{cert.recipient_name}'.replace(' ', '_')
            zf.writestr(f'{fname}.pdf', data)
    log_activity(request, f'ZIP download batch #{batch.pk}',
                 details=f'{len(certs)} certificates', category='OTHER')
    buf.seek(0)
    response = HttpResponse(buf.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="batch_{batch.pk}.zip"'
    return response


# --------------------------------------------------------------------------
# Public verification (QR landing + manual lookup)
# --------------------------------------------------------------------------

VERIFY_LIMIT, VERIFY_WINDOW = 30, 60


def _verify_allowed(request):
    key = f'cert_verify_{_client_ip(request)}'
    data = cache.get(key, {'count': 0})
    data['count'] += 1
    cache.set(key, data, VERIFY_WINDOW)
    return data['count'] <= VERIFY_LIMIT


def verify_certificate(request, token=None):
    """Public page — shows name, type, issue date, school and Valid/Revoked only."""
    if not _verify_allowed(request):
        return render(request, 'certificates/verify.html',
                      {'rate_limited': True}, status=429)
    cert = None
    token = (token or request.GET.get('number') or '').strip()
    if token:
        cert = (Certificate.objects
                .select_related('template', 'school')
                .filter(Q(qr_token__iexact=token) | Q(number__iexact=token))
                .first())
    return render(request, 'certificates/verify.html', {'cert': cert, 'token': token})
