"""KPSEA / KJSEA leaving-certificate views (kjsea blueprint §3/§7)."""
import csv, io, json, re, zipfile
from datetime import date, datetime
from pathlib import Path
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .leaving import (KJSEA_COMPETENCY_BOXES, KJSEA_VALUE_BOXES, KJSEA_PCI_ROWS,
                      KJSEA_TICK_LABELS,
                      eligibility, exit_grade, merge_with_master, render_overlay,
                      suggest_payload)
from .models import (LeavingCertificate, LeavingCertPrintLog, LeavingCertSetting,
                     LeavingCertTemplate)
from portal.models import (GradeDefinition, SchoolBranding, Student, User)


def _gen_role(request):
    """Head, Deputy Head or Director of Studies may generate/edit."""
    if request.user.role == User.Role.ADMIN:
        return True
    tp = getattr(request.user, 'teacher_profile', None)
    return bool(tp and tp.admin_role in ('HEAD', 'DEPUTY_HEAD', 'DIRECTOR_STUDIES'))


def _head_only(request):
    """Approve / issue / revoke is Head of Institution only (blueprint §3)."""
    tp = getattr(request.user, 'teacher_profile', None)
    return bool(tp and tp.admin_role == 'HEAD')


def _deny(request, msg="Access denied."):
    messages.error(request, msg)
    return redirect('certificates:manage_dashboard')


def _settings(school):
    s, _ = LeavingCertSetting.objects.get_or_create(school=school)
    return s


def _master(school, kind):
    return (LeavingCertTemplate.objects
            .filter(school=school, kind=kind, active=True)
            .order_by('-created_at').first())


# Official locked masters shipped with the app — used when the school has no
# uploaded override (leaving_template_upload stays as a per-school override).
_BUNDLED_MASTERS = {
    'KPSEA': Path(__file__).resolve().parent / 'masters' / 'KPSEA.pdf',
    'KJSEA': Path(__file__).resolve().parent / 'masters' / 'KJSEA.pdf',
}


def _master_path(school, kind):
    tpl = _master(school, kind)
    if tpl and tpl.master_pdf:
        return tpl.master_pdf.path
    bundled = _BUNDLED_MASTERS.get(kind)
    return str(bundled) if bundled and bundled.exists() else None


def _build_pdf(cert):
    """Render overlay + merge onto the locked master (or blank page)."""
    school = cert.school
    settings = _settings(school)
    master_path = _master_path(school, cert.kind)
    sig = settings.signature_image.file if settings.signature_image else None
    stamp = settings.stamp_image.file if settings.stamp_image else None
    data = dict(cert.payload or {})
    if cert.assessment_no:
        data['assessment_no'] = cert.assessment_no
    if cert.upi:
        data['upi'] = cert.upi
    if cert.issue_date:
        data['issue_date'] = cert.issue_date.strftime('%d/%m/%Y')
    overlay, fit_warnings = render_overlay(
        cert.kind, data, ticks=(cert.payload or {}).get('ticks', []),
        pci=(cert.payload or {}).get('pci', {}),
        sig_img=sig, stamp_img=stamp, settings=settings)
    return merge_with_master(cert.kind, overlay, master_path,
                             settings.letter_to_a4), fit_warnings


@login_required
def leaving_dashboard(request, kind='KPSEA'):
    school = request.user.school
    kind = 'KJSEA' if kind == 'KJSEA' else 'KPSEA'
    if not _gen_role(request):
        return _deny(request)
    certs = (LeavingCertificate.objects.filter(school=school, kind=kind)
             .select_related('student', 'student__grade', 'student__stream'))
    exit_g = exit_grade(school, kind)
    leavers = Student.objects.filter(
        school=school, grade=exit_g, is_alumni=False, is_removed=False
    ).select_related('grade', 'stream').order_by('first_name', 'last_name') if exit_g else Student.objects.none()
    by_student = {c.student_id: c for c in certs}
    issues = [(s, eligibility(s, kind)[0]) for s in leavers
              if eligibility(s, kind)[0] and s.id not in by_student]
    return render(request, 'certificates/leaving/dashboard.html', {
        'kind': kind, 'certs': certs, 'leavers': leavers,
        'exit_grade': exit_g, 'issues': issues,
        'by_student': by_student,
        'is_head': _head_only(request), 'active': 'certificates',
        'master_set': bool(_master_path(school, kind)),
    })


