"""School clinic / nurse station — dashboard, records, vitals, meds, supplies."""
from datetime import date, timedelta

from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import Notification, OpsRole, Student, SupportStaffProfile
from portal.notifications import notify
from staffops.permissions import health_required

from .models import (
    ClinicSupply, HealthRecord, Immunization, MedicalProfile, MedicationLog,
    Vital,
)


def _students(request):
    return (Student.objects.filter(school=request.user.school, is_alumni=False, is_removed=False)
            .select_related('grade', 'stream').order_by('first_name', 'last_name'))


def _student(request, pk):
    return get_object_or_404(Student, pk=pk, school=request.user.school)


def _parse_dt(value, default=None):
    if not value:
        return default or timezone.now()
    try:
        dt = timezone.datetime.fromisoformat(value)
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
    except (ValueError, TypeError):
        return default or timezone.now()


def _record_context(request):
    return {
        'active': 'health',
        'record_types': HealthRecord.RecordType.choices,
        'severities': HealthRecord.Severity.choices,
        'outcomes': HealthRecord.Outcome.choices,
        'students': _students(request)[:600],
    }


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------

@health_required
def dashboard(request):
    school = request.user.school
    today = date.today()
    records = HealthRecord.objects.filter(school=school)
    month_start = today.replace(day=1)

    stats = {
        'today_visits': records.filter(incident_at__date=today).count(),
        'active_cases': records.filter(
            Q(outcome='ONGOING_TREATMENT') | Q(follow_up_required=True)).exclude(
            outcome='RECOVERED').count(),
        'followups_due': records.filter(
            follow_up_required=True,
            follow_up_date__lte=today + timedelta(days=1)).exclude(
            outcome='RECOVERED').count(),
        'critical': records.filter(severity__in=['SEVERE', 'CRITICAL']).exclude(
            outcome='RECOVERED').count(),
        'this_month': records.filter(incident_at__date__gte=month_start).count(),
        'vitals_total': Vital.objects.filter(school=school).count(),
        'meds_today': MedicationLog.objects.filter(
            school=school, given_at__date=today).count(),
        'immunizations': Immunization.objects.filter(school=school).count(),
        'emergencies': records.filter(record_type='EMERGENCY').count(),
        'checkups_month': records.filter(
            record_type='CHECKUP', incident_at__date__gte=month_start).count(),
        'referrals': records.exclude(hospital_name='').count(),
        'total_records': records.count(),
    }
    critical = (records.filter(severity__in=['SEVERE', 'CRITICAL'])
                .exclude(outcome='RECOVERED')
                .select_related('student')[:6])
    recent = records.select_related('student')[:10]
    low_stock = [s for s in ClinicSupply.objects.filter(school=school) if s.is_low]
    followups = (records.filter(follow_up_required=True, follow_up_date__isnull=False)
                 .exclude(outcome='RECOVERED')
                 .select_related('student').order_by('follow_up_date')[:8])
    return render(request, 'health/dashboard.html', {
        'active': 'health', 'tab': 'dashboard', 'stats': stats,
        'critical': critical, 'recent': recent, 'low_stock': low_stock,
        'followups': followups, 'today': today,
    })


# --------------------------------------------------------------------------
# Health records (clinic visit log)
# --------------------------------------------------------------------------

@health_required
def records(request):
    qs = (HealthRecord.objects.filter(school=request.user.school)
          .select_related('student', 'student__grade', 'student__stream'))
    rtype = request.GET.get('type', '')
    severity = request.GET.get('severity', '')
    q = request.GET.get('q', '').strip()
    if rtype:
        qs = qs.filter(record_type=rtype)
    if severity:
        qs = qs.filter(severity=severity)
    if q:
        qs = qs.filter(
            Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_number__icontains=q) | Q(complaint__icontains=q)
            | Q(diagnosis__icontains=q))
    return render(request, 'health/records.html', {
        **_record_context(request), 'tab': 'records', 'records': qs[:400],
        'f_type': rtype, 'f_severity': severity, 'f_q': q,
    })


