"""Weekly teacher/prefect duty roster and student-council registry."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import escape
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    AdminRole, DutyRosterPrefect, DutyRosterTeacher, DutyRosterWeek,
    SchoolBranding, Student, StudentCouncilMember, TeacherProfile, User,
)
from portal.pdf_brand import logo_watermark_page_fn
from portal.payments import pdf_gate_school


def _staff_or_redirect(request):
    """Admins manage the roster; teachers may view it. Other portals stay out."""
    if request.user.role in (User.Role.ADMIN, User.Role.TEACHER):
        return None
    messages.error(request, 'Access Denied: duty rosters are only available to school staff.')
    return redirect('portal:dashboard')


def _admin_or_redirect(request):
    if request.user.role == User.Role.ADMIN:
        return None
    messages.error(request, 'Access Denied: only administrators can manage the duty roster.')
    return redirect('portal:duty_roster')


def _parse_bound(value):
    return parse_date(value) if value else None


def _filtered_rosters(school, params):
    rosters = (DutyRosterWeek.objects.filter(school=school)
               .prefetch_related(
                   'teacher_assignments__teacher__user',
                   'prefect_assignments__member__student__grade',
                   'prefect_assignments__member__student__stream'))
    q = (params.get('q') or '').strip()
    start = _parse_bound((params.get('from') or '').strip())
    end = _parse_bound((params.get('to') or '').strip())
    view = (params.get('view') or 'all').strip().lower()
    if view not in ('all', 'teachers', 'prefects'):
        view = 'all'
    if start:
        rosters = rosters.filter(week_end__gte=start)
    if end:
        rosters = rosters.filter(week_start__lte=end)
    if q:
        rosters = rosters.filter(
            Q(teacher_assignments__teacher__first_name__icontains=q)
            | Q(teacher_assignments__teacher__last_name__icontains=q)
            | Q(teacher_assignments__teacher__user__username__icontains=q)
            | Q(prefect_assignments__member__student__first_name__icontains=q)
            | Q(prefect_assignments__member__student__last_name__icontains=q)
            | Q(prefect_assignments__member__student__admission_number__icontains=q)
            | Q(prefect_assignments__member__position__icontains=q)
        ).distinct()
    if view == 'teachers':
        rosters = rosters.filter(teacher_assignments__isnull=False).distinct()
    elif view == 'prefects':
        rosters = rosters.filter(prefect_assignments__isnull=False).distinct()
    return rosters, {'q': q, 'start': start, 'end': end, 'view': view}


def _assign_week_numbers(school, rosters):
    """Attach stable chronological week numbers to a roster slice."""
    numbers = {
        pk: index for index, pk in enumerate(
            DutyRosterWeek.objects.filter(school=school)
            .order_by('week_start', 'id').values_list('pk', flat=True), start=1)
    }
    for roster in rosters:
        roster.week_number = numbers.get(roster.pk)
    return rosters


def _teacher_name(teacher):
    return f'{teacher.first_name} {teacher.last_name}'.strip() or teacher.user.username


def _prefect_label(member):
    student = member.student
    return (f'{member.position} — {student.first_name} {student.last_name} '
            f'({member.class_label}, Adm {student.admission_number})')


def _duty_officer(school):
    """First available deputy/principal signatory configured in the staff registry."""
    priority = (
        AdminRole.DEPUTY_HEAD,
        AdminRole.DP_ADMIN,
        AdminRole.DP_ACADEMICS,
        AdminRole.PRINCIPAL,
    )
    for role in priority:
        officer = (TeacherProfile.objects.filter(school=school, admin_role=role)
                   .select_related('user').order_by('first_name', 'last_name').first())
        if officer:
            return {
                'role': officer.role_title,
                'name': _teacher_name(officer),
                'signature': officer.signature,
            }
    return {
        'role': 'Deputy Head of Institution / Principal',
        'name': '',
        'signature': None,
    }


def _branded_duty_pdf(request, title, headers, rows, filename, col_widths=None):
    """Letterhead table PDF used by both the roster and council register."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate, Frame, PageTemplate, Paragraph, Table, TableStyle,
    )

    from portal.views import _draw_pdf_signature_footer
    from portal.views_portals import _pdf_header

    school = request.user.school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    branding = SchoolBranding.objects.filter(school=school).first()
    officer = _duty_officer(school)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    response['Cache-Control'] = 'no-store'
    doc = BaseDocTemplate(
        response, pagesize=landscape(A4), topMargin=12 * mm,
        bottomMargin=30 * mm, leftMargin=12 * mm, rightMargin=12 * mm)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id='normal')

    def _footer(canvas, document):
        _draw_pdf_signature_footer(
            canvas, document, branding=branding, user=None,
            officer_role=officer['role'], officer_sig=officer['signature'],
            officer_name=officer['name'])

    doc.addPageTemplates([PageTemplate(
        id='page', frames=[frame], onPage=logo_watermark_page_fn(school),
        onPageEnd=_footer)])

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))
    elements = []
    _pdf_header(elements, school, branding, title, styles)

    cell = ParagraphStyle('DutyCell', fontSize=8.5, leading=10.8)
    head_cell = ParagraphStyle('DutyHead', fontSize=8.5, leading=10.5, fontName='Helvetica-Bold')
    if col_widths:
        known = sum(w for w in col_widths if w is not None)
        flexible = sum(1 for w in col_widths if w is None)
        if flexible:
            col_widths = [(doc.width - known) / flexible if w is None else w for w in col_widths]
    data = [[Paragraph(escape(str(h)), head_cell) for h in headers]]
    data += [[Paragraph(str(v), cell) for v in row] for row in rows]
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cdced1')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0f1f2')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#fafbfc')]),
    ]))
    elements.append(table)
    doc.build(elements)
    return response