@login_required
@require_POST
def leaving_generate(request, kind):
    """Create draft records for chosen learners (or all eligible)."""
    school = request.user.school
    kind = 'KJSEA' if kind == 'KJSEA' else 'KPSEA'
    if not _gen_role(request):
        return _deny(request)
    branding = SchoolBranding.objects.filter(school=school).first()
    settings = _settings(school)
    ids = request.POST.getlist('student_ids')
    qs = Student.objects.filter(school=school, id__in=ids) if ids else Student.objects.none()
    created, blocked = 0, []
    for s in qs:
        if LeavingCertificate.objects.filter(
                school=school, student=s, kind=kind).exclude(
                status=LeavingCertificate.Status.REVOKED).exists():
            blocked.append((s, 'Already has an active certificate'))
            continue
        errs, _ = eligibility(s, kind)
        if errs:
            blocked.append((s, '; '.join(errs)))
            continue
        payload = suggest_payload(s, school, branding, settings)
        LeavingCertificate.objects.create(
            school=school, student=s, kind=kind,
            serial_no=f'{kind}-{s.id}-{timezone.now():%Y%m%d%H%M%S}',
            assessment_no=payload['assessment_no'], upi=payload.get('upi', ''),
            payload=payload, created_by=request.user)
        created += 1
    if created:
        messages.success(request, f'{created} {kind} record(s) created.')
    for s, why in blocked:
        messages.warning(request, f'{s.first_name} {s.last_name}: {why}')
    return redirect('certificates:leaving', kind=kind)


_DETAIL_COLUMNS = {
    'admission_number': {'admission_number', 'admission_no', 'adm_no', 'adm', 'admission'},
    'first_name': {'first_name', 'firstname', 'given_name'},
    'last_name': {'last_name', 'lastname', 'surname', 'family_name'},
    'date_of_birth': {'date_of_birth', 'dob', 'birth_date'},
    'assessment_number': {'assessment_number', 'assessment_no', 'assessment', 'index_no', 'kpsea_index'},
    'upi': {'upi', 'unique_personal_identifier'},
}


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _norm_heading(value):
    return re.sub(r'[^a-z0-9]+', '_', _cell_text(value).lower()).strip('_')


def _read_leaving_detail_rows(upload):
    """Read a CSV/XLSX details sheet keyed by admission number."""
    if upload.name.lower().endswith('.xlsx'):
        import openpyxl
        ws = openpyxl.load_workbook(upload, data_only=True).active
        data = [list(row) for row in ws.iter_rows(values_only=True)]
    else:
        data = list(csv.reader(io.TextIOWrapper(upload.file, encoding='utf-8-sig')))

    header_i = next((i for i, row in enumerate(data)
                     if any(_cell_text(c) for c in row)), None)
    if header_i is None:
        raise ValueError('The file is empty.')
    headers = [_norm_heading(c) for c in data[header_i]]
    columns = {}
    for canonical, aliases in _DETAIL_COLUMNS.items():
        for idx, heading in enumerate(headers):
            if heading in aliases and canonical not in columns:
                columns[canonical] = idx
                break
    if 'admission_number' not in columns:
        raise ValueError('Missing required admission_number column.')

    rows = []
    for rownum, row in enumerate(data[header_i + 1:], start=header_i + 2):
        if not any(_cell_text(c) for c in row):
            continue
        record = {'rownum': rownum}
        for canonical, idx in columns.items():
            record[canonical] = row[idx] if idx < len(row) else ''
        rows.append(record)
    return rows


def _parse_detail_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _cell_text(value)
    if not text:
        return None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError('use YYYY-MM-DD or DD/MM/YYYY')