def _fill_record(request, record):
    """Populate a HealthRecord from POST data."""
    record.record_type = request.POST.get('record_type') or 'ILLNESS'
    record.severity = request.POST.get('severity') or 'MILD'
    record.incident_at = _parse_dt(request.POST.get('incident_at'), record.incident_at)
    record.complaint = request.POST.get('complaint', '').strip()
    record.symptoms = request.POST.get('symptoms', '').strip()
    record.diagnosis = request.POST.get('diagnosis', '').strip()
    record.treatment_provided = request.POST.get('treatment_provided', '').strip()
    record.medication_given = request.POST.get('medication_given', '').strip()
    record.outcome = request.POST.get('outcome') or 'ONGOING_TREATMENT'
    record.hospital_name = request.POST.get('hospital_name', '').strip()
    record.follow_up_required = bool(request.POST.get('follow_up_required'))
    record.follow_up_date = request.POST.get('follow_up_date') or None
    record.follow_up_notes = request.POST.get('follow_up_notes', '').strip()
    record.parent_notified = bool(request.POST.get('parent_notified'))
    if record.parent_notified and not record.notified_at:
        record.notified_at = timezone.now()
    if not record.parent_notified:
        record.notified_at = None
    record.contacted_by = request.POST.get('contacted_by', '').strip()
    record.parent_response = request.POST.get('parent_response', '').strip()
    record.attended_by = request.POST.get('attended_by', '').strip() or \
        (request.user.get_full_name() or request.user.username)
    return record


@health_required
def record_form(request, pk=None):
    record = (get_object_or_404(HealthRecord, pk=pk, school=request.user.school)
              if pk else None)
    if request.method == 'POST':
        if record is None:
            record = HealthRecord(school=request.user.school,
                                  student=_student(request, request.POST.get('student')),
                                  created_by=request.user)
        _fill_record(request, record)
        record.save()
        log_activity(request,
                     f'{"Updated" if pk else "Logged"} health record for '
                     f'{record.student.first_name} {record.student.last_name}',
                     details=f'{record.get_record_type_display()} · {record.get_severity_display()}',
                     category='UPDATE' if pk else 'CREATE')
        if record.severity in ('SEVERE', 'CRITICAL'):
            admins = request.user.school.user_set.filter(role='ADMIN', is_active=True)
            notify(request.user.school, admins,
                   title=f'{record.get_severity_display()} health case',
                   body=f'{record.student} — {record.complaint or record.get_record_type_display()}',
                   kind=Notification.Kind.GENERIC,
                   link=f'/health/records/{record.pk}/', actor=request.user)
        messages.success(request, 'Health record saved.')
        return redirect('health:record_detail', pk=record.pk)
    return render(request, 'health/record_form.html', {
        **_record_context(request), 'tab': 'records', 'record': record,
        'now': timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
        'today': date.today().isoformat(),
    })


@health_required
def record_detail(request, pk):
    record = get_object_or_404(
        HealthRecord.objects.select_related('student', 'student__grade', 'student__stream'),
        pk=pk, school=request.user.school)
    return render(request, 'health/record_detail.html', {
        'active': 'health', 'tab': 'records', 'record': record,
        'vitals': record.vitals.all(),
        'meds': record.medication_logs.all(),
        'profile': getattr(record.student, 'medical_profile', None),
    })


