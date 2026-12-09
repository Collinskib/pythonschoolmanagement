"""Blueprint v1.0 portals — Assessment Schedule, Admission, Final Assessment Analysis."""
import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum, Avg, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .payments import pdf_gate_school, pdf_gate_students
from .pdf_brand import logo_watermark_page_fn, pdf_page_fn
from .models import (
    GradeDefinition, StreamDefinition, Subject, TeacherProfile, AcademicTerm,
    Student, SchoolBranding, SubjectAssignment, ElectiveGroupSubject,
    ExamSchedule, ExamDay, ExamSession, ExamPaper, ExamPaperTeacher,
    AdmissionEnquiry, AdmissionApplication, ApplicantDocument, AdmissionDecision,
    AdmissionLetter, GradeCapacity, AdmissionTransfer,
    FinalExamSetup, ResultBatch, LearnerFinalResult, FINAL_LEVELS, LEVEL_POINTS,
    FeeStructure,
    level_from_score,
)


def _school(request):
    return request.user.school


def _admin_only(request):
    if request.user.role not in ('ADMIN',):
        messages.error(request, "Admin access required.")
        return False
    return True


# ===========================================================================
# ASSESSMENT SCHEDULE
# ===========================================================================
DEFAULT_SESSIONS = [("8.00", "08:00", "10:00"), ("11.00", "11:00", "13:00"), ("2.00", "14:00", "15:30")]


@login_required
def schedule_list(request):
    school = _school(request)
    if request.method == 'POST':
        if not _admin_only(request):
            return redirect('portal:schedule_list')
        name = request.POST.get('name', '').strip()
        grade_ids = request.POST.getlist('grades')
        start = request.POST.get('start_date')
        end = request.POST.get('end_date')
        weekdays = set(int(d) for d in request.POST.getlist('weekdays'))
        sessions_raw = request.POST.get('sessions', '8.00,11.00,2.00')
        if name and grade_ids and start and end and weekdays:
            sched = ExamSchedule.objects.create(
                school=school, name=name,
                academic_term_id=request.POST.get('term') or None,
                week_label=request.POST.get('week_label', ''),
                teachers_per_paper=int(request.POST.get('teachers_per_paper') or 2),
                max_papers_per_day=int(request.POST.get('max_papers_per_day') or 3),
                created_by=request.user,
            )
            sched.grades.set(GradeDefinition.objects.filter(school=school, id__in=grade_ids))
            d0, d1 = datetime.strptime(start, '%Y-%m-%d').date(), datetime.strptime(end, '%Y-%m-%d').date()
            d = d0
            while d <= d1:
                if d.weekday() in weekdays:
                    ExamDay.objects.create(school=school, schedule=sched, date=d, week_label=sched.week_label)
                d += timedelta(days=1)
            for i, lbl in enumerate(s for s in sessions_raw.split(',') if s.strip()):
                times = dict((s[0], s[1:]) for s in DEFAULT_SESSIONS).get(lbl.strip(), (None, None))
                ExamSession.objects.create(school=school, schedule=sched, label=lbl.strip(),
                                           start_time=times[0], end_time=times[1], order=i)
            messages.success(request, f"Schedule “{name}” created — now generate or place papers.")
            return redirect('portal:schedule_detail', pk=sched.pk)
        messages.error(request, "Name, grades, dates and weekdays are required.")

    schedules = ExamSchedule.objects.filter(school=school).annotate(n_papers=Count('papers'))
    return render(request, 'portal/schedule/list.html', {
        'schedules': schedules,
        'n_draft': sum(1 for s in schedules if s.status == 'DRAFT'),
        'n_published': sum(1 for s in schedules if s.status == 'PUBLISHED'),
        'grades': GradeDefinition.objects.filter(school=school).order_by('id'),
        'terms': AcademicTerm.objects.filter(school=school).order_by('-year'),
    })


def _serious_delete_confirmed(request):
    """Server-side backstop for the serious delete prompt: the teacher must
    type DELETE, so a stray click or scriptless form post can never remove data."""
    return request.POST.get('confirm_text', '') == 'DELETE'


@login_required
@require_POST
def schedule_delete(request, pk):
    """Permanently delete an exam schedule and its generated days, sessions,
    papers and invigilation assignments. Admin-only and explicitly confirmed."""
    school = _school(request)
    if not _admin_only(request):
        return redirect('portal:schedule_list')
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    if not _serious_delete_confirmed(request):
        messages.error(request, "Deletion cancelled — type DELETE in capital letters to confirm.")
        return redirect('portal:schedule_list')
    name = sched.name
    n_papers = sched.papers.count()
    sched.delete()
    messages.warning(request, f"Schedule “{name}” and {n_papers} paper(s) were permanently deleted.")
    return redirect('portal:schedule_list')


def _grade_subjects(school, grade):
    """Subjects applicable to a grade — via grade_categories, else all school subjects."""
    cat = getattr(grade, 'category', None)
    if cat:
        qs = Subject.objects.filter(school=school, grade_categories=cat).order_by('name')
        if qs.exists():
            return list(qs)
    return list(Subject.objects.filter(school=school).order_by('name'))


@login_required
def schedule_detail(request, pk):
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    days = list(sched.days.all())
    sessions = list(sched.sessions.all())
    grades = list(sched.grades.all().order_by('id'))
    papers = {}
    for p in sched.papers.select_related('subject', 'grade').prefetch_related('paper_teachers__teacher__user'):
        papers.setdefault(p.day_id, {}).setdefault(p.session_id, {})[p.grade_id] = p

    # clash check: same teacher twice in one session
    teacher_slots = defaultdict(set)
    flat_papers = [p for d in papers.values() for s in d.values() for p in s.values()]
    for p in flat_papers:
        for pt in p.paper_teachers.all():
            teacher_slots[(p.day_id, p.session_id, pt.teacher_id)].add(p.id)
    clashes = {k: v for k, v in teacher_slots.items() if len(v) > 1}
    clash_paper_ids = set().union(*clashes.values()) if clashes else set()
    branding = SchoolBranding.objects.filter(school=school).first()

    subj_teacher_map = defaultdict(set)   # subject_id -> {teacher_id} for "teaches this" flags
    for a in SubjectAssignment.objects.filter(school=school):
        subj_teacher_map[a.subject_id].add(a.teacher_id)

    return render(request, 'portal/schedule/detail.html', {
        'sched': sched, 'days': days, 'sessions': sessions, 'grades': grades,
        'papers': papers, 'clash_paper_ids': clash_paper_ids, 'n_clashes': len(clashes),
        'branding': branding,
        'teachers': TeacherProfile.objects.filter(school=school).select_related('user').order_by('first_name'),
        'subjects': Subject.objects.filter(school=school).order_by('name'),
        'subj_teacher_map': dict(subj_teacher_map),
    })