@login_required
@require_POST
def leaving_details_upload(request, kind):
    """Bulk-patch missing learner details from the leaving dashboard."""
    school = request.user.school
    kind = 'KJSEA' if kind == 'KJSEA' else 'KPSEA'
    if not _gen_role(request):
        return _deny(request)
    upload = request.FILES.get('details_file')
    if not upload:
        messages.error(request, 'Choose a CSV or XLSX file to upload.')
        return redirect('certificates:leaving', kind=kind)
    try:
        rows = _read_leaving_detail_rows(upload)
    except Exception as exc:
        messages.error(request, f'Could not read the upload: {exc}')
        return redirect('certificates:leaving', kind=kind)

    students = {
        (s.admission_number or '').strip().lower(): s
        for s in Student.objects.filter(school=school).exclude(admission_number='')
    }
    updated = unchanged = 0
    problems = []
    for row in rows:
        adm = _cell_text(row.get('admission_number'))
        if not adm:
            continue
        student = students.get(adm.lower())
        if not student:
            problems.append(f'Row {row["rownum"]}: no learner with admission number {adm}.')
            continue

        values = {}
        for field in ('first_name', 'last_name', 'assessment_number', 'upi'):
            value = _cell_text(row.get(field))
            if value and value != (getattr(student, field) or ''):
                values[field] = value
        dob_value = row.get('date_of_birth')
        if _cell_text(dob_value):
            try:
                parsed_dob = _parse_detail_date(dob_value)
            except ValueError as exc:
                problems.append(f'Row {row["rownum"]} ({adm}): invalid date of birth — {exc}.')
                continue
            if parsed_dob and parsed_dob != student.date_of_birth:
                values['date_of_birth'] = parsed_dob

        if not values:
            unchanged += 1
            continue
        for field, value in values.items():
            setattr(student, field, value)
        student.save(update_fields=list(values))
        updated += 1

    if updated:
        messages.success(request, f'Bulk upload updated {updated} learner record(s).')
    if unchanged:
        messages.info(request, f'{unchanged} row(s) had no new details to save.')
    for problem in problems[:5]:
        messages.warning(request, problem)
    if len(problems) > 5:
        messages.warning(request, f'…and {len(problems) - 5} more row(s) need attention.')
    return redirect('certificates:leaving', kind=kind)


@login_required
@require_POST
def leaving_quickfix(request, kind, student_id):
    """Patch missing Student fields straight from the leaving dashboard."""
    school = request.user.school
    kind = 'KJSEA' if kind == 'KJSEA' else 'KPSEA'
    if not _gen_role(request):
        return _deny(request)
    s = get_object_or_404(Student, pk=student_id, school=school)
    changed = []
    for f in ('first_name', 'last_name', 'assessment_number'):
        v = request.POST.get(f, '').strip()
        if v:
            setattr(s, f, v); changed.append(f)
    dob = request.POST.get('date_of_birth', '').strip()
    if dob:
        try:
            from datetime import date
            s.date_of_birth = date.fromisoformat(dob); changed.append('date_of_birth')
        except ValueError:
            messages.error(request, f'{s.first_name}: invalid date format.')
            return redirect('certificates:leaving', kind=kind)
    if changed:
        s.save(update_fields=changed)
        errs, _ = eligibility(s, kind)
        if errs:
            messages.warning(request, f'{s.first_name} {s.last_name}: still blocked — ' + '; '.join(errs))
        else:
            messages.success(request, f'{s.first_name} {s.last_name} updated — now eligible.')
    return redirect('certificates:leaving', kind=kind)


def _cert(request, pk):
    return get_object_or_404(LeavingCertificate, pk=pk, school=request.user.school)


@login_required
def leaving_edit(request, pk):
    cert = _cert(request, pk)
    if not _gen_role(request):
        return _deny(request)
    if not cert.is_editable:
        return _deny(request, 'Only Draft/Pending records can be edited.')
    if request.method == 'POST':
        p = dict(cert.payload or {})
        for k in ('learner_name', 'dob', 'entered_school', 'school_blank', 'enrolled_on',
                  'in_grade', 'left_on', 'at_grade', 'course_text', 'hoi_name',
                  'year_done', 'cc_report', 'social_report', 'csl_report',
                  'cocurricular', 'cocurricular2'):
            if k in request.POST:
                p[k] = request.POST[k]
        cert.assessment_no = request.POST.get('assessment_no', cert.assessment_no)
        cert.upi = request.POST.get('upi', cert.upi)
        if cert.kind == 'KJSEA':
            p['ticks'] = request.POST.getlist('ticks')
            p['pci'] = {a: request.POST.get(f'pci_{a}', '') for a, _ in KJSEA_PCI_ROWS}
        cert.payload = p
        cert.status = LeavingCertificate.Status.PENDING
        cert.save()
        return redirect('certificates:leaving_detail', pk=cert.pk)
    return render(request, 'certificates/leaving/edit.html', {
        'cert': cert, 'kind': cert.kind, 'p': cert.payload or {},
        'competencies': [(c, KJSEA_TICK_LABELS.get(c, c)) for c, _, _ in KJSEA_COMPETENCY_BOXES],
        'values': [(c, KJSEA_TICK_LABELS.get(c, c)) for c, _, _ in KJSEA_VALUE_BOXES],
        'pci_rows': KJSEA_PCI_ROWS, 'active': 'certificates',
    })


@login_required
def leaving_detail(request, pk):
    cert = _cert(request, pk)
    if not _gen_role(request):
        return _deny(request)
    return render(request, 'certificates/leaving/detail.html', {
        'cert': cert, 'p': cert.payload or {}, 'is_head': _head_only(request),
        'active': 'certificates',
    })


