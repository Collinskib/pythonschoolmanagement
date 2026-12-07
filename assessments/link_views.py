"""
Exam links (upgrade blueprint §1): a teacher creates a secret link, attaches
a bank paper or uploads a paper file, and every learner in the scoped streams
gets a unique 6-digit PIN. Learners open the link, type their PIN and sit the
exam — no account needed.

Link attempts ride on the existing exam engine: generating a link creates one
PaperAssignment per stream (``PaperAssignment.exam_link``), so autosave,
auto-marking, the marking queue, analytics and parent notifications all work
unchanged. The PIN only gates entry.
"""
import json
import random
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.models import (
    GradeDefinition, StreamDefinition, Student, Subject,
)
from portal.views import staff_required, _grade_subject_map

from .models import (
    AssessmentPaper, ExamAttempt, ExamLink, ExamLinkPin, PaperItem,
    Question, _pin_lookup, generate_link_pin,
)
from .exam_views import (
    SESSION_SCHOOL, SESSION_STUDENT, _client_ip, _learner, finalize_attempt,
)

SESSION_LINK = 'examlink_id'
SESSION_PIN = 'examlink_pin_id'
MAX_PIN_TRIES = 5
ALLOWED_UPLOAD_EXT = ('.pdf', '.docx', '.doc', '.png', '.jpg', '.jpeg', '.webp')


# ----------------------------------------------------------------------
# Staff: list / create / manage
# ----------------------------------------------------------------------
def _staff_link(request, pk):
    return get_object_or_404(
        ExamLink.objects.select_related('paper', 'paper__subject', 'paper__grade',
                                        'created_by').prefetch_related('streams'),
        pk=pk, school=request.user.school,
    )


@staff_required
def exam_links(request):
    """Assessment Portal > Exam Links — all links with status + counts."""
    school = request.user.school
    links = (ExamLink.objects.filter(school=school)
             .select_related('paper', 'paper__subject', 'paper__grade')
             .prefetch_related('streams')
             .annotate(n_pins=Count('pins', distinct=True),
                       n_attempts=Count('assignments__attempts', distinct=True)))
    return render(request, 'assessments/links/list.html', {
        'active': 'assessments', 'subnav': 'links', 'links': links,
    })


def _upload_source_paper(request, title, subject, grade, link_form):
    """Build a hidden AssessmentPaper holding the numbered answer boxes
    (or the single photo-upload prompt) for an uploaded paper file."""
    mode = link_form['answer_mode']
    marks_each = link_form['marks_each']
    paper = AssessmentPaper.objects.create(
        school=request.user.school, title=title, subject=subject, grade=grade,
        term=link_form['term'], academic_year=link_form['academic_year'],
        type=link_form['paper_type'], duration_minutes=link_form['duration'],
        instructions='Open the attached question paper file, then answer here.',
        status=AssessmentPaper.Status.PUBLISHED,
        created_by=request.user,
    )
    if mode == ExamLink.AnswerMode.PHOTO_UPLOAD:
        count, instr = 1, 'Write your answers on paper, take a clear photo and upload it below.'
        qtype = Question.Type.ESSAY
    else:
        count = link_form['answer_count']
        instr = 'Write the answer to question {n} of the uploaded paper.'
        qtype = Question.Type.SHORT_ANSWER
    for n in range(1, count + 1):
        q = Question.objects.create(
            school=request.user.school, subject=subject, grade=grade,
            qtype=qtype, text=(instr.format(n=n)),
            marks=marks_each, status=Question.Status.APPROVED,
        )
        PaperItem.objects.create(paper=paper, question=q, order=n, marks=marks_each)
    return paper