@login_required
@require_POST
def schedule_generate(request, pk):
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    days = [d for d in sched.days.all() if not d.blocked]
    sessions = list(sched.sessions.all())
    grades = list(sched.grades.all())
    if not (days and sessions and grades):
        messages.error(request, "Need days, sessions and grades before generating.")
        return redirect('portal:schedule_detail', pk=pk)

    # Keep manually-added custom papers; regenerate only the subject papers.
    sched.papers.filter(custom_name='').delete()
    occupied = {(p.day_id, p.session_id, p.grade_id)
                for p in sched.papers.all()}
    queues = {}
    for idx, g in enumerate(grades):
        q = _grade_subjects(school, g)
        if q:  # rotate each grade's subject order so the same subject isn't
            off = idx % len(q)  # clustered in one session across all grades —
            q = q[off:] + q[:off]  # that would split a small teacher pool thin
        queues[g.id] = q
    day_count = defaultdict(int)          # (grade_id, day_id) -> n papers
    teacher_busy = defaultdict(set)       # (day_id, session_id) -> set(teacher_id)
    load = defaultdict(int)               # teacher_id -> n duties

    grade_subj_teachers = defaultdict(list)   # (grade_id, subject_id) -> [teacher_id]
    subj_teachers = defaultdict(list)         # subject_id -> [teacher_id]
    for a in SubjectAssignment.objects.filter(school=school):
        subj_teachers[a.subject_id].append(a.teacher_id)
        if a.grade_id:
            grade_subj_teachers[(a.grade_id, a.subject_id)].append(a.teacher_id)
    for egs in (ElectiveGroupSubject.objects.filter(school=school)
                .prefetch_related('group__streams')):
        subj_teachers[egs.subject_id].append(egs.teacher_id)
        for st in egs.group.streams.all():
            grade_subj_teachers[(st.grade_id, egs.subject_id)].append(egs.teacher_id)

    def pick_teachers(gid, sid, busy, needed):
        """Only teachers assigned to the subject — this grade first, then
        other grades — least-loaded first. Papers may be left short-staffed
        rather than staffed by teachers of other subjects."""
        tiers = (
            grade_subj_teachers.get((gid, sid), ()),
            subj_teachers.get(sid, ()),
        )
        picks, seen = [], set()
        for pool in tiers:
            for tid in sorted(dict.fromkeys(pool), key=lambda t: (load[t], t)):
                if len(picks) >= needed:
                    return picks
                if tid in busy or tid in seen:
                    continue
                seen.add(tid)
                picks.append(tid)
        return picks

    shortstaffed = 0
    slots = [(d, s) for d in days for s in sessions]
    pending = {gid: len(q) for gid, q in queues.items()}
    while any(pending.values()):
        placed_any = False
        for day, sess in slots:
            for g in grades:
                if not queues[g.id]:
                    continue
                if day_count[(g.id, day.id)] >= sched.max_papers_per_day:
                    continue
                if (day.id, sess.id, g.id) in occupied:
                    continue  # a custom paper already holds this slot
                subj = queues[g.id].pop(0)
                paper = ExamPaper.objects.create(school=school, schedule=sched, day=day,
                                                 session=sess, grade=g, subject=subj)
                busy = teacher_busy[(day.id, sess.id)]
                picks = pick_teachers(g.id, subj.id, busy, sched.teachers_per_paper)
                if len(picks) < sched.teachers_per_paper:
                    shortstaffed += 1
                for i, tid in enumerate(picks):
                    ExamPaperTeacher.objects.create(
                        school=school, paper=paper, teacher_id=tid,
                        role='SUPERVISOR' if i == 0 else 'INVIGILATOR')
                    busy.add(tid)
                    load[tid] += 1
                day_count[(g.id, day.id)] += 1
                pending[g.id] -= 1
                placed_any = True
        if not placed_any:
            leftover = sum(pending.values())
            messages.warning(request, f"Generated with {leftover} paper(s) unplaced — add more days or raise max papers/day.")
            return redirect('portal:schedule_detail', pk=pk)
    if shortstaffed:
        messages.warning(request, f"{shortstaffed} paper(s) are short-staffed — assign more subject teachers or set teachers manually.")
    messages.success(request, "Schedule generated — review clashes and adjust as needed.")
    return redirect('portal:schedule_detail', pk=pk)


@login_required
@require_POST
def schedule_move(request, pk):
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    paper = get_object_or_404(ExamPaper, pk=request.POST.get('paper_id'), schedule=sched)
    day = get_object_or_404(ExamDay, pk=request.POST.get('day_id'), schedule=sched)
    sess = get_object_or_404(ExamSession, pk=request.POST.get('session_id'), schedule=sched)
    other = ExamPaper.objects.filter(schedule=sched, day=day, session=sess,
                                     grade=paper.grade).exclude(pk=paper.pk).first()
    if other:
        # Occupied slot -> swap contents (subject + teachers) so the unique
        # (schedule, day, session, grade) constraint is never violated mid-move.
        with transaction.atomic():
            a_teachers = [(pt.teacher_id, pt.role) for pt in paper.paper_teachers.all()]
            b_teachers = [(pt.teacher_id, pt.role) for pt in other.paper_teachers.all()]
            paper.subject, other.subject = other.subject, paper.subject
            paper.custom_name, other.custom_name = other.custom_name, paper.custom_name
            other.save(update_fields=['subject', 'custom_name'])
            paper.save(update_fields=['subject', 'custom_name'])
            paper.paper_teachers.all().delete()
            other.paper_teachers.all().delete()
            for tid, role in b_teachers:
                ExamPaperTeacher.objects.create(school=school, paper=paper, teacher_id=tid, role=role)
            for tid, role in a_teachers:
                ExamPaperTeacher.objects.create(school=school, paper=other, teacher_id=tid, role=role)
        return JsonResponse({'ok': True, 'swapped': True})
    paper.day, paper.session = day, sess
    paper.save(update_fields=['day', 'session'])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def schedule_add_paper(request, pk):
    """Place a custom-named paper (e.g. 'English Paper 1') into an empty
    slot — for papers that don't map to a Subject in setup. Pass paper_id
    to rename an existing slot's paper to a custom name; clearing the name
    restores the subject label."""
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    paper_id = request.POST.get('paper_id')
    name = request.POST.get('custom_name', '').strip()[:120]
    if paper_id:
        paper = get_object_or_404(ExamPaper, pk=paper_id, schedule=sched)
        paper.custom_name = name
        paper.save(update_fields=['custom_name'])
        return JsonResponse({'ok': True, 'paper_id': paper.pk, 'name': paper.display_name})
    if not name:
        return JsonResponse({'ok': False, 'error': 'Paper name is required.'}, status=400)
    day = get_object_or_404(ExamDay, pk=request.POST.get('day_id'), schedule=sched)
    sess = get_object_or_404(ExamSession, pk=request.POST.get('session_id'), schedule=sched)
    grade = get_object_or_404(GradeDefinition, pk=request.POST.get('grade_id'),
                              school=school, exam_schedules=sched)
    if sched.papers.filter(day=day, session=sess, grade=grade).exists():
        return JsonResponse({'ok': False, 'error': 'That slot already has a paper.'}, status=400)
    paper = ExamPaper.objects.create(
        school=school, schedule=sched, day=day, session=sess,
        grade=grade, subject=None, custom_name=name)
    return JsonResponse({'ok': True, 'paper_id': paper.pk, 'name': name})


@login_required
@require_POST
def schedule_delete_paper(request, pk):
    """Remove a paper from its slot (custom or generated)."""
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    paper = get_object_or_404(ExamPaper, pk=request.POST.get('paper_id'), schedule=sched)
    paper.delete()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def schedule_assign_teachers(request, pk):
    school = _school(request)
    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    paper = get_object_or_404(ExamPaper, pk=request.POST.get('paper_id'), schedule=sched)
    ids = [i for i in request.POST.getlist('teacher_ids') if i]
    paper.paper_teachers.all().delete()
    for i, tid in enumerate(ids):
        ExamPaperTeacher.objects.create(school=school, paper=paper, teacher_id=tid,
                                        role='SUPERVISOR' if i == 0 else 'INVIGILATOR')
    return JsonResponse({'ok': True})


@login_required
@require_POST
def schedule_publish(request, pk):
    sched = get_object_or_404(ExamSchedule, pk=pk, school=_school(request))
    sched.status = 'PUBLISHED' if sched.status == 'DRAFT' else 'DRAFT'
    sched.save(update_fields=['status'])
    messages.success(request, f"Schedule is now {sched.get_status_display().lower()}.")
    if sched.status == 'PUBLISHED':
        _notify_schedule_duties(request, sched)
    return redirect('portal:schedule_detail', pk=pk)