@login_required
def roster_list(request):
    denied = _staff_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    rosters, filters = _filtered_rosters(school, request.GET)
    rosters = _assign_week_numbers(school, list(rosters[:250]))
    for roster in rosters:
        roster.teacher_rows = list(roster.teacher_assignments.all())
        roster.prefect_rows = list(roster.prefect_assignments.all())
    return render(request, 'portal/duty_roster/list.html', {
        'rosters': rosters,
        'filters': filters,
        'active': 'duty_roster',
        'can_manage': request.user.role == User.Role.ADMIN,
    })


def _next_monday():
    today = timezone.localdate()
    return today + timedelta(days=(7 - today.weekday()) % 7 or 7)


@login_required
def roster_form(request, pk=None):
    denied = _admin_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    roster = get_object_or_404(DutyRosterWeek, pk=pk, school=school) if pk else None
    teachers = TeacherProfile.objects.filter(school=school).select_related('user').order_by('first_name', 'last_name')
    members = (StudentCouncilMember.objects.filter(school=school, is_active=True)
               .select_related('student__grade', 'student__stream')
               .order_by('position', 'student__first_name', 'student__last_name'))

    if request.method == 'POST':
        week_start = parse_date(request.POST.get('week_start', ''))
        week_end = parse_date(request.POST.get('week_end', ''))
        notes = request.POST.get('notes', '').strip()
        new_prefect_admission = request.POST.get('new_prefect_admission', '').strip()
        new_prefect_position = request.POST.get('new_prefect_position', '').strip()
        teacher_ids = []
        member_ids = []
        for raw in request.POST.getlist('teacher_ids'):
            if raw.isdigit():
                teacher_ids.append(int(raw))
        for raw in request.POST.getlist('member_ids'):
            if raw.isdigit():
                member_ids.append(int(raw))

        errors = []
        new_prefect_member = None
        if new_prefect_admission or new_prefect_position:
            if not new_prefect_admission or not new_prefect_position:
                errors.append('Enter both the admission number and leadership position to add a prefect directly.')
            else:
                student = Student.objects.filter(
                    school=school, admission_number__iexact=new_prefect_admission,
                    is_alumni=False, is_removed=False).first()
                if not student:
                    errors.append(f'No active student found with admission number {new_prefect_admission}.')
                else:
                    new_prefect_member = StudentCouncilMember.objects.filter(
                        school=school, student=student, position__iexact=new_prefect_position).first()
                    if new_prefect_member is None:
                        candidate = StudentCouncilMember(
                            school=school, student=student, position=new_prefect_position,
                            source=StudentCouncilMember.Source.MANUAL)
                        try:
                            candidate.full_clean()
                            new_prefect_member = candidate
                        except ValidationError as exc:
                            errors.append(f'Could not add council member: {"; ".join(exc.messages)}')

        if not week_start or not week_end:
            errors.append('Choose both the week start and end dates.')
        elif week_end < week_start:
            errors.append('The week end date cannot be before the start date.')
        if not teacher_ids and not member_ids and not new_prefect_member:
            errors.append('Choose at least one teacher or prefect on duty.')

        valid_teacher_ids = set(teachers.filter(pk__in=teacher_ids).values_list('pk', flat=True))
        valid_member_ids = set(members.filter(pk__in=member_ids).values_list('pk', flat=True))
        if len(valid_teacher_ids) != len(set(teacher_ids)) or len(valid_member_ids) != len(set(member_ids)):
            errors.append('One or more selected people are not available for this school.')

        overlap = DutyRosterWeek.objects.filter(
            school=school, week_start__lte=week_end, week_end__gte=week_start)
        if roster:
            overlap = overlap.exclude(pk=roster.pk)
        if week_start and week_end and overlap.exists():
            errors.append(f'Another roster already overlaps {overlap.first().date_label}.')

        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            with transaction.atomic():
                if new_prefect_member is not None:
                    if new_prefect_member.pk:
                        new_prefect_member.position = new_prefect_position
                        new_prefect_member.is_active = True
                        new_prefect_member.source = StudentCouncilMember.Source.MANUAL
                        new_prefect_member.save(update_fields=['position', 'is_active', 'source', 'updated_at'])
                    else:
                        new_prefect_member.save()
                    member_ids.append(new_prefect_member.pk)
                if roster is None:
                    roster = DutyRosterWeek.objects.create(
                        school=school, week_start=week_start, week_end=week_end,
                        notes=notes, created_by=request.user)
                else:
                    roster.week_start = week_start
                    roster.week_end = week_end
                    roster.notes = notes
                    roster.save(update_fields=['week_start', 'week_end', 'notes', 'updated_at'])
                    roster.teacher_assignments.all().delete()
                    roster.prefect_assignments.all().delete()
                for order, teacher_id in enumerate(dict.fromkeys(teacher_ids)):
                    DutyRosterTeacher.objects.create(
                        school=school, roster=roster, teacher_id=teacher_id, order=order)
                for order, member_id in enumerate(dict.fromkeys(member_ids)):
                    DutyRosterPrefect.objects.create(
                        school=school, roster=roster, member_id=member_id, order=order)
            log_activity(
                request, 'Updated duty roster' if pk else 'Created duty roster',
                f'Duty roster {roster.date_label}: {len(teacher_ids)} teacher(s), {len(member_ids)} prefect(s).',
                category='UPDATE' if pk else 'CREATE')
            messages.success(request, f'Duty roster for {roster.date_label} saved.')
            return redirect('portal:duty_roster')

    selected_teachers = set()
    selected_members = set()
    if request.method == 'POST':
        selected_teachers = {int(v) for v in request.POST.getlist('teacher_ids') if str(v).isdigit()}
        selected_members = {int(v) for v in request.POST.getlist('member_ids') if str(v).isdigit()}
    elif roster:
        selected_teachers = set(roster.teacher_assignments.values_list('teacher_id', flat=True))
        selected_members = set(roster.prefect_assignments.values_list('member_id', flat=True))
    initial_start = roster.week_start if roster else _next_monday()
    initial_end = roster.week_end if roster else initial_start + timedelta(days=6)
    return render(request, 'portal/duty_roster/form.html', {
        'roster': roster,
        'teachers': teachers,
        'members': members,
        'selected_teachers': selected_teachers,
        'selected_members': selected_members,
        'initial_start': initial_start,
        'initial_end': initial_end,
        'notes_value': request.POST.get('notes', '') if request.method == 'POST' else (roster.notes if roster else ''),
        'new_prefect_admission': request.POST.get('new_prefect_admission', '') if request.method == 'POST' else '',
        'new_prefect_position': request.POST.get('new_prefect_position', '') if request.method == 'POST' else '',
        'active': 'duty_roster',
    })