@staff_required
def exam_link_new(request):
    """Create link: pick a bank paper or upload a file, set window/duration,
    then GENERATE — one secret link + one unique PIN per learner."""
    school = request.user.school

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        source = request.POST.get('source', 'paper')
        paper_id = request.POST.get('paper')
        stream_ids = [s for s in request.POST.getlist('streams') if s.isdigit()]

        errors = []
        if not title:
            errors.append('Give the exam a title.')

        try:
            open_dt = timezone.make_aware(
                datetime.fromisoformat(request.POST.get('opens_at', '')))
            close_dt = timezone.make_aware(
                datetime.fromisoformat(request.POST.get('closes_at', '')))
            if close_dt <= open_dt:
                errors.append('The close time must be after the open time.')
        except (TypeError, ValueError):
            errors.append('Give a valid opening and closing date/time.')
            open_dt = close_dt = None

        try:
            duration = max(1, int(request.POST.get('duration') or 60))
        except ValueError:
            duration = 60

        streams = list(StreamDefinition.objects.filter(
            school=school, pk__in=stream_ids).select_related('grade'))
        if not streams:
            errors.append('Choose at least one class / stream.')

        paper = None
        source_file = None
        answer_mode = ExamLink.AnswerMode.ONLINE
        answer_count = 0
        try:
            marks_each = Decimal(str(request.POST.get('marks_each') or '5'))
            if marks_each <= 0:
                marks_each = Decimal('5')
        except Exception:
            marks_each = Decimal('5')

        upload_form = {}
        if source == 'upload':
            f = request.FILES.get('paper_file')
            if not f:
                errors.append('Upload the question paper file.')
            elif not f.name.lower().endswith(ALLOWED_UPLOAD_EXT):
                errors.append('Paper file must be a PDF, Word document or image.')
            source_file = f
            subject = Subject.objects.filter(
                school=school, pk=request.POST.get('subject')).first()
            grade = GradeDefinition.objects.filter(
                school=school, pk=request.POST.get('grade')).first()
            if not subject:
                errors.append('Choose the subject for the uploaded paper.')
            if not grade:
                errors.append('Choose the grade for the uploaded paper.')
            answer_mode = request.POST.get('answer_mode')
            if answer_mode not in (ExamLink.AnswerMode.ANSWER_SHEET,
                                   ExamLink.AnswerMode.PHOTO_UPLOAD):
                answer_mode = ExamLink.AnswerMode.ANSWER_SHEET
            try:
                answer_count = max(1, min(200, int(request.POST.get('answer_count') or 0)))
            except ValueError:
                answer_count = 0
            if answer_mode == ExamLink.AnswerMode.ANSWER_SHEET and not answer_count:
                errors.append('How many numbered answer boxes does the paper need?')
            upload_form = {
                'subject': subject, 'grade': grade,
                'answer_mode': answer_mode, 'answer_count': answer_count or 1,
                'marks_each': marks_each,
                'term': request.POST.get('term') or 'TERM_1',
                'academic_year': int(request.POST.get('academic_year') or timezone.now().year),
                'paper_type': request.POST.get('paper_type') or AssessmentPaper.Type.CAT,
                'duration': duration,
            }
        else:
            paper = AssessmentPaper.objects.filter(
                school=school, pk=paper_id, status=AssessmentPaper.Status.PUBLISHED,
            ).first()
            if not paper:
                errors.append('Choose a published paper from the library.')

        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            with transaction.atomic():
                if source == 'upload':
                    paper = _upload_source_paper(request, title, upload_form['subject'],
                                                 upload_form['grade'], upload_form)
                link = ExamLink.objects.create(
                    school=school, title=title, paper=paper,
                    source_file=source_file, answer_mode=answer_mode,
                    answer_count=answer_count, marks_each=marks_each,
                    opens_at=open_dt, closes_at=close_dt,
                    duration_minutes=duration,
                    late_join_full_duration=bool(request.POST.get('late_join_full_duration')),
                    shuffle_questions=bool(request.POST.get('shuffle_questions')),
                    shuffle_options=bool(request.POST.get('shuffle_options')),
                    hide_results=bool(request.POST.get('hide_results', 'on')),
                    created_by=request.user,
                )
                link.streams.set(streams)

                for stream in streams:
                    assignment = link.assignments.create(
                        school=school, paper=paper, stream=stream,
                        open_at=open_dt, close_at=close_dt, max_attempts=1,
                        shuffle_questions=link.shuffle_questions,
                        shuffle_options=link.shuffle_options,
                        created_by=request.user,
                    )
                    from .analytics_views import notify_parents_of_assignment
                    notify_parents_of_assignment(assignment)

            # PINs are generated in the browser (crypto-random) and saved back
            # in batches — hashing every PIN in this request timed out on big
            # classes. The detail page's ?genpins=1 flow does the round trip.
            return redirect(f"/assessments/links/{link.pk}/?genpins=1")

    return render(request, 'assessments/links/form.html', {
        'active': 'assessments', 'subnav': 'links',
        'papers': AssessmentPaper.objects.filter(
            school=school, status=AssessmentPaper.Status.PUBLISHED
        ).select_related('subject', 'grade'),
        'streams': StreamDefinition.objects.filter(school=school)
            .select_related('grade').order_by('grade__sequence', 'name'),
        'subjects': Subject.objects.filter(school=school, is_active=True).order_by('name'),
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'grade_subject_map': _grade_subject_map(school),
        'answer_modes': ExamLink.AnswerMode.choices,
        'now': timezone.localtime(),
        'one_hour_later': timezone.localtime() + timedelta(hours=1),
    })