def _notify_schedule_duties(request, sched):
    """Notify each teacher of their invigilation duties when a schedule publishes."""
    from .notifications import notify
    from .models import Notification

    duties = {}
    papers = (sched.papers
              .select_related('subject', 'grade', 'day', 'session')
              .prefetch_related('paper_teachers__teacher'))
    for p in papers:
        for pt in p.paper_teachers.all():
            entry = duties.setdefault(pt.teacher_id, {'teacher': pt.teacher, 'items': []})
            entry['items'].append(
                f"{p.day.date:%a %d/%m} · {p.session.label} · {p.display_name} "
                f"({p.grade.name}) — {pt.get_role_display()}"
            )

    link = reverse('portal:schedule_detail', args=[sched.pk])
    for tid, info in duties.items():
        count = len(info['items'])
        notify(
            sched.school, [info['teacher']],
            title=f"Invigilation duties — {sched.name}",
            body=f"You have been assigned {count} dut{'y' if count == 1 else 'ies'}:\n" + "\n".join(info['items']),
            kind=Notification.Kind.ASSESSMENT,
            link=link,
            actor=request.user,
            dedupe_key=f"sched_{sched.pk}_duty_{tid}_{count}",
        )


def _pdf_header(elements, school, branding, title, styles):
    from reportlab.platypus import Paragraph, Spacer, Image
    from reportlab.lib.units import mm
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle

    name_style = ParagraphStyle('HeaderName', parent=styles['Title'], alignment=TA_CENTER, spaceBefore=2)
    contact_style = ParagraphStyle('HeaderContact', parent=styles['Small'], alignment=TA_CENTER)
    title_style = ParagraphStyle('HeaderTitle', parent=styles['Heading2'], alignment=TA_CENTER, spaceBefore=6)

    if branding and branding.logo:
        try:
            img = Image(branding.logo.path, width=16*mm, height=16*mm)
            img.hAlign = 'CENTER'
            elements.append(img)
            elements.append(Spacer(1, 4))
        except Exception:
            pass
    elements.append(Paragraph(f"<b>{school.name}</b>", name_style))
    elements.append(Paragraph(f"{school.address or ''} &nbsp;|&nbsp; {school.contact_email or ''} &nbsp;|&nbsp; {school.phone or ''}", contact_style))
    elements.append(Paragraph(f"<b>{title}</b>", title_style))
    elements.append(Spacer(1, 6))


@login_required
def schedule_pdf(request, pk):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Table, TableStyle, Paragraph
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = _school(request)
    denied = pdf_gate_school(request)
    if denied:
        return denied

    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    branding = SchoolBranding.objects.filter(school=school).first()
    days = list(sched.days.all()); sessions = list(sched.sessions.all()); grades = list(sched.grades.all().order_by('id'))
    papers = {}
    for p in sched.papers.select_related('subject').prefetch_related('paper_teachers__teacher__user'):
        papers.setdefault(p.day_id, {}).setdefault(p.session_id, {})[p.grade_id] = p

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))
    styles.add(ParagraphStyle(name='Cell', fontSize=7.5, leading=9.5, alignment=1))
    styles.add(ParagraphStyle(name='DayCell', fontSize=9, leading=11, alignment=1, fontName='Helvetica-Bold'))

    resp = HttpResponse(content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{sched.name.replace(" ", "_")}_timetable.pdf"'
    # Timetable contents change as papers are added/moved — never let the
    # browser serve a stale cached copy.
    resp['Cache-Control'] = 'no-store'

    def _footer(c, d):
        from .views import _draw_pdf_signature_footer
        _draw_pdf_signature_footer(c, d, branding=branding, user=request.user, officer_role='Timetabler')

    doc = BaseDocTemplate(resp, pagesize=landscape(A4), topMargin=12*mm, bottomMargin=30*mm, leftMargin=12*mm, rightMargin=12*mm)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id='normal')
    doc.addPageTemplates([PageTemplate(id='page', frames=[frame], onPage=logo_watermark_page_fn(school), onPageEnd=_footer)])
    els = []
    _pdf_header(els, school, branding, f"{sched.name.upper()} TIMETABLE", styles)

    def _build_table(scale):
        """One table build at a given scale — thin day separators, scaled
        fonts/padding — so the grid can squeeze onto a single page."""
        cell = ParagraphStyle('CellS', parent=styles['Cell'],
                              fontSize=7.5 * scale, leading=9.5 * scale)
        day_cell = ParagraphStyle('DayCellS', parent=styles['DayCell'],
                                  fontSize=9 * scale, leading=11 * scale)
        data = [['Day / date', 'Time'] + [g.name for g in grades]]
        span_cmds = []
        sep_rows = set()
        r = 1
        for d in days:
            data.append([''] * (2 + len(grades)))
            sep_rows.add(r)
            r += 1
            start = r
            for i, s in enumerate(sessions):
                row = [Paragraph(f"<b>{d.date.strftime('%a %d/%m/%Y')}</b>", day_cell) if i == 0 else '', s.label]
                for g in grades:
                    p = papers.get(d.id, {}).get(s.id, {}).get(g.id)
                    if p:
                        names = ', '.join((f'{pt.teacher.first_name} {pt.teacher.last_name}'.strip() or pt.teacher.user.username)
                                          for pt in p.paper_teachers.all())
                        label = p.display_name
                        row.append(Paragraph(f"<b>{label}</b><br/><font size={6.5 * scale:.1f}>{names}</font>", cell))
                    else:
                        row.append('')
                data.append(row)
                r += 1
            if len(sessions) > 1:
                span_cmds.append(('SPAN', (0, start), (0, r - 1)))
        style_cmds = [
            ('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#cdced1')),
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#f0f1f2')),
            ('FONT', (0,0), (-1,0), 'Helvetica-Bold', 8 * scale),
            ('FONT', (0,1), (1,-1), 'Helvetica-Bold', 7.5 * scale),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('TOPPADDING', (0,0), (-1,-1), 4 * scale), ('BOTTOMPADDING', (0,0), (-1,-1), 4 * scale),
        ] + span_cmds
        for sr in sep_rows:
            style_cmds += [
                ('BACKGROUND', (0,sr), (-1,sr), colors.HexColor('#f4f5f7')),
                ('TOPPADDING', (0,sr), (-1,sr), 0),
                ('BOTTOMPADDING', (0,sr), (-1,sr), 0),
            ]
        row_heights = [None] + [1.6 * mm if i in sep_rows else None
                                for i in range(1, len(data))]
        w = doc.width
        t = Table(data, colWidths=[28*mm, 16*mm] + [(w - 44*mm) / max(len(grades), 1)] * len(grades),
                  rowHeights=row_heights, repeatRows=1)
        t.setStyle(TableStyle(style_cmds))
        return t

    # Shrink stepwise until the grid fits the space left after the
    # letterhead and motto — the table must squeeze onto one page.
    header_h = sum(f.wrap(doc.width, doc.height)[1] + f.getSpaceBefore() + f.getSpaceAfter()
                   for f in els)
    avail = doc.height - header_h - (10 * mm if school.motto else 2 * mm) - 5 * mm
    scale = 1.0
    table = _build_table(scale)
    _, th = table.wrap(doc.width, doc.height)
    while th > avail and scale > 0.35:
        scale = round(scale - 0.05, 2)
        table = _build_table(scale)
        _, th = table.wrap(doc.width, doc.height)
    els.append(table)
    if school.motto:
        from reportlab.platypus import Spacer
        els.append(Spacer(1, 8*mm))
        els.append(Paragraph(f"<para alignment='center'><font size=8 color='#5d5f60'><b><i>{school.motto}</i></b></font></para>", styles['Small']))

    doc.build(els)
    return resp