@login_required
@require_POST
def roster_delete(request, pk):
    denied = _admin_or_redirect(request)
    if denied:
        return denied
    roster = get_object_or_404(DutyRosterWeek, pk=pk, school=request.user.school)
    label = roster.date_label
    roster.delete()
    log_activity(request, 'Deleted duty roster', f'Duty roster {label} deleted.', category='DELETE')
    messages.success(request, f'Duty roster for {label} deleted.')
    return redirect('portal:duty_roster')


@login_required
def roster_pdf(request):
    denied = _staff_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    rosters, filters = _filtered_rosters(school, request.GET)
    if not (request.GET.get('to') or '').strip():
        today = timezone.localdate()
        current_week_end = today + timedelta(days=6 - today.weekday())
        rosters = rosters.filter(week_start__lte=current_week_end)
    rosters = _assign_week_numbers(
        school, list(rosters.order_by('week_start', 'id')[:120]))
    headers = ['Week', 'Week from', 'Week to', 'Notes']
    if filters['view'] in ('all', 'teachers'):
        headers.append('Teachers on duty')
    if filters['view'] in ('all', 'prefects'):
        headers.append('Prefects on duty')

    rows = []
    for roster in rosters:
        teachers = '<br/>'.join(
            escape(_teacher_name(a.teacher)) for a in roster.teacher_assignments.all()) or '—'
        prefects = '<br/>'.join(
            escape(_prefect_label(a.member)) for a in roster.prefect_assignments.all()) or '—'
        row = [
            f'Week {roster.week_number}' if roster.week_number else '—',
            escape(roster.week_start.strftime('%d %b %Y')),
            escape(roster.week_end.strftime('%d %b %Y')),
            escape(roster.notes or '—'),
        ]
        if filters['view'] in ('all', 'teachers'):
            row.append(teachers)
        if filters['view'] in ('all', 'prefects'):
            row.append(prefects)
        rows.append(row)
    if not rows:
        empty = ['—', '—', '—', '—']
        if filters['view'] in ('all', 'teachers'):
            empty.append('No matching duty roster rows')
        if filters['view'] in ('all', 'prefects'):
            empty.append('No matching duty roster rows')
        rows = [empty]
    title = {
        'all': 'WEEKLY DUTY ROSTER',
        'teachers': 'TEACHERS DUTY ROSTER',
        'prefects': 'PREFECTS DUTY ROSTER',
    }[filters['view']]
    log_activity(
        request, 'Downloaded duty roster PDF',
        f'{title}; rows={len(rows)}; filter={filters["view"]}')
    return _branded_duty_pdf(
        request, title, headers, rows,
        f'Duty_Roster_{school.code}_{timezone.localdate():%Y%m%d}.pdf',
        col_widths=[18 * 2.834645669, 27 * 2.834645669, 27 * 2.834645669, 35 * 2.834645669]
        + [None] * (len(headers) - 4))