@login_required
def leaving_preview(request, pk):
    """On-screen exact-format PDF preview (spec step 5)."""
    cert = _cert(request, pk)
    if not _gen_role(request):
        return _deny(request)
    from portal.payments import pdf_gate_students
    denied = pdf_gate_students(request, [cert.student])
    if denied:
        return denied
    pdf, warns = _build_pdf(cert)
    if warns and cert.is_editable:
        messages.warning(request, 'Text too long in: ' + ', '.join(warns))
    return HttpResponse(pdf, content_type='application/pdf')


@login_required
@require_POST
def leaving_approve(request, pk):
    cert = _cert(request, pk)
    if not _head_only(request):
        return _deny(request, 'Only the Head of Institution can approve.')
    if cert.status != LeavingCertificate.Status.PENDING:
        return _deny(request, 'Only pending records can be approved.')
    cert.status = LeavingCertificate.Status.APPROVED
    cert.approved_by = request.user
    cert.save()
    return redirect('certificates:leaving_detail', pk=pk)


@login_required
@require_POST
def leaving_issue(request, pk):
    """Generate + freeze the PDF, stamp serial/hash (spec §3 step 7)."""
    cert = _cert(request, pk)
    if not _head_only(request):
        return _deny(request, 'Only the Head of Institution can issue.')
    if cert.status != LeavingCertificate.Status.APPROVED:
        return _deny(request, 'Approve the record before issuing.')
    errs, _ = eligibility(cert.student, cert.kind)
    if errs:
        return _deny(request, 'Cannot issue: ' + '; '.join(errs))
    tpl = _master(request.user.school, cert.kind)
    cert.template_version = tpl.version if tpl else 'v1'
    cert.issue_date = timezone.localdate()
    pdf, _ = _build_pdf(cert)
    from django.core.files.base import ContentFile
    cert.pdf.save(f'{cert.serial_no}.pdf', ContentFile(pdf), save=False)
    cert.sha256 = hashlib.sha256(pdf).hexdigest()
    cert.status = LeavingCertificate.Status.ISSUED
    cert.issued_at = timezone.now()
    cert.save()
    messages.success(request, f'Issued {cert.serial_no}.')
    return redirect('certificates:leaving_detail', pk=pk)


@login_required
def leaving_download(request, pk):
    """Reprint — always the stored file (spec §8), logged."""
    cert = _cert(request, pk)
    if not _gen_role(request):
        return _deny(request)
    from portal.payments import pdf_gate_students
    denied = pdf_gate_students(request, [cert.student])
    if denied:
        return denied
    if cert.pdf:
        LeavingCertPrintLog.objects.create(
            school=cert.school, certificate=cert, user=request.user)
        cert.print_count += 1
        cert.save(update_fields=['print_count'])
        return HttpResponse(cert.pdf.read(), content_type='application/pdf')
    pdf, _ = _build_pdf(cert)
    return HttpResponse(pdf, content_type='application/pdf')


@login_required
@require_POST
def leaving_revoke(request, pk):
    cert = _cert(request, pk)
    if not _head_only(request):
        return _deny(request, 'Only the Head of Institution can revoke.')
    reason = request.POST.get('reason', '').strip()
    if not reason:
        return _deny(request, 'A revoke reason is required.')
    cert.status = LeavingCertificate.Status.REVOKED
    cert.revoked_at = timezone.now()
    cert.revoke_reason = reason
    cert.save()
    return redirect('certificates:leaving_detail', pk=pk)


@login_required
@require_POST
def leaving_reissue(request, pk):
    """Revoked → new draft linked back (spec §3)."""
    old = _cert(request, pk)
    if not _head_only(request):
        return _deny(request)
    if old.status != LeavingCertificate.Status.REVOKED:
        return _deny(request, 'Only revoked records can be re-issued.')
    new = LeavingCertificate.objects.create(
        school=old.school, student=old.student, kind=old.kind,
        serial_no=old.serial_no + '-R', assessment_no=old.assessment_no,
        upi=old.upi, payload=dict(old.payload or {}), replaces=old,
        created_by=request.user)
    messages.success(request, f'Re-issued draft {new.serial_no} linked to {old.serial_no}.')
    return redirect('certificates:leaving_edit', pk=new.pk)