@login_required
def schedule_duty_pdf(request, pk):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = _school(request)
    denied = pdf_gate_school(request)
    if denied:
        return denied

    sched = get_object_or_404(ExamSchedule, pk=pk, school=school)
    branding = SchoolBranding.objects.filter(school=school).first()
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))

    duties = defaultdict(list)
    for p in sched.papers.select_related('subject', 'grade', 'day', 'session').prefetch_related('paper_teachers__teacher__user'):
        for pt in p.paper_teachers.all():
            duties[(f'{pt.teacher.first_name} {pt.teacher.last_name}'.strip() or pt.teacher.user.username)].append(
                (p.day.date, p.session.label, p.display_name, p.grade.name, pt.get_role_display()))

    resp = HttpResponse(content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{sched.name.replace(" ", "_")}_duties.pdf"'
    resp['Cache-Control'] = 'no-store'
    doc = SimpleDocTemplate(resp, pagesize=A4, topMargin=12*mm)
    els = []
    _pdf_header(els, school, branding, f"{sched.name} — INVIGILATION DUTIES", styles)
    for name in sorted(duties):
        els.append(Paragraph(f"<b>{name}</b>", styles['Heading3']))
        rows = [['Date', 'Session', 'Paper', 'Grade', 'Role']] + [
            [d.strftime('%a %d/%m'), s, subj, gr, role] for d, s, subj, gr, role in sorted(duties[name])]
        t = Table(rows, colWidths=[24*mm, 20*mm, None, 24*mm, 26*mm])
        t.setStyle(TableStyle([('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#e8eaec')),
                               ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#f0f1f2')),
                               ('FONT', (0,0), (-1,-1), 'Helvetica', 8),
                               ('FONT', (0,0), (-1,0), 'Helvetica-Bold', 8)]))
        els.append(t)
    if school.motto:
        els.append(Paragraph(f"<para alignment='center'><font size=8 color='#5d5f60'><i>{school.motto}</i></font></para>", styles['Small']))
    doc.build(els, onFirstPage=pdf_page_fn(school), onLaterPages=pdf_page_fn(school))
    return resp


# ===========================================================================
# ADMISSION PORTAL
# ===========================================================================
@login_required
def admissions_dashboard(request):
    school = _school(request)
    if request.method == 'POST':
        kind = request.POST.get('kind')
        if kind == 'enquiry':
            AdmissionEnquiry.objects.create(
                school=school,
                learner_name=request.POST.get('learner_name', '').strip(),
                guardian_name=request.POST.get('guardian_name', '').strip(),
                guardian_phone=request.POST.get('guardian_phone', '').strip(),
                grade_sought_id=request.POST.get('grade_sought') or None,
                form_fee=request.POST.get('form_fee') or 0,
                notes=request.POST.get('notes', ''))
            messages.success(request, "Enquiry recorded.")
        elif kind == 'capacity':
            for cap in GradeCapacity.objects.filter(school=school):
                v = request.POST.get(f'cap_{cap.id}')
                if v is not None:
                    cap.seats = int(v or 0); cap.save(update_fields=['seats'])
            messages.success(request, "Capacities saved.")
        return redirect('portal:admissions_dashboard')

    enquiries = AdmissionEnquiry.objects.filter(school=school).select_related('grade_sought')
    applications = AdmissionApplication.objects.filter(school=school).select_related('grade_sought', 'stream_sought')
    # duplicate warning flags
    seen = {}
    dupes = set()
    for a in applications:
        key = (a.first_name.lower(), a.last_name.lower(), str(a.date_of_birth), a.guardian_phone)
        if key in seen:
            dupes.add(a.id); dupes.add(seen[key])
        else:
            seen[key] = a.id

    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    capacities = {c.stream_id or c.grade_id: c for c in GradeCapacity.objects.filter(school=school)}
    capacity_rows = []
    for g in grades:
        streams = list(g.streams.all()) or [None]
        for s in streams:
            cap = capacities.get(s.id if s else g.id)
            taken = Student.objects.filter(school=school, grade=g, stream=s, is_alumni=False, is_removed=False).count() if s \
                else Student.objects.filter(school=school, grade=g, is_alumni=False, is_removed=False).count()
            capacity_rows.append({'grade': g, 'stream': s, 'cap': cap, 'taken': taken,
                                  'left': (cap.seats - taken) if cap else None})

    stats = {
        'enquiries': enquiries.count(),
        'applications': applications.exclude(status='NEW').count(),
        'offered': applications.filter(status='OFFERED').count(),
        'admitted': applications.filter(status='ADMITTED').count(),
        'form_fees': enquiries.aggregate(t=Sum('form_fee'))['t'] or 0,
    }
    return render(request, 'portal/admissions/dashboard.html', {
        'enquiries': enquiries[:50], 'applications': applications[:80], 'stats': stats,
        'grades': grades, 'capacity_rows': capacity_rows, 'dupes': dupes,
    })


@login_required
def application_detail(request, pk):
    school = _school(request)
    app = get_object_or_404(AdmissionApplication.objects.select_related('grade_sought', 'stream_sought', 'transfer'),
                            pk=pk, school=school)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'document':
            f = request.FILES.get('file')
            if f:
                ApplicantDocument.objects.create(school=school, application=app,
                                                 doc_type=request.POST.get('doc_type', 'Document'), file=f)
        elif action == 'verify_doc':
            doc = get_object_or_404(ApplicantDocument, pk=request.POST.get('doc_id'), application=app)
            doc.verified = not doc.verified; doc.save(update_fields=['verified'])
        elif action in ('apply', 'approve', 'offer', 'accept', 'decline', 'waitlist', 'withdraw'):
            new = {'apply': 'APPLIED', 'approve': 'APPROVED', 'offer': 'OFFERED', 'accept': 'ACCEPTED',
                   'decline': 'DECLINED', 'waitlist': 'WAITING', 'withdraw': 'WITHDRAWN'}[action]
            app.status = new
            app.save(update_fields=['status', 'updated_at'])
            AdmissionDecision.objects.create(school=school, application=app, outcome=new,
                                             decided_by=request.user, notes=request.POST.get('notes', ''))
            if app.enquiry:
                app.enquiry.status = 'APPLIED' if new != 'ADMITTED' else 'ADMITTED'
                app.enquiry.save(update_fields=['status'])
            messages.success(request, f"Status → {app.get_status_display()}.")
        return redirect('portal:application_detail', pk=pk)

    return render(request, 'portal/admissions/detail.html', {
        'app': app,
        'documents': app.documents.all(),
        'decisions': app.decisions.select_related('decided_by'),
        'transferred': hasattr(app, 'transfer'),
    })


@login_required
def application_new(request):
    school = _school(request)
    enquiry_id = request.GET.get('enquiry')
    enquiry = AdmissionEnquiry.objects.filter(school=school, pk=enquiry_id).first() if enquiry_id else None
    if request.method == 'POST':
        stream_id = request.POST.get('stream_sought') or None
        if stream_id:
            stream = StreamDefinition.objects.filter(pk=stream_id, school=school).first()
            grade_id = request.POST.get('grade_sought') or None
            if not stream or (grade_id and stream.grade_id != int(grade_id)):
                messages.error(request, "Selected stream does not belong to the chosen grade.")
                return redirect(request.get_full_path())
        app = AdmissionApplication.objects.create(
            school=school, enquiry=enquiry,
            first_name=request.POST.get('first_name', '').strip(),
            last_name=request.POST.get('last_name', '').strip(),
            date_of_birth=request.POST.get('date_of_birth') or None,
            gender=request.POST.get('gender', ''),
            guardian_name=request.POST.get('guardian_name', '').strip(),
            guardian_phone=request.POST.get('guardian_phone', '').strip(),
            guardian_email=request.POST.get('guardian_email', ''),
            grade_sought_id=request.POST.get('grade_sought') or None,
            stream_sought_id=request.POST.get('stream_sought') or None,
            sibling_admission_no=request.POST.get('sibling_admission_no', ''),
            notes=request.POST.get('notes', ''),
            status='APPLIED',
        )
        if 'photo' in request.FILES:
            app.photo = request.FILES['photo']; app.save(update_fields=['photo'])
        if enquiry:
            enquiry.status = 'APPLIED'; enquiry.save(update_fields=['status'])
        messages.success(request, "Application recorded.")
        return redirect('portal:application_detail', pk=app.pk)
    return render(request, 'portal/admissions/new.html', {
        'enquiry': enquiry,
        'grades': GradeDefinition.objects.filter(school=school).prefetch_related('streams'),
    })