@health_required
def record_pdf(request, pk):
    """Official branded PDF for one clinic visit / health record."""
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from portal.pdf_official import begin_official_pdf, safe_paragraph

    school = request.user.school
    record = get_object_or_404(
        HealthRecord.objects.select_related('student', 'student__grade', 'student__stream'),
        pk=pk, school=school)
    student = record.student
    student_name = f'{student.first_name} {student.last_name}'
    safe_admission = ''.join(
        ch if ch.isalnum() or ch in '-_' else '_'
        for ch in str(student.admission_number))
    filename = f"health_record_{safe_admission}_{record.pk}.pdf"
    nurse = (SupportStaffProfile.objects
             .filter(school=school, ops_role=OpsRole.NURSE,
                     revoked_at__isnull=True)
             .order_by('created_at').first())
    nurse_name = nurse.full_name if nurse else record.attended_by
    response, doc, elements, styles, _branding = begin_official_pdf(
        filename, 'OFFICIAL HEALTH RECORD', school, request.user,
        officer_role='Nurse', officer_name=nurse_name,
        officer_user_fallback=False)

    def _kv_table(rows):
        data = [[Paragraph(f'<b>{label}</b>', styles['Small']),
                 safe_paragraph(value, styles['OfficialBody'])]
                for label, value in rows]
        table = Table(data, colWidths=[42*mm, doc.width - 42*mm])
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f8fafc')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        return table

    klass = ''
    if student.grade:
        klass = str(student.grade)
        if student.stream:
            klass += f' — {student.stream.name}'
    incident_at = timezone.localtime(record.incident_at).strftime('%d %b %Y, %H:%M')
    elements.append(Paragraph('Learner &amp; visit details', styles['OfficialSection']))
    elements.append(_kv_table([
        ('Record reference', f'HR-{record.pk:05d}'),
        ('Learner', student_name),
        ('Admission number', student.admission_number),
        ('Class', klass or '—'),
        ('Record type', record.get_record_type_display()),
        ('Severity', record.get_severity_display()),
        ('Outcome', record.get_outcome_display()),
        ('Date & time', incident_at),
        ('Attended by', record.attended_by or '—'),
    ]))

    elements.append(Paragraph('Clinical notes', styles['OfficialSection']))
    elements.append(_kv_table([
        ('Chief complaint', record.complaint),
        ('Symptoms', record.symptoms),
        ('Diagnosis', record.diagnosis),
        ('Treatment provided', record.treatment_provided),
        ('Medication given', record.medication_given),
        ('Hospital referral', record.hospital_name or 'None'),
    ]))

    vitals = list(record.vitals.all())
    if vitals:
        elements.append(Paragraph('Linked vitals', styles['OfficialSection']))
        rows = [['Time', 'Temp', 'Pulse', 'BP', 'SpO2', 'Weight', 'Notes']]
        for vital in vitals:
            rows.append([
                timezone.localtime(vital.recorded_at).strftime('%d %b %H:%M'),
                f'{vital.temperature_c}°C' if vital.temperature_c is not None else '—',
                str(vital.pulse_bpm) if vital.pulse_bpm else '—',
                f'{vital.bp_systolic}/{vital.bp_diastolic}'
                if vital.bp_systolic and vital.bp_diastolic else '—',
                f'{vital.spo2}%' if vital.spo2 else '—',
                f'{vital.weight_kg}kg' if vital.weight_kg is not None else '—',
                vital.notes or '—',
            ])
        table = Table(rows, colWidths=[25*mm, 17*mm, 16*mm, 20*mm, 16*mm, 18*mm, None],
                      repeatRows=1)
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 7.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(table)

    medications = list(record.medication_logs.select_related('given_by'))
    if medications:
        elements.append(Paragraph('Medication administered', styles['OfficialSection']))
        rows = [['Time', 'Medication', 'Dosage', 'Given by', 'Notes']]
        for med in medications:
            giver = ''
            if med.given_by:
                giver = med.given_by.get_full_name() or med.given_by.username
            rows.append([
                timezone.localtime(med.given_at).strftime('%d %b %H:%M'),
                med.medication_name,
                med.dosage or '—',
                giver or '—',
                med.notes or '—',
            ])
        table = Table(rows, colWidths=[27*mm, 45*mm, 25*mm, 35*mm, None],
                      repeatRows=1)
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 7.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(table)

    elements.append(Paragraph('Follow-up &amp; parent communication', styles['OfficialSection']))
    follow_up = 'No follow-up required.'
    if record.follow_up_required:
        due = record.follow_up_date.strftime('%d %b %Y') if record.follow_up_date else 'date not set'
        follow_up = f'Follow-up due: {due}'
        if record.follow_up_notes:
            follow_up += f' — {record.follow_up_notes}'
    parent_note = 'Parent/guardian not yet notified.'
    if record.parent_notified:
        when = timezone.localtime(record.notified_at).strftime('%d %b %Y, %H:%M') if record.notified_at else 'time not recorded'
        parent_note = f'Parent/guardian notified on {when}'
        if record.contacted_by:
            parent_note += f' by {record.contacted_by}'
        if record.parent_response:
            parent_note += f'. Response: {record.parent_response}'
    elements.append(_kv_table([
        ('Follow-up', follow_up),
        ('Parent communication', parent_note),
    ]))

    elements.append(Spacer(1, 8*mm))
    elements.append(Paragraph(
        '<i>Confidential medical document — handle according to the school\'s '
        'learner-health privacy procedures.</i>', styles['Small']))
    doc.build(elements)
    log_activity(request, f'Downloaded health record PDF for {student_name}',
                 details=f'HR-{record.pk:05d}', category='EXPORT')
    return response