@login_required
def council_list(request):
    denied = _staff_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    members = (StudentCouncilMember.objects.filter(school=school)
               .select_related('student__grade', 'student__stream')
               .order_by('position', 'student__first_name', 'student__last_name'))
    q = (request.GET.get('q') or '').strip()
    status = (request.GET.get('status') or 'active').strip().lower()
    if status == 'active':
        members = members.filter(is_active=True)
    elif status == 'inactive':
        members = members.filter(is_active=False)
    else:
        status = 'all'
    if q:
        members = members.filter(
            Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_number__icontains=q) | Q(position__icontains=q))
    positions = (StudentCouncilMember.objects.filter(school=school)
                 .values_list('position', flat=True).distinct().order_by('position'))

    elections = []
    if request.user.role == User.Role.ADMIN:
        from elections.models import Election
        elections = Election.objects.filter(
            school=school, status=Election.Status.DECLARED).order_by('-created_at')[:20]

    return render(request, 'portal/duty_roster/council.html', {
        'members': members[:400],
        'positions': positions,
        'elections': elections,
        'q': q,
        'status': status,
        'active': 'duty_roster',
        'can_manage': request.user.role == User.Role.ADMIN,
    })


@login_required
@require_POST
def council_add(request):
    denied = _admin_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    admission = request.POST.get('admission_number', '').strip()
    position = request.POST.get('position', '').strip()
    student = Student.objects.filter(
        school=school, admission_number__iexact=admission,
        is_alumni=False, is_removed=False).first()
    if not position:
        messages.error(request, 'Enter the leadership position.')
    elif not student:
        messages.error(request, f'No active student found with admission number {admission or "—"}.')
    else:
        member = StudentCouncilMember.objects.filter(
            school=school, student=student, position__iexact=position).first()
        if member:
            member.position = position
            member.is_active = True
            member.source = StudentCouncilMember.Source.MANUAL
            member.save(update_fields=['position', 'is_active', 'source', 'updated_at'])
            messages.success(request, f'{student.first_name} {student.last_name} reactivated as {position}.')
        else:
            member = StudentCouncilMember(
                school=school, student=student, position=position,
                source=StudentCouncilMember.Source.MANUAL)
            try:
                member.full_clean()
                member.save()
            except ValidationError as exc:
                detail = '; '.join(exc.messages)
                messages.error(request, f'Could not add council member: {detail}')
                return redirect('portal:duty_council')
            messages.success(request, f'{student.first_name} {student.last_name} added as {position}.')
        log_activity(
            request, 'Added student council member',
            f'{student.admission_number} — {position}', category='CREATE')
    return redirect('portal:duty_council')