@login_required
def admission_letter_pdf(request, pk):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = _school(request)
    denied = pdf_gate_school(request)
    if denied:
        return denied

    app = get_object_or_404(AdmissionApplication, pk=pk, school=school)
    branding = SchoolBranding.objects.filter(school=school).first()
    letter, _ = AdmissionLetter.objects.get_or_create(
        school=school, application=app,
        defaults={'ref_no': f"ADM/{app.created_at.year}/{app.pk:04d}"})

    blank = request.GET.get('blank') == '1'
    FILL = '_____________________'
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))
    styles.add(ParagraphStyle(name='Body', fontSize=11, leading=17))

    resp = HttpResponse(content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="admission_letter_{letter.ref_no.replace("/", "_")}.pdf"'
    doc = SimpleDocTemplate(resp, pagesize=A4, topMargin=15*mm, bottomMargin=15*mm)
    els = []
    _pdf_header(els, school, branding, "ADMISSION LETTER", styles)

    active_term = AcademicTerm.objects.filter(school=school, is_active=True).first()
    report_date = active_term.start_date.strftime('%d/%m/%Y') if active_term and active_term.start_date else "the school's opening date"
    grade_txt = app.grade_sought.name if app.grade_sought else "—"
    stream_txt = f" ({app.stream_sought.name})" if app.stream_sought else ""

    fees = list(FeeStructure.objects.filter(
        school=school, grade=app.grade_sought,
    ).select_related('category').order_by('academic_term__start_date', 'category__name')) if app.grade_sought else []

    body = []
    body.append(Paragraph(f"Ref: {letter.ref_no} &nbsp;&nbsp;&nbsp; Date: {datetime.now():%d/%m/%Y}", styles['Small']))
    body.append(Spacer(1, 16))
    if blank:
        body.append(Paragraph(f"The Parent / Guardian: {FILL}<br/>of student: {FILL}", styles['Body']))
        body.append(Spacer(1, 12))
        body.append(Paragraph(
            f"We are pleased to offer {FILL} admission to {FILL} "
            f"for the academic year {FILL}. Please report on {FILL} "
            "with the items listed below.", styles['Body']))
    else:
        body.append(Paragraph(f"The Parent / Guardian of {app.full_name}", styles['Body']))
        body.append(Spacer(1, 12))
        body.append(Paragraph(
            f"We are pleased to offer <b>{app.full_name}</b> admission to "
            f"<b>{grade_txt}{stream_txt}</b> for {app.created_at.year}. Please report on "
            f"<b>{report_date}</b> with the items listed below.", styles['Body']))
    body.append(Spacer(1, 14))
    rows = [
        ['Admission no.', FILL if blank else 'Assigned on admission'],
        ['Reporting date', FILL if blank else report_date],
        ['Fees payable', 'As per the fee schedule below' if fees else 'As per the current fees structure'],
        ['Items required', 'School requirements list'],
    ]
    t = Table(rows, colWidths=[45*mm, None])
    t.setStyle(TableStyle([('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#e8eaec')),
                           ('FONT', (0,0), (-1,-1), 'Helvetica', 10),
                           ('FONT', (0,0), (0,-1), 'Helvetica-Bold', 10),
                           ('TOPPADDING', (0,0), (-1,-1), 6), ('BOTTOMPADDING', (0,0), (-1,-1), 6)]))
    body.append(t)

    if fees:
        body.append(Spacer(1, 14))
        body.append(Paragraph(f"<b>Fee schedule — {grade_txt}</b>", styles['Body']))
        body.append(Spacer(1, 6))
        multi_term = len({fs.term for fs in fees}) > 1
        fee_rows = [['Fee item', 'Amount (KES)'] + (['Term'] if multi_term else [])]
        for fs in fees:
            row = [fs.category.name, f"{fs.amount:,.2f}"]
            if multi_term:
                row.append(fs.term)
            fee_rows.append(row)
        total = sum(fs.amount for fs in fees)
        fee_rows.append(['Total', f"{total:,.2f}"] + ([''] if multi_term else []))
        ft = Table(fee_rows, colWidths=[70*mm, 40*mm] + ([None] if multi_term else []))
        ft.setStyle(TableStyle([
            ('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#e8eaec')),
            ('FONT', (0,0), (-1,-1), 'Helvetica', 10),
            ('FONT', (0,0), (-1,0), 'Helvetica-Bold', 10),
            ('FONT', (0,-1), (-1,-1), 'Helvetica-Bold', 10),
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#f3f4f6')),
            ('ALIGN', (1,0), (1,-1), 'RIGHT'),
            ('TOPPADDING', (0,0), (-1,-1), 5), ('BOTTOMPADDING', (0,0), (-1,-1), 5)]))
        body.append(ft)

    # One page ONLY (FB-2026-00088/89): the body zone reserves ~55% of the
    # printable page so the signature block + stamp always land on page 1.
    body_zone = Table([[body]], colWidths=[doc.width],
                      rowHeights=[int((A4[1] - 30*mm) * 0.55)])
    body_zone.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('LEFTPADDING', (0,0), (-1,-1), 0), ('RIGHTPADDING', (0,0), (-1,-1), 0),
        ('TOPPADDING', (0,0), (-1,-1), 0), ('BOTTOMPADDING', (0,0), (-1,-1), 0)]))
    els.append(body_zone)
    els.append(Spacer(1, 16))
    sig = []
    if branding and branding.head_signature:
        try: sig.append(Image(branding.head_signature.path, width=40*mm, height=15*mm))
        except Exception: pass
    if branding and branding.school_stamp:
        try:
            # Real-size stamp (~30mm), aspect preserved — the old fixed
            # 104mm image spilled the letter onto a second page (FB-93).
            from reportlab.lib.utils import ImageReader
            iw, ih = ImageReader(branding.school_stamp.path).getSize()
            side = 30*mm
            scale = min(side / iw, side / ih)
            sig.append(Image(branding.school_stamp.path, width=iw*scale, height=ih*scale, hAlign='RIGHT'))
        except Exception: pass
    if sig:
        t2 = Table([sig], colWidths=[doc.width/len(sig)]*len(sig))
        t2.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'BOTTOM')]))
        els.append(t2)
    els.append(Paragraph(f"Yours faithfully,<br/><b>{(branding.head_name if branding and branding.head_name else '________________')}</b><br/>"
                         f"{branding.get_head_designation_display() if branding else 'Head of Institution'}", styles['Body']))
    if school.motto:
        els.append(Spacer(1, 14))
        els.append(Paragraph(f"<para alignment='center'><i>{school.motto}</i></para>", styles['Small']))
    doc.build(els, onFirstPage=pdf_page_fn(school), onLaterPages=pdf_page_fn(school))
    return resp