def _unique_pin(link_id):
    """6-digit PIN unique within the link."""
    for _ in range(50):
        pin = generate_link_pin()
        if not ExamLinkPin.objects.filter(link_id=link_id, pin_lookup=_pin_lookup(link_id, pin)).exists():
            return pin
    return generate_link_pin()


@staff_required
def exam_link_detail(request, pk):
    """Link status, shareable URL, PIN table and controls."""
    link = _staff_link(request, pk)
    school = request.user.school

    pin_rows = (link.pins.select_related('student', 'student__stream')
                .order_by('student__stream__name', 'student__admission_number'))
    status_by_student = {
        a.student_id: a.status
        for a in ExamAttempt.objects.filter(assignment__exam_link=link)
    }

    # One-time plaintext reveal for a just-generated batch (session-held).
    batch = None
    if request.GET.get('show') == '1':
        batch_raw = request.session.get(f'link_pins_{link.pk}')
        if batch_raw:
            ids = [r[0] for r in batch_raw]
            students_by_id = {s.pk: s for s in Student.objects.filter(pk__in=ids)}
            batch = [(students_by_id[i], p) for i, p in batch_raw if i in students_by_id]

    url = request.build_absolute_uri(f'/exam/{link.token}/')
    return render(request, 'assessments/links/detail.html', {
        'active': 'assessments', 'subnav': 'links', 'link': link,
        'link_url': url, 'pin_rows': pin_rows, 'batch': batch,
        'attempt_status': status_by_student,
        'n_submitted': sum(1 for s in status_by_student.values()
                           if s != ExamAttempt.Status.IN_PROGRESS),
    })


@require_POST
@staff_required
def exam_link_action(request, pk):
    """Pause / resume / close / delete a link (blueprint: pause or close instantly)."""
    link = _staff_link(request, pk)
    action = request.POST.get('action')

    if action == 'pause' and link.status not in (ExamLink.Status.PAUSED, ExamLink.Status.CLOSED):
        link.status = ExamLink.Status.PAUSED
        link.save(update_fields=['status'])
        messages.success(request, 'Exam paused — learners cannot enter right now.')
    elif action == 'resume' and link.status == ExamLink.Status.PAUSED:
        link.status = ExamLink.Status.SCHEDULED
        link.save(update_fields=['status'])
        messages.success(request, 'Exam resumed.')
    elif action == 'close' and link.status != ExamLink.Status.CLOSED:
        link.status = ExamLink.Status.CLOSED
        link.closes_at = min(link.closes_at, timezone.now())
        link.save(update_fields=['status', 'closes_at'])
        # Lock every open attempt: auto-submit so scripts can't linger.
        for a in ExamAttempt.objects.filter(
                assignment__exam_link=link, status=ExamAttempt.Status.IN_PROGRESS):
            finalize_attempt(a, auto=True)
        messages.success(request, 'Exam closed — all open sittings were submitted.')
    elif action == 'delete' and not ExamAttempt.objects.filter(
            assignment__exam_link=link).exclude(
            status=ExamAttempt.Status.IN_PROGRESS).exists():
        link.delete()
        messages.success(request, 'Exam link deleted.')
        return redirect('assessments:exam_links')
    else:
        messages.error(request, 'That action is not allowed for this link.')
    return redirect('assessments:exam_link_detail', pk=pk)