@login_required
def leaving_bulk(request, kind):
    """Combined PDF (one cert/page) or ZIP — spec §7 bulk."""
    school = request.user.school
    kind = 'KJSEA' if kind == 'KJSEA' else 'KPSEA'
    if not _gen_role(request):
        return _deny(request)
    certs = list(LeavingCertificate.objects.filter(
        school=school, kind=kind,
        status__in=[LeavingCertificate.Status.APPROVED, LeavingCertificate.Status.ISSUED]
    ).select_related('student').order_by('student__first_name'))
    if not certs:
        messages.warning(request, 'No approved/issued certificates to print.')
        return redirect('certificates:leaving', kind=kind)
    from portal.payments import pdf_gate_students
    denied = pdf_gate_students(request, [c.student for c in certs])
    if denied:
        return denied
    if request.GET.get('zip'):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for c in certs:
                pdf = c.pdf.read() if c.pdf else _build_pdf(c)[0]
                z.writestr(f'{kind}_{c.assessment_no or c.student.admission_number}_{c.student.last_name}.pdf', pdf)
        resp = HttpResponse(buf.getvalue(), content_type='application/zip')
        resp['Content-Disposition'] = f'attachment; filename="{kind}_certificates.zip"'
        return resp
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for c in certs:
        pdf = c.pdf.read() if c.pdf else _build_pdf(c)[0]
        writer.append(PdfReader(io.BytesIO(pdf)))
    out = io.BytesIO(); writer.write(out)
    resp = HttpResponse(out.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="{kind}_bulk.pdf"'
    return resp


@login_required
def leaving_register(request):
    """Issuance register — issued/revoked/reprinted with serial + hash."""
    if not _gen_role(request):
        return _deny(request)
    certs = (LeavingCertificate.objects.filter(school=request.user.school)
             .select_related('student').exclude(status=LeavingCertificate.Status.DRAFT))
    if request.GET.get('export') == 'xlsx':
        return _register_xlsx(request, certs)
    return render(request, 'certificates/leaving/register.html', {
        'certs': certs, 'active': 'certificates'})


def _register_xlsx(request, certs):
    """Excel export of the issuance register (blueprint §2: export to Excel)."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Issuance Register'
    ws.append(['Serial', 'Learner', 'Admission No', 'Kind', 'Status',
               'Issued At', 'SHA-256', 'Reprinted', 'Replaces'])
    for c in certs:
        ws.append([
            c.serial_no or '—',
            f'{c.student.first_name} {c.student.last_name}',
            c.student.admission_number or '—',
            c.kind, c.get_status_display(),
            c.issued_at.strftime('%d/%m/%Y %H:%M') if c.issued_at else '—',
            (c.sha256 or '—')[:16],
            c.print_count,
            str(c.replaces_id or '—'),
        ])
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="leaving_issuance_register.xlsx"'
    return resp


@login_required
def leaving_settings(request):
    school = request.user.school
    if request.user.role != User.Role.ADMIN:
        return _deny(request)
    s = _settings(school)
    if request.method == 'POST':
        s.kpsea_course_text = request.POST.get('kpsea_course_text', s.kpsea_course_text)
        s.use_signature_image = 'use_signature_image' in request.POST
        s.use_stamp_image = 'use_stamp_image' in request.POST
        s.letter_to_a4 = 'letter_to_a4' in request.POST
        if request.FILES.get('signature_image'):
            s.signature_image = request.FILES['signature_image']
        if request.FILES.get('stamp_image'):
            s.stamp_image = request.FILES['stamp_image']
        s.save()
        messages.success(request, 'Leaving-certificate settings saved.')
        return redirect('certificates:leaving_settings')
    return render(request, 'certificates/leaving/settings.html',
                  {'s': s, 'active': 'certificates'})


@login_required
def leaving_template_upload(request):
    """System-admin only: upload a locked master PDF per kind/version."""
    if not request.user.is_superuser:
        return _deny(request, 'Template management is restricted to system administrators.')
    school = request.user.school
    if request.method == 'POST':
        kind = request.POST.get('kind')
        f = request.FILES.get('master_pdf')
        if kind in ('KPSEA', 'KJSEA') and f:
            LeavingCertTemplate.objects.filter(school=school, kind=kind).update(active=False)
            t = LeavingCertTemplate.objects.create(
                school=school, kind=kind, version=request.POST.get('version', 'v1'),
                master_pdf=f, checksum=hashlib.sha256(f.read()).hexdigest(),
                uploaded_by=request.user)
            messages.success(request, f'{kind} master uploaded ({t.checksum[:12]}…).')
        return redirect('certificates:leaving_settings')
    return redirect('certificates:leaving_settings')