@login_required
@require_POST
def admit_transfer(request, pk):
    """One-way gateway: Accepted applicant -> real Student record."""
    school = _school(request)
    app = get_object_or_404(AdmissionApplication, pk=pk, school=school)
    if app.status != 'ACCEPTED':
        messages.error(request, "Only an Accepted applicant can be admitted.")
        return redirect('portal:application_detail', pk=pk)
    if hasattr(app, 'transfer'):
        messages.error(request, "This applicant has already been transferred.")
        return redirect('portal:application_detail', pk=pk)
    grade = app.grade_sought
    stream = app.stream_sought or (grade.streams.first() if grade else None)
    if not grade:
        messages.error(request, "Set a grade before admitting.")
        return redirect('portal:application_detail', pk=pk)
    if stream and stream.grade_id != grade.id:
        # guard against legacy mismatched grade/stream pairs on the application
        stream = grade.streams.first()
    year = datetime.now().year
    serial = Student.objects.filter(school=school).count() + 1
    adm_no = f"ADM/{year}/{serial:04d}"
    with transaction.atomic():
        student = Student.objects.create(
            school=school, first_name=app.first_name, last_name=app.last_name,
            gender=app.gender or None, admission_number=adm_no,
            grade=grade, stream=stream, is_alumni=False, is_removed=False,
        )
        AdmissionTransfer.objects.create(school=school, application=app, student=student,
                                         transferred_by=request.user)
        app.status = 'ADMITTED'
        app.save(update_fields=['status', 'updated_at'])
        if app.enquiry:
            app.enquiry.status = 'ADMITTED'; app.enquiry.save(update_fields=['status'])
    messages.success(request, f"{app.full_name} admitted as {adm_no} → {grade.name} {stream.name if stream else ''}.")
    return redirect('portal:application_detail', pk=pk)


# ===========================================================================
# FINAL ASSESSMENT ANALYSIS
# ===========================================================================
@login_required
def analysis_dashboard(request):
    school = _school(request)
    if request.method == 'POST':
        grade = GradeDefinition.objects.filter(
            school=school, pk=request.POST.get('grade')).first()
        if not grade:
            messages.error(request, "Pick a grade for the exam setup.")
            return redirect('portal:analysis_dashboard')
        setup = FinalExamSetup.objects.create(
            school=school,
            exam_type=request.POST.get('exam_type', 'KJSEA'),
            year=int(request.POST.get('year') or datetime.now().year),
            grade=grade,
            name=request.POST.get('name', '').strip())
        # Learning areas come from the grade's subject setup — no manual pick.
        from .views import _get_grade_valid_subject_ids
        setup.subjects.set(Subject.objects.filter(
            school=school, id__in=_get_grade_valid_subject_ids(grade)))
        ResultBatch.objects.create(school=school, setup=setup,
                                   label=f"{setup} results", source='MANUAL')
        messages.success(request, "Exam setup created — enter results.")
        return redirect('portal:analysis_batch', pk=setup.batches.first().pk)
    setups = FinalExamSetup.objects.filter(school=school).prefetch_related('subjects', 'batches')
    return render(request, 'portal/analysis/dashboard.html', {
        'setups': setups,
        'grades': GradeDefinition.objects.filter(school=school).order_by('id'),
        'levels': FINAL_LEVELS,
    })


@login_required
@require_POST
def analysis_setup_delete(request, pk):
    """Permanently delete an exam setup, its result batches and every entered
    learner result. Admin-only and explicitly confirmed."""
    school = _school(request)
    if not _admin_only(request):
        return redirect('portal:analysis_dashboard')
    setup = get_object_or_404(FinalExamSetup, pk=pk, school=school)
    if not _serious_delete_confirmed(request):
        messages.error(request, "Deletion cancelled — type DELETE in capital letters to confirm.")
        return redirect('portal:analysis_dashboard')
    label = str(setup)
    n_batches = setup.batches.count()
    n_results = sum(batch.results.count() for batch in setup.batches.all())
    setup.delete()
    messages.warning(
        request,
        f"Exam setup “{label}”, {n_batches} result batch(es) and {n_results} entered result(s) were permanently deleted.")
    return redirect('portal:analysis_dashboard')


def _batch_stats(batch):
    subjects = list(batch.setup.subjects.all().order_by('name'))
    students = Student.objects.filter(school=batch.school, grade=batch.setup.grade,
                                      is_alumni=False, is_removed=False).order_by('first_name', 'last_name')
    results = {}
    for r in batch.results.all():
        results.setdefault(r.student_id, {})[r.subject_id] = r
    n_results = sum(len(v) for v in results.values())
    ranking = []
    for s in students:
        own = results.get(s.id, {})
        pts = sum(own[sub.id].points for sub in subjects if sub.id in own)
        entered = sum(1 for sub in subjects if sub.id in own)
        ranking.append({'student': s, 'pts': pts, 'entered': entered,
                        'mean': round(pts / entered, 1) if entered else 0})
    ranking.sort(key=lambda r: (-r['pts'], r['student'].last_name))
    for i, r in enumerate(ranking, 1):
        r['rank'] = i
    subj_stats = []
    for sub in subjects:
        rows = [results[s.id][sub.id] for s in students if sub.id in results.get(s.id, {})]
        if not rows:
            subj_stats.append({'subject': sub, 'n': 0, 'mean': 0, 'dist': {}, 'me_plus': 0})
            continue
        dist = {lv: sum(1 for r in rows if r.level == lv) for lv, *_ in FINAL_LEVELS}
        me_plus = sum(1 for r in rows if r.points >= 5)
        subj_stats.append({'subject': sub, 'n': len(rows), 'mean': round(sum(r.points for r in rows)/len(rows), 1),
                           'dist': dist, 'me_plus': round(100 * me_plus / len(rows))})
    return subjects, students, results, ranking, subj_stats, n_results


@login_required
def analysis_batch(request, pk):
    school = _school(request)
    batch = get_object_or_404(ResultBatch.objects.select_related('setup', 'setup__grade'), pk=pk, school=school)
    if request.method == 'POST':
        saved = 0
        for key, val in request.POST.items():
            if not key.startswith('r_') or not val:
                continue
            _, sid, subid = key.split('_')
            level = val.upper()
            if level not in LEVEL_POINTS:
                continue
            student = Student.objects.filter(school=school, pk=sid).first()
            subject = Subject.objects.filter(school=school, pk=subid).first()
            if not (student and subject):
                continue
            LearnerFinalResult.objects.update_or_create(
                school=school, batch=batch, student=student, subject=subject,
                defaults={'level': level})
            saved += 1
        # score % entry rows
        for key, val in request.POST.items():
            if not key.startswith('p_') or not val:
                continue
            _, sid, subid = key.split('_')
            try:
                pct = float(val)
            except ValueError:
                continue
            student = Student.objects.filter(school=school, pk=sid).first()
            subject = Subject.objects.filter(school=school, pk=subid).first()
            if not (student and subject):
                continue
            LearnerFinalResult.objects.update_or_create(
                school=school, batch=batch, student=student, subject=subject,
                defaults={'level': level_from_score(pct), 'score': pct})
            saved += 1
        messages.success(request, f"{saved} result(s) saved.")
        return redirect('portal:analysis_batch', pk=pk)

    subjects, students, results, ranking, subj_stats, n_results = _batch_stats(batch)
    return render(request, 'portal/analysis/batch.html', {
        'batch': batch, 'setup': batch.setup, 'subjects': subjects, 'students': students,
        'results': results, 'ranking': ranking, 'subj_stats': subj_stats, 'n_results': n_results,
        'levels': FINAL_LEVELS, 'max_pts': 8 * max(len(subjects), 1),
    })


@login_required
def analysis_excel_template(request, pk):
    school = _school(request)
    batch = get_object_or_404(ResultBatch.objects.select_related('setup'), pk=pk, school=school)
    subjects = list(batch.setup.subjects.all().order_by('name'))
    students = Student.objects.filter(school=school, grade=batch.setup.grade, is_alumni=False, is_removed=False).order_by('first_name')
    resp = HttpResponse(content_type='text/csv')
    resp['Content-Disposition'] = f'attachment; filename="{batch.setup.exam_type}_{batch.setup.year}_template.csv"'
    w = csv.writer(resp)
    w.writerow(['admission_number', 'learner_name'] + [s.name for s in subjects])
    for st in students:
        w.writerow([st.admission_number, f"{st.first_name} {st.last_name}"] + [''] * len(subjects))
    return resp