@require_POST
@staff_required
def link_pin_reset(request, pk, pin_id):
    """Regenerate one learner's PIN (unlock + show once). Blueprint: teacher
    resets locked PINs from Learner PINs / the link page."""
    link = _staff_link(request, pk)
    pin_row = get_object_or_404(link.pins.select_related('student'), pk=pin_id)
    if pin_row.used_at:
        messages.error(request, 'This PIN was already used to sit the exam — reset is for unusable PINs.')
        return redirect('assessments:exam_link_detail', pk=pk)
    pin = _unique_pin(link.pk)
    pin_row.set_pin(pin)
    pin_row.save(update_fields=['pin_hash', 'pin_lookup', 'attempts', 'locked', 'used_at'])
    request.session[f'link_pins_{link.pk}'] = [[pin_row.student_id, pin]]
    messages.success(request, f'New PIN issued for {pin_row.student.first_name} {pin_row.student.last_name} — print it now.')
    return redirect(f"{request.POST.get('next') or f'/assessments/links/{link.pk}/'}?show=1")


@staff_required
def link_pin_data(request, pk):
    """JSON: learners in this link's streams still missing a PIN — consumed by
    the client-side generator (browser generates PINs, we just store them)."""
    link = get_object_or_404(ExamLink, pk=pk, school=request.user.school)
    have = set(ExamLinkPin.objects.filter(link=link).values_list('student_id', flat=True))
    learners = list(
        Student.objects.filter(school=link.school, stream__in=link.streams.all(),
                               is_alumni=False, is_removed=False)
        .exclude(id__in=have).order_by('stream__name', 'admission_number')
        .values('id', 'admission_number', 'first_name', 'last_name', 'stream__name'))
    return JsonResponse({'learners': learners})


@staff_required
def link_pin_save(request, pk):
    """JSON POST [{student_id, pin}] — hash + bulk-insert browser-generated PINs."""
    link = get_object_or_404(ExamLink, pk=pk, school=request.user.school)
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        items = json.loads(request.body or '[]')
    except ValueError:
        return JsonResponse({'error': 'bad json'}, status=400)
    if not isinstance(items, list) or len(items) > 500:
        return JsonResponse({'error': 'batch too large'}, status=400)
    valid_students = set(Student.objects.filter(
        school=link.school, stream__in=link.streams.all()).values_list('id', flat=True))
    seen_lookup = set(ExamLinkPin.objects.filter(link=link).values_list('pin_lookup', flat=True))
    rows, skipped = [], []
    for it in items:
        sid, pin = it.get('student_id'), str(it.get('pin', ''))
        if sid not in valid_students or not (pin.isdigit() and len(pin) == 6):
            skipped.append(sid)
            continue
        lookup = _pin_lookup(link.pk, pin)
        if lookup in seen_lookup:
            skipped.append(sid)
            continue
        seen_lookup.add(lookup)
        row = ExamLinkPin(link=link, student_id=sid)
        row.set_pin_fast(pin)
        rows.append(row)
    ExamLinkPin.objects.bulk_create(rows, ignore_conflicts=True)
    return JsonResponse({'saved': len(rows), 'skipped': skipped})