@login_required
@require_POST
def council_toggle(request, pk):
    denied = _admin_or_redirect(request)
    if denied:
        return denied
    member = get_object_or_404(StudentCouncilMember, pk=pk, school=request.user.school)
    member.is_active = not member.is_active
    member.save(update_fields=['is_active', 'updated_at'])
    state = 'activated' if member.is_active else 'deactivated'
    log_activity(
        request, 'Updated student council member',
        f'{member.student.admission_number} — {member.position} {state}.', category='UPDATE')
    messages.success(request, f'{member.student.first_name} {member.student.last_name} {state}.')
    return redirect('portal:duty_council')


def _election_winners(election):
    """Yield (position_name, student) winners, expanding per-station posts."""
    from elections.models import ElectionPosition
    from elections.views import _results_data, _school_stations

    whole = _results_data(election)
    for block in whole['positions']:
        position = block['position']
        if position.scope == ElectionPosition.Scope.SCHOOL and block['winner']:
            yield position.name, block['winner'].student

    station_keys = [s['key'] for s in _school_stations(election.school)]
    for key in station_keys:
        data = _results_data(election, station_key=key)
        for block in data['positions']:
            position = block['position']
            if position.scope == ElectionPosition.Scope.STATION and block['winner']:
                yield position.name, block['winner'].student


@login_required
@require_POST
def council_import(request):
    denied = _admin_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    from elections.models import Election
    election = Election.objects.filter(
        pk=request.POST.get('election_id'), school=school,
        status=Election.Status.DECLARED).first()
    if election is None:
        messages.error(request, 'Choose a declared election from this school.')
        return redirect('portal:duty_council')

    created = reactivated = existing = 0
    seen = set()
    with transaction.atomic():
        for position, student in _election_winners(election):
            if student.is_alumni or student.is_removed:
                continue
            key = (student.pk, position.lower())
            if key in seen:
                continue
            seen.add(key)
            member = StudentCouncilMember.objects.filter(
                school=school, student=student, position__iexact=position).first()
            if member:
                if member.is_active:
                    existing += 1
                else:
                    member.is_active = True
                    member.source = StudentCouncilMember.Source.ELECTION
                    member.save(update_fields=['is_active', 'source', 'updated_at'])
                    reactivated += 1
            else:
                StudentCouncilMember.objects.create(
                    school=school, student=student, position=position,
                    source=StudentCouncilMember.Source.ELECTION)
                created += 1
    log_activity(
        request, 'Imported student council from election',
        f'{election.title}: {created} new, {reactivated} reactivated, {existing} already present.',
        category='UPDATE')
    messages.success(
        request,
        f'Imported council from {election.title}: {created} added, '
        f'{reactivated} reactivated, {existing} already present.')
    return redirect('portal:duty_council')


@login_required
def council_pdf(request):
    denied = _staff_or_redirect(request)
    if denied:
        return denied
    school = request.user.school
    members = (StudentCouncilMember.objects.filter(school=school, is_active=True)
               .select_related('student__grade', 'student__stream')
               .order_by('position', 'student__first_name', 'student__last_name'))
    q = (request.GET.get('q') or '').strip()
    if q:
        members = members.filter(
            Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_number__icontains=q) | Q(position__icontains=q))
    rows = []
    for index, member in enumerate(members[:500], 1):
        student = member.student
        rows.append([
            escape(str(index)),
            escape(member.position),
            escape(f'{student.first_name} {student.last_name}'),
            escape(student.admission_number),
            escape(student.grade.name if student.grade else '—'),
            escape(student.stream.name if student.stream else '—'),
        ])
    if not rows:
        rows = [['—', '—', 'No active council members', '—', '—', '—']]
    log_activity(
        request, 'Downloaded student council PDF',
        f'rows={len(rows)}')
    return _branded_duty_pdf(
        request, 'STUDENT COUNCIL / PREFECTS REGISTER',
        ['#', 'Position', 'Student', 'Admission No.', 'Grade', 'Stream'], rows,
        f'Student_Council_{school.code}_{timezone.localdate():%Y%m%d}.pdf',
        col_widths=[10 * 2.834645669, 48 * 2.834645669, None, 35 * 2.834645669, 30 * 2.834645669, 25 * 2.834645669])