@login_required
@require_POST
def analysis_excel_upload(request, pk):
    school = _school(request)
    batch = get_object_or_404(ResultBatch.objects.select_related('setup'), pk=pk, school=school)
    f = request.FILES.get('file')
    if not f:
        messages.error(request, "Choose a CSV file.")
        return redirect('portal:analysis_batch', pk=pk)
    subjects = {s.name.lower(): s for s in batch.setup.subjects.all()}
    students = {s.admission_number: s for s in
                Student.objects.filter(school=school, grade=batch.setup.grade)}
    saved = skipped = 0
    reader = csv.reader(io.TextIOWrapper(f, 'utf-8'))
    header = [h.strip().lower() for h in next(reader)]
    subj_cols = [(i, subjects[h]) for i, h in enumerate(header) if h in subjects]
    for row in reader:
        if not row:
            continue
        student = students.get(row[0].strip())
        if not student:
            skipped += 1
            continue
        for i, subj in subj_cols:
            if i >= len(row) or not row[i].strip():
                continue
            cell = row[i].strip().upper()
            try:
                pct = float(cell)
                level, score = level_from_score(pct), pct
            except ValueError:
                level, score = (cell if cell in LEVEL_POINTS else None), None
            if not level:
                skipped += 1
                continue
            LearnerFinalResult.objects.update_or_create(
                school=school, batch=batch, student=student, subject=subj,
                defaults={'level': level, 'score': score})
            saved += 1
    messages.success(request, f"Imported {saved} result(s)" + (f", skipped {skipped} cell(s)." if skipped else "."))
    return redirect('portal:analysis_batch', pk=pk)


@login_required
def result_slip_pdf(request, pk, student_id):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = _school(request)
    batch = get_object_or_404(ResultBatch.objects.select_related('setup', 'setup__grade'), pk=pk, school=school)
    student = get_object_or_404(Student, pk=student_id, school=school)
    denied = pdf_gate_students(request, [student])
    if denied:
        return denied
    branding = SchoolBranding.objects.filter(school=school).first()
    subjects, students, results, ranking, subj_stats, n_results = _batch_stats(batch)
    rank = next((r['rank'] for r in ranking if r['student'].id == student.id), None)
    total = next((r['pts'] for r in ranking if r['student'].id == student.id), 0)

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8, textColor=colors.HexColor('#5d5f60')))
    resp = HttpResponse(content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="result_slip_{student.admission_number}.pdf"'
    doc = SimpleDocTemplate(resp, pagesize=A4, topMargin=15*mm)
    els = []
    _pdf_header(els, school, branding, f"{batch.setup.exam_type} {batch.setup.year} — RESULT SLIP", styles)
    els.append(Paragraph(f"<b>{student.first_name} {student.last_name}</b> &nbsp;·&nbsp; "
                         f"{student.admission_number} &nbsp;·&nbsp; {batch.setup.grade.name}", styles['Normal']))
    els.append(Spacer(1, 10))
    rows = [['Learning area', 'Score', 'Level', 'Points']]
    for sub in subjects:
        r = results.get(student.id, {}).get(sub.id)
        rows.append([sub.name, f"{r.score:.0f}%" if r and r.score is not None else '—',
                     r.level if r else '—', str(r.points) if r else '—'])
    rows.append(['Total', '', '', f"{total} / {8*max(len(subjects),1)}"])
    rows.append(['Rank', '', '', f"{rank} of {len(students)}" if rank else '—'])
    t = Table(rows, colWidths=[None, 25*mm, 25*mm, 30*mm])
    t.setStyle(TableStyle([('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#e8eaec')),
                           ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#f0f1f2')),
                           ('FONT', (0,0), (-1,-1), 'Helvetica', 9),
                           ('FONT', (0,0), (-1,0), 'Helvetica-Bold', 9),
                           ('FONT', (0,-2), (-1,-1), 'Helvetica-Bold', 9)]))
    els.append(t)
    els.append(Spacer(1, 24))
    if branding and branding.head_signature:
        try:
            from reportlab.platypus import Image
            els.append(Image(branding.head_signature.path, width=40*mm, height=15*mm))
        except Exception:
            pass
    els.append(Paragraph(f"<b>{(branding.head_name if branding and branding.head_name else '________________')}</b><br/>"
                         f"{branding.get_head_designation_display() if branding else 'Head of Institution'}", styles['Normal']))
    if school.motto:
        els.append(Paragraph(f"<para alignment='center'><i>{school.motto}</i></para>", styles['Small']))
    doc.build(els, onFirstPage=pdf_page_fn(school), onLaterPages=pdf_page_fn(school))
    return resp