@staff_required
def link_pins_print(request, pk):
    """Printable PIN slips for a just-generated batch (shown once)."""
    link = _staff_link(request, pk)
    batch = request.session.get(f'link_pins_{link.pk}')
    if not batch:
        messages.error(request, 'No freshly generated PINs to print — generate the link or reset a PIN first.')
        return redirect('assessments:exam_link_detail', pk=pk)
    ids = [r[0] for r in batch]
    students_by_id = {s.pk: s for s in
                      Student.objects.filter(pk__in=ids).select_related('stream', 'grade')}
    rows = [(students_by_id[i], p) for i, p in batch if i in students_by_id]
    return render(request, 'assessments/links/pins_print.html', {
        'rows': rows, 'link': link, 'school': request.user.school,
        'link_url': request.build_absolute_uri(f'/exam/{link.token}/'),
    })


# ----------------------------------------------------------------------
# Learner: open link → enter PIN → sit exam
# ----------------------------------------------------------------------
def _link_by_token(token):
    return get_object_or_404(
        ExamLink.objects.select_related('paper', 'paper__subject', 'paper__grade',
                                        'school'), token=token)


def _pin_attempt_for(link, student):
    return ExamAttempt.objects.filter(
        assignment__exam_link=link, student=student,
        status=ExamAttempt.Status.IN_PROGRESS,
    ).first()


def link_entry(request, token):
    """Public exam gate at /exam/<token>/ — learner types their unique PIN."""
    link = _link_by_token(token)

    if request.session.get(SESSION_LINK) == link.pk and _learner(request):
        return redirect('assessments:link_briefing', token=token)

    tries = request.session.get(f'link_tries_{link.pk}', 0)
    locked_out = tries >= MAX_PIN_TRIES

    if request.method == 'POST' and not locked_out:
        pin_str = (request.POST.get('pin') or '').strip()
        pin_row = ExamLinkPin.find(link, pin_str) if pin_str else None

        if pin_row is None:
            tries += 1
            request.session[f'link_tries_{link.pk}'] = tries
            left = MAX_PIN_TRIES - tries
            locked_out = left <= 0
            messages.error(request, 'Wrong PIN.' + ('' if locked_out else f' {left} tr{"y" if left == 1 else "ies"} left.'))
        elif pin_row.locked:
            messages.error(request, 'This PIN is locked. Ask your teacher to reset it.')
        else:
            student = pin_row.student
            in_scope = student.stream_id and link.streams.filter(pk=student.stream_id).exists()
            if not in_scope or student.is_alumni:
                messages.error(request, 'This exam is not for your class.')
            elif not link.is_open:
                now = timezone.now()
                if link.status == ExamLink.Status.PAUSED:
                    messages.error(request, 'The teacher has paused this exam — try again shortly.')
                elif now < link.opens_at:
                    messages.error(request, f'This exam opens {timezone.localtime(link.opens_at):%d %b %Y %H:%M}.')
                else:
                    messages.error(request, 'This exam has closed.')
            else:
                open_attempt = _pin_attempt_for(link, student)
                if pin_row.used_at and not open_attempt:
                    messages.error(request, 'This PIN was already used to submit the exam.')
                else:
                    # Second device sharing a PIN is flagged on the attempt.
                    if open_attempt and open_attempt.start_ip and \
                            open_attempt.start_ip != _client_ip(request):
                        open_attempt.second_device = True
                        open_attempt.save(update_fields=['second_device'])
                    request.session.cycle_key()
                    request.session[SESSION_STUDENT] = student.pk
                    request.session[SESSION_SCHOOL] = student.school_id
                    request.session[SESSION_LINK] = link.pk
                    request.session[SESSION_PIN] = pin_row.pk
                    return redirect('assessments:link_briefing', token=token)

    return render(request, 'assessments/learner/link_entry.html', {
        'link': link, 'locked_out': locked_out,
        'tries_left': max(0, MAX_PIN_TRIES - tries),
    })


def _link_session(request, link):
    """(student, pin_row) for the logged-in link session, else (None, None)."""
    if request.session.get(SESSION_LINK) != link.pk:
        return None, None
    student = _learner(request)
    pin_row = ExamLinkPin.objects.filter(
        pk=request.session.get(SESSION_PIN), link=link).first()
    return student, pin_row