@require_POST
@health_required
def record_delete(request, pk):
    record = get_object_or_404(HealthRecord, pk=pk, school=request.user.school)
    log_activity(request, f'Deleted health record for {record.student}',
                 category='DELETE')
    record.delete()
    messages.success(request, 'Health record deleted.')
    return redirect('health:records')


# --------------------------------------------------------------------------
# Vitals
# --------------------------------------------------------------------------

@health_required
def vitals(request):
    qs = (Vital.objects.filter(school=request.user.school)
          .select_related('student', 'student__grade'))
    return render(request, 'health/vitals.html', {
        'active': 'health', 'tab': 'vitals', 'vitals': qs[:300],
        'students': _students(request)[:600],
    })


@require_POST
@health_required
def vital_new(request):
    student = _student(request, request.POST.get('student'))
    vital = Vital.objects.create(
        school=request.user.school, student=student,
        recorded_at=_parse_dt(request.POST.get('recorded_at')),
        temperature_c=request.POST.get('temperature_c') or None,
        pulse_bpm=request.POST.get('pulse_bpm') or None,
        bp_systolic=request.POST.get('bp_systolic') or None,
        bp_diastolic=request.POST.get('bp_diastolic') or None,
        weight_kg=request.POST.get('weight_kg') or None,
        height_cm=request.POST.get('height_cm') or None,
        spo2=request.POST.get('spo2') or None,
        notes=request.POST.get('notes', '').strip(),
        recorded_by=request.user,
    )
    log_activity(request, f'Recorded vitals for {student}', category='CREATE')
    messages.success(request, f'Vitals saved for {student.first_name}.')
    return redirect('health:vitals')


# --------------------------------------------------------------------------
# Medical profiles
# --------------------------------------------------------------------------

@health_required
def profiles(request):
    school = request.user.school
    q = request.GET.get('q', '').strip()
    students = _students(request)
    if q:
        students = students.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
            | Q(admission_number__icontains=q))
    if request.method == 'POST':
        student = _student(request, request.POST.get('student'))
        profile, _ = MedicalProfile.objects.get_or_create(
            school=school, student=student)
        profile.blood_group = request.POST.get('blood_group', 'UNKNOWN')
        profile.genotype = request.POST.get('genotype', '').strip()
        profile.allergies = request.POST.get('allergies', '').strip()
        profile.chronic_conditions = request.POST.get('chronic_conditions', '').strip()
        profile.emergency_notes = request.POST.get('emergency_notes', '').strip()
        profile.updated_by = request.user
        profile.save()
        log_activity(request, f'Updated medical profile for {student}', category='UPDATE')
        messages.success(request, f'Medical profile saved for {student.first_name}.')
        return redirect(f"{request.path}?q={student.admission_number}")
    return render(request, 'health/profiles.html', {
        'active': 'health', 'tab': 'profiles',
        'students': students[:100], 'f_q': q,
        'blood_groups': MedicalProfile.BloodGroup.choices,
        'with_profiles': set(MedicalProfile.objects.filter(school=school)
                             .values_list('student_id', flat=True)),
    })


# --------------------------------------------------------------------------
# Medication log
# --------------------------------------------------------------------------