@login_required
def analysis_batch_pdf(request, pk):
    """Whole-batch final analysis as a branded PDF register — rank order,
    per-subject levels, totals and means."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate,
                                    Table, TableStyle, Paragraph)
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    school = _school(request)
    denied = pdf_gate_school(request)
    if denied:
        return denied
    batch = get_object_or_404(ResultBatch.objects.select_related('setup', 'setup__grade'),
                              pk=pk, school=school)
    branding = SchoolBranding.objects.filter(school=school).first()
    subjects, students, results, ranking, subj_stats, _n = _batch_stats(batch)

    resp = HttpResponse(content_type='application/pdf')
    resp['Content-Disposition'] = (f'inline; filename="{batch.setup.exam_type}_'
                                   f'{batch.setup.year}_analysis.pdf"')
    doc = BaseDocTemplate(resp, pagesize=landscape(A4), topMargin=12*mm,
                          bottomMargin=30*mm, leftMargin=12*mm, rightMargin=12*mm)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id='normal')

    def _footer(c, d):
        from .views import _draw_pdf_signature_footer
        _draw_pdf_signature_footer(c, d, branding=branding, user=request.user,
                                   officer_role='Timetabler')

    doc.addPageTemplates([PageTemplate(id='page', frames=[frame], onPage=logo_watermark_page_fn(school), onPageEnd=_footer)])

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Small', fontSize=8,
                              textColor=colors.HexColor('#5d5f60')))
    els = []
    _pdf_header(els, school, branding,
                f"{batch.setup.exam_type} {batch.setup.year} — {batch.setup.grade.name.upper()} FINAL ANALYSIS",
                styles)

    cell = ParagraphStyle('ACell', fontSize=7.5, leading=9)
    headers = ['Rank', 'Adm No', 'Learner'] + [s.name for s in subjects] + ['Pts', 'Mean']
    rows = [headers]
    for r in ranking:
        s = r['student']
        own = results.get(s.id, {})
        rows.append([str(r['rank']), s.admission_number,
                     Paragraph(f"{s.first_name} {s.last_name}", cell)]
                    + [own[sub.id].level if sub.id in own else '—' for sub in subjects]
                    + [str(r['pts']), f"{r['mean']:.1f}"])
    # subject-mean summary row
    rows.append(['', '', Paragraph('<b>Subject mean (pts)</b>', cell)]
                + [f"{st['mean']:.1f}" if st['n'] else '—' for st in subj_stats]
                + ['', ''])

    subj_w = (doc.width - 12*mm - 22*mm - 60*mm - 14*mm - 14*mm) / max(len(subjects), 1)
    table = Table(rows, repeatRows=1,
                  colWidths=[12*mm, 22*mm, 60*mm] + [subj_w]*len(subjects) + [14*mm, 14*mm])
    style_cmds = [
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cdced1')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0f1f2')),
        ('FONT', (0, 0), (-1, 0), 'Helvetica-Bold', 7.5),
        ('FONT', (0, 1), (-1, -1), 'Helvetica', 7.5),
        ('ALIGN', (0, 0), (1, -1), 'CENTER'),
        ('ALIGN', (3, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f0f1f2')),
        ('FONT', (0, -1), (-1, -1), 'Helvetica-Bold', 7.5),
    ]
    table.setStyle(TableStyle(style_cmds))
    els.append(table)
    doc.build(els)
    return resp


# ===========================================================================
# ADMISSIONS — BULK JSON UPLOAD
# ===========================================================================

_ADMISSION_DOB_FORMATS = ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y')


def _parse_admission_rows(school, payload):
    """Parse pasted JSON into validated row dicts.

    Returns (rows, fatal_error). Each row: {'n', 'data', 'grade', 'stream',
    'dob', 'gender', 'status', 'exists', 'errors'}.
    """
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as e:
        return [], f"That doesn't look like JSON — {e.msg} (line {e.lineno}, column {e.colno})."

    if isinstance(data, dict):
        data = data.get('applications', data.get('students', data.get('applicants', [])))
    if not isinstance(data, list):
        return [], 'The JSON must be a list of applicants, or an object with an "applications" list.'
    if not data:
        return [], 'The payload contained no applicants.'

    grade_objs = list(GradeDefinition.objects.filter(school=school).prefetch_related('streams'))
    grades = {g.name.strip().lower(): g for g in grade_objs}
    grades.update({str(g.id): g for g in grade_objs})
    streams = {(s.grade_id, s.name.strip().lower()): s
               for s in StreamDefinition.objects.filter(school=school)}
    streams_by_id = {s.id: s for s in StreamDefinition.objects.filter(school=school)}

    existing = {
        (a.first_name.strip().lower(), a.last_name.strip().lower(),
         a.date_of_birth.isoformat() if a.date_of_birth else '',
         (a.guardian_phone or '').strip())
        for a in AdmissionApplication.objects.filter(school=school)
    }

    valid_statuses = dict(AdmissionApplication.Status.choices)
    gmap = {'M': 'M', 'MALE': 'M', 'BOY': 'M', 'F': 'F', 'FEMALE': 'F', 'GIRL': 'F'}

    rows, seen_in_file = [], {}
    for i, item in enumerate(data, 1):
        row = {'n': i, 'data': item, 'grade': None, 'stream': None, 'dob': None,
               'gender': '', 'status': 'NEW', 'exists': False, 'errors': []}
        if not isinstance(item, dict):
            row['errors'].append('Each applicant must be an object, e.g. {"first_name": …}.')
            rows.append(row)
            continue

        for f in ('first_name', 'last_name', 'guardian_name', 'guardian_phone', 'gender'):
            if not str(item.get(f) or '').strip():
                row['errors'].append(f'"{f}" is required.')

        gkey = str(item.get('grade_sought') or '').strip()
        if not gkey:
            row['errors'].append('"grade_sought" is required.')
        else:
            grade = grades.get(gkey.lower()) or grades.get(gkey)
            if not grade:
                row['errors'].append(f'Grade "{gkey}" not found — use the exact name from class setup.')
            else:
                row['grade'] = grade

        skey = str(item.get('stream_sought') or '').strip()
        if skey:
            stream = streams_by_id.get(int(skey)) if skey.isdigit() else None
            if stream and row['grade'] and stream.grade_id != row['grade'].id:
                stream = None
            if not stream and row['grade']:
                stream = streams.get((row['grade'].id, skey.lower()))
            if not stream:
                row['errors'].append(f'Stream "{skey}" not found in {row["grade"].name if row["grade"] else "any grade"}.')
            else:
                row['stream'] = stream

        dob_raw = str(item.get('date_of_birth') or '').strip()
        if dob_raw:
            for fmt in _ADMISSION_DOB_FORMATS:
                try:
                    row['dob'] = datetime.strptime(dob_raw, fmt).date()
                    break
                except ValueError:
                    continue
            if not row['dob']:
                row['errors'].append(f'date_of_birth "{dob_raw}" — use YYYY-MM-DD.')

        g = str(item.get('gender') or '').strip().upper()
        if g:
            row['gender'] = gmap.get(g, '')
            if not row['gender']:
                row['errors'].append(f'gender "{item.get("gender")}" — use M or F.')

        st = str(item.get('status') or 'NEW').strip().upper()
        if st not in valid_statuses:
            row['errors'].append(f'status "{st}" is not a valid application status.')
        else:
            row['status'] = st

        key = (str(item.get('first_name', '')).strip().lower(),
               str(item.get('last_name', '')).strip().lower(),
               row['dob'].isoformat() if row['dob'] else '',
               str(item.get('guardian_phone', '')).strip())
        if key in seen_in_file:
            row['errors'].append(f'Duplicate of row #{seen_in_file[key]} in this file.')
        else:
            seen_in_file[key] = i
        if not row['errors'] and key in existing:
            row['exists'] = True

        rows.append(row)
    return rows, None


@login_required
def bulk_upload_admissions(request):
    """Bulk-import admission applications from pasted JSON: paste → verify → commit."""
    if request.user.role != 'ADMIN':
        messages.error(request, "Admin access required.")
        return redirect('portal:admissions_dashboard')
    school = _school(request)

    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    ex_grade = grades.first()
    ex_stream = ex_grade.streams.first() if ex_grade else None
    example = {
        "applications": [
            {
                "first_name": "Jane", "last_name": "Wanjiru",
                "date_of_birth": "2016-03-14", "gender": "F",
                "guardian_name": "Mary Wanjiru", "guardian_phone": "0712345678",
                "guardian_email": "mary@example.com",
                "grade_sought": ex_grade.name if ex_grade else "Grade 1",
                "stream_sought": ex_stream.name if ex_stream else "East",
                "notes": "Transfer from XYZ Academy"
            },
            {
                "first_name": "John", "last_name": "Mwangi",
                "guardian_name": "Peter Mwangi", "guardian_phone": "0722000111",
                "grade_sought": ex_grade.name if ex_grade else "Grade 1"
            }
        ]
    }

    ctx = {'step': 'paste', 'rows': [], 'fatal': '', 'payload': '', 'summary': None,
           'example_json': json.dumps(example, indent=2), 'grades': grades}

    if request.method == 'POST':
        ctx['payload'] = request.POST.get('payload', '').strip()
        if not ctx['payload']:
            ctx['fatal'] = 'Paste the JSON payload first.'
        else:
            rows, fatal = _parse_admission_rows(school, ctx['payload'])
            if fatal:
                ctx['fatal'] = fatal
            else:
                ctx['rows'] = rows
                if request.POST.get('action') == 'commit':
                    valid = [r for r in rows if not r['errors'] and not r['exists']]
                    with transaction.atomic():
                        for r in valid:
                            d = r['data']
                            AdmissionApplication.objects.create(
                                school=school,
                                first_name=str(d.get('first_name', '')).strip(),
                                last_name=str(d.get('last_name', '')).strip(),
                                date_of_birth=r['dob'],
                                gender=r['gender'],
                                guardian_name=str(d.get('guardian_name', '')).strip(),
                                guardian_phone=str(d.get('guardian_phone', '')).strip(),
                                guardian_email=str(d.get('guardian_email') or '').strip(),
                                grade_sought=r['grade'],
                                stream_sought=r['stream'],
                                sibling_admission_no=str(d.get('sibling_admission_no') or '').strip(),
                                notes=str(d.get('notes') or ''),
                                status=r['status'] or 'NEW',
                            )
                    ctx['step'] = 'done'
                    ctx['summary'] = {'created': len(valid), 'skipped': len(rows) - len(valid)}
                    if valid:
                        messages.success(request, f"Imported {len(valid)} application{'s' if len(valid) != 1 else ''}.")
                else:
                    ctx['step'] = 'preview'
                    ctx['ok_count'] = sum(1 for r in rows if not r['errors'] and not r['exists'])
                    ctx['dup_count'] = sum(1 for r in rows if r['exists'] and not r['errors'])
                    ctx['err_count'] = sum(1 for r in rows if r['errors'])

    return render(request, 'portal/admissions/bulk_upload.html', ctx)