def link_briefing(request, token):
    link = _link_by_token(token)
    student, pin_row = _link_session(request, link)
    if not student or not pin_row:
        return redirect('assessments:link_entry', token=token)

    attempt = _pin_attempt_for(link, student)
    last = ExamAttempt.objects.filter(
        assignment__exam_link=link, student=student,
    ).exclude(status=ExamAttempt.Status.IN_PROGRESS).order_by('-submitted_at').first()

    return render(request, 'assessments/learner/link_briefing.html', {
        'link': link, 'student': student, 'open_attempt': attempt,
        'last_attempt': last, 'open': link.is_open,
    })


@require_POST
def link_start(request, token):
    link = _link_by_token(token)
    student, pin_row = _link_session(request, link)
    if not student or not pin_row:
        return redirect('assessments:link_entry', token=token)

    open_attempt = _pin_attempt_for(link, student)
    if open_attempt:
        return redirect('assessments:exam_take', attempt_id=open_attempt.pk)
    if not link.is_open:
        messages.error(request, 'This exam is not open right now.')
        return redirect('assessments:link_entry', token=token)
    if pin_row.used_at or pin_row.locked:
        messages.error(request, 'This PIN cannot be used again.')
        return redirect('assessments:link_entry', token=token)

    assignment = link.assignment_for(student)
    if not assignment:
        messages.error(request, 'This exam is not for your class.')
        return redirect('assessments:link_entry', token=token)

    with transaction.atomic():
        now = timezone.now()
        deadline = now + timedelta(minutes=link.duration_minutes)
        if not link.late_join_full_duration:
            deadline = min(deadline, link.closes_at)

        items = list(assignment.paper.items.select_related('question')
                     .order_by('order', 'pk'))
        item_ids = [it.pk for it in items]
        if assignment.shuffle_questions:
            random.shuffle(item_ids)
        option_order = {}
        for it in items:
            q = it.question
            if q.qtype == Question.Type.MCQ and assignment.shuffle_options and q.options:
                idx = list(range(len(q.options)))
                random.shuffle(idx)
                option_order[str(it.pk)] = idx
            elif q.qtype == Question.Type.MATCHING and assignment.shuffle_options and q.pairs:
                idx = list(range(len(q.pairs)))
                random.shuffle(idx)
                option_order[str(it.pk)] = idx

        attempt = ExamAttempt.objects.create(
            school=student.school, assignment=assignment, student=student,
            attempt_no=1, deadline=deadline,
            question_order=item_ids, option_order=option_order,
            start_ip=_client_ip(request), last_ip=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        )
        pin_row.used_at = now
        pin_row.save(update_fields=['used_at'])

    return redirect('assessments:exam_take', attempt_id=attempt.pk)


@require_POST
def exam_work_upload(request, attempt_id):
    """PHOTO_UPLOAD sittings: learner uploads a photo of written work."""
    learner = _learner(request)
    if not learner:
        return JsonResponse({'ok': False, 'error': 'not signed in'}, status=403)
    attempt = get_object_or_404(
        ExamAttempt.objects.select_related('assignment__exam_link'),
        pk=attempt_id, student=learner, school=learner.school,
    )
    if attempt.status != ExamAttempt.Status.IN_PROGRESS or attempt.seconds_left <= 0:
        return JsonResponse({'ok': False, 'error': 'exam closed'}, status=400)
    f = request.FILES.get('work')
    if not f:
        return JsonResponse({'ok': False, 'error': 'no file'}, status=400)
    import os
    ext = os.path.splitext(f.name or '')[1].lower()
    if ext not in ALLOWED_UPLOAD_EXT:
        return JsonResponse({'ok': False, 'error': 'unsupported file type'}, status=400)
    if f.size > 10 * 1024 * 1024:
        return JsonResponse({'ok': False, 'error': 'file too large (max 10 MB)'}, status=400)
    attempt.work_upload = f
    attempt.save(update_fields=['work_upload'])
    return JsonResponse({'ok': True, 'name': f.name})