@health_required
def medications(request):
    logs = (MedicationLog.objects.filter(school=request.user.school)
            .select_related('student', 'given_by')[:300])
    return render(request, 'health/medications.html', {
        'active': 'health', 'tab': 'medications', 'logs': logs,
        'students': _students(request)[:600],
    })


@require_POST
@health_required
def medication_new(request):
    student = _student(request, request.POST.get('student'))
    name = request.POST.get('medication_name', '').strip()
    if not name:
        messages.error(request, 'Medication name is required.')
        return redirect('health:medications')
    MedicationLog.objects.create(
        school=request.user.school, student=student,
        medication_name=name,
        dosage=request.POST.get('dosage', '').strip(),
        given_at=_parse_dt(request.POST.get('given_at')),
        given_by=request.user,
        notes=request.POST.get('notes', '').strip(),
    )
    log_activity(request, f'Medication given: {name} → {student}', category='CREATE')
    messages.success(request, f'{name} logged for {student.first_name}.')
    return redirect('health:medications')


# --------------------------------------------------------------------------
# Clinic supplies
# --------------------------------------------------------------------------

@health_required
def supplies(request):
    items = ClinicSupply.objects.filter(school=request.user.school)
    return render(request, 'health/supplies.html', {
        'active': 'health', 'tab': 'supplies',
        'supplies': items, 'low_count': sum(1 for s in items if s.is_low),
    })


@require_POST
@health_required
def supply_save(request, pk=None):
    school = request.user.school
    item = get_object_or_404(ClinicSupply, pk=pk, school=school) if pk else None
    if 'adjust' in request.POST and item is not None:
        try:
            delta = float(request.POST.get('adjust', 0))
        except ValueError:
            delta = 0
        item.quantity = max(0, float(item.quantity) + delta)
        item.updated_by = request.user
        item.save(update_fields=['quantity', 'updated_by', 'updated_at'])
        messages.success(request, f'{item.name}: {item.quantity:g} {item.unit}.')
        return redirect('health:supplies')
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'Supply name is required.')
        return redirect('health:supplies')
    if item is None:
        item = ClinicSupply(school=school, name=name)
    item.category = request.POST.get('category', '').strip()
    item.quantity = request.POST.get('quantity') or 0
    item.unit = request.POST.get('unit', 'pcs').strip() or 'pcs'
    item.reorder_level = request.POST.get('reorder_level') or 5
    item.notes = request.POST.get('notes', '').strip()
    item.updated_by = request.user
    item.save()
    log_activity(request, f'{"Updated" if pk else "Added"} supply {item.name}',
                 category='UPDATE' if pk else 'CREATE')
    messages.success(request, 'Supply saved.')
    return redirect('health:supplies')


# --------------------------------------------------------------------------
# Immunizations
# --------------------------------------------------------------------------

@health_required
def immunizations(request):
    qs = (Immunization.objects.filter(school=request.user.school)
          .select_related('student'))
    due = [i for i in qs if i.next_due and i.next_due <= date.today()]
    return render(request, 'health/immunizations.html', {
        'active': 'health', 'tab': 'immunizations', 'immunizations': qs[:300],
        'due': due, 'students': _students(request)[:600],
        'today': date.today(),
    })


@require_POST
@health_required
def immunization_new(request):
    student = _student(request, request.POST.get('student'))
    vaccine = request.POST.get('vaccine', '').strip()
    if not vaccine or not request.POST.get('given_on'):
        messages.error(request, 'Vaccine and date are required.')
        return redirect('health:immunizations')
    Immunization.objects.create(
        school=request.user.school, student=student, vaccine=vaccine,
        dose=request.POST.get('dose', '').strip(),
        given_on=request.POST['given_on'],
        next_due=request.POST.get('next_due') or None,
        given_by=request.user,
        notes=request.POST.get('notes', '').strip(),
    )
    log_activity(request, f'Immunization {vaccine} → {student}', category='CREATE')
    messages.success(request, f'{vaccine} recorded for {student.first_name}.')
    return redirect('health:immunizations')
