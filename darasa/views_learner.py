"""Mwalimu Darasa — learner views (student PIN session).

Darasa Home, My Subjects, Subject Space tabs, unit pages, notes reading +
tracking, live classes + room, tasks/assignments, forum, messages, polls,
ratings, My Week, alerts and Msaada.
"""
from datetime import timedelta

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.models import Mark, Student
from portal.richtext import html_to_text

from . import media
from .access import (
    learner, learner_required, log_access, student_spaces, active_term,
)
from .models import (
    Assignment, ExtensionRequest, ForumPost, ForumThread, Item, Message,
    MessageThread, Note, NoteFile, NoteView, Notice, PersonalBookmark, Poll,
    PollVote, SpaceEnrolment, SpaceRating, SubjectSpace, Submission,
    SubmissionFile, Unit, VcAttendance, VcMaterial, VcParticipantLog,
    VcRecording, VcSession, DarasaSettings, SpaceProgress,
)
from .services import (
    compute_attendance, item_status, missing_students, note_is_updated,
    record_join, record_leave, recompute_progress, release_due,
    space_progress_map, student_alerts, student_join_status,
    submit_submission, unit_counts,
)


def _student(request):
    return learner(request)


def _learner_ctx(request, extra=None):
    """Shared context for every learner page — student, alerts, data saver."""
    student = learner(request)
    school = student.school
    release_due(school)
    saver = request.COOKIES.get('darasa_saver') == '1'
    ctx = {
        'student': student, 'school': school,
        'settings': DarasaSettings.for_school(school),
        'alerts': student_alerts(student, limit=20),
        'saver': saver,
        'media': media.media_status(),
    }
    if extra:
        ctx.update(extra)
    return ctx


def _space_for(student, pk):
    space = get_object_or_404(
        SubjectSpace.objects.select_related(
            'subject', 'stream', 'stream__grade', 'term', 'owner',
            'owner__user', 'school', 'school__branding'),
        pk=pk, school=student.school)
    if not space.is_enrolled(student):
        return None
    return space


# ---------------------------------------------------------------------------
# Darasa Home (VC-47)
# ---------------------------------------------------------------------------
@learner_required
def home(request):
    student = _student(request)
    ctx = _learner_ctx(request)
    now = timezone.now()
    spaces = list(student_spaces(student))

    # My Week — next live class + the week's plan
    week_end = now + timedelta(days=7)
    week_sessions = (VcSession.objects
                     .filter(stream=student.stream,
                             status__in=[VcSession.Status.SCHEDULED,
                                         VcSession.Status.LIVE],
                             start_at__lte=week_end, end_at__gte=now)
                     .select_related('subject', 'host')[:10])
    next_live = next((s for s in week_sessions
                      if s.status == VcSession.Status.LIVE
                      or s.join_opens_at <= now + timedelta(hours=2)), None)

    # Progress rings
    cards = []
    total_pct, n = 0, 0
    for space in spaces:
        prog = space_progress_map(space, student)
        teachers = space.teachers()
        cards.append({
            'space': space, 'pct': prog.pct,
            'teacher': teachers.first()})
        total_pct += prog.pct
        n += 1
    overall = round(total_pct / n) if n else 0

    # Papers Ahead — coming published assessments from the exam engine
    papers = []
    try:
        from assessments.models import PaperAssignment
        papers = list(PaperAssignment.objects.filter(
            stream=student.stream, paper__status='PUBLISHED',
            close_at__gte=now).select_related('paper', 'paper__subject')[:8])
    except Exception:
        pass

    # Tasks — open assignments
    due = []
    for a in (Assignment.objects
              .filter(item__unit__space__in=spaces, status='PUBLISHED',
                      due_at__gte=now - timedelta(days=1))
              .select_related('item', 'item__unit__space')
              .order_by('due_at')[:8]):
        due.append({'a': a, 'due': a.effective_due(student),
                    'submitted': a.submissions.filter(
                        student=student).exclude(
                            status=Submission.Status.DRAFT).exists()})

    ctx.update({
        'week_sessions': week_sessions, 'next_live': next_live,
        'cards': cards, 'overall': overall, 'papers': papers, 'due': due,
        'term': active_term(student.school),
    })
    return render(request, 'darasa/learner/home.html', ctx)


# ---------------------------------------------------------------------------
# My Subjects (VC-48) + revision-space enrol
# ---------------------------------------------------------------------------
@learner_required
def subjects(request):
    student = _student(request)
    ctx = _learner_ctx(request)
    if request.method == 'POST':
        code = (request.POST.get('enrol_code') or '').strip().upper()
        space = SubjectSpace.objects.filter(
            school=student.school, enrol_code=code, is_revision=True).first()
        if space is None:
            messages.error(request, 'No class matches that code — check it with your Mwalimu.')
        else:
            SpaceEnrolment.objects.get_or_create(
                school=student.school, space=space, student=student)
            messages.success(request, f'You joined {space.subject.name}.')
        return redirect('darasa:subjects')
    cards = []
    for space in student_spaces(student):
        prog = space_progress_map(space, student)
        teachers = space.teachers()
        cards.append({'space': space, 'pct': prog.pct,
                      'teacher': teachers.first()})
    ctx['cards'] = cards
    return render(request, 'darasa/learner/subjects.html', ctx)


@learner_required
def class_list(request, pk):
    """Class List button on a subject card (VC-48)."""
    student = _student(request)
    space = _space_for(student, pk)
    if space is None:
        messages.error(request, 'That subject is not yours.')
        return redirect('darasa:subjects')
    ctx = _learner_ctx(request, {
        'space': space,
        'students': space.students().order_by('last_name', 'first_name'),
        'teachers': space.teachers()})
    return render(request, 'darasa/learner/class_list.html', ctx)


# ---------------------------------------------------------------------------
# Subject Space (VC-49 … VC-51): tabs Space · Class · Marks · Skills
# ---------------------------------------------------------------------------
@learner_required
def space(request, pk):
    student = _student(request)
    space = _space_for(student, pk)
    if space is None:
        messages.error(request, 'That subject is not yours.')
        return redirect('darasa:subjects')
    ctx = _learner_ctx(request)
    now = timezone.now()
    tab = request.GET.get('tab', 'space')

    units = list(space.units.filter(
        status=Unit.Status.PUBLISHED).prefetch_related(
            'items', 'items__note', 'items__assignment', 'items__poll'))
    released = [u for u in units if u.is_released(now)]
    for u in released:
        u.item_rows = []
        for i in u.items.all():
            if not i.is_visible(now):
                continue
            note = getattr(i, 'note', None)
            u.item_rows.append({
                'item': i, 'status': item_status(i, student, now),
                'updated': bool(note and note_is_updated(note, student)),
            })
        u.tasks, u.done = unit_counts(u, student)

    prog = space_progress_map(space, student)
    rating_avg, rating_n = SpaceRating.summary(space)
    my_rating = SpaceRating.objects.filter(
        space=space, student=student).first()

    # Marks tab — released marks + status per assignment
    marks_rows = []
    for a in (Assignment.objects
              .filter(item__unit__space=space, status='PUBLISHED')
              .select_related('item')):
        sub = (a.submissions.filter(student=student)
               .exclude(status=Submission.Status.DRAFT)
               .order_by('-attempt_no').first())
        marks_rows.append({
            'a': a, 'sub': sub,
            'score': sub.adjusted_score() if sub and sub.released else None,
            'status': ('Released' if sub and sub.released
                       else 'Submitted' if sub else
                       'Late' if a.effective_due(student) < now else 'Open')})

    skills = None
    if space.skills_tab:
        bands = {'EE': 0, 'ME': 0, 'AE': 0, 'BE': 0}
        for m in Mark.objects.filter(
                school=student.school, student=student,
                subject=space.subject).exclude(score=-1):
            s = float(m.score) / max(1, m.max_score) * 100
            bands['EE' if s >= 80 else 'ME' if s >= 60 else 'AE' if s >= 40 else 'BE'] += 1
        skills = bands

    live = (VcSession.objects
            .filter(stream=student.stream, space=space,
                    status__in=[VcSession.Status.SCHEDULED, VcSession.Status.LIVE])
            .order_by('start_at').first()
            or VcSession.objects.filter(
                stream=student.stream, subject=space.subject,
                status__in=[VcSession.Status.SCHEDULED, VcSession.Status.LIVE],
                start_at__gte=now - timedelta(days=1)).order_by('start_at').first())

    ctx.update({
        'space': space, 'units': released, 'tab': tab, 'prog': prog,
        'rating_avg': rating_avg, 'rating_n': rating_n,
        'rating_min': SpaceRating.RATING_THRESHOLD,
        'my_rating': my_rating.stars if my_rating else 0,
        'marks_rows': marks_rows, 'skills': skills,
        'skills_total': max(1, sum(skills.values())) if skills else 1,
        'notices': space.notices.all()[:10],
        'threads': space.forum_threads.select_related('student', 'user')[:30],
        'live': live, 'teachers': space.teachers(),
        'recordings': VcRecording.objects.filter(
            session__space=space, status=VcRecording.Status.READY,
            published=True)[:10],
    })
    return render(request, 'darasa/learner/space.html', ctx)


# ---------------------------------------------------------------------------
# Unit page (VC-52) + Unit Map drawer (VC-53)
# ---------------------------------------------------------------------------
@learner_required
def unit(request, pk):
    student = _student(request)
    unit = get_object_or_404(
        Unit.objects.select_related('space', 'space__subject', 'space__stream',
                                    'space__school', 'author', 'author__user'),
        pk=pk, school=student.school)
    space = _space_for(student, unit.space_id)
    if space is None or not unit.is_released():
        messages.error(request, 'That unit is not open yet.')
        return redirect('darasa:subjects')
    ctx = _learner_ctx(request)
    now = timezone.now()
    rows = [{'item': i, 'status': item_status(i, student, now)}
            for i in unit.items.select_related(
                'note', 'assignment', 'poll') if i.is_visible(now)]
    tasks, done = unit_counts(unit, student)
    siblings = list(unit.space.units.filter(
        status=Unit.Status.PUBLISHED).order_by('position', 'pk'))
    ctx.update({
        'space': space, 'unit': unit, 'rows': rows,
        'tasks': tasks, 'done': done,
        'unit_map': [(u, u.pk == unit.pk) for u in siblings],
        'goals': unit.i_can_list(),
    })
    return render(request, 'darasa/learner/unit.html', ctx)


# ---------------------------------------------------------------------------
# Notes reading (VC-28 … VC-31)
# ---------------------------------------------------------------------------
@learner_required
def note_read(request, pk):
    student = _student(request)
    note = get_object_or_404(
        Note.objects.select_related('item', 'item__unit',
                                    'item__unit__space',
                                    'item__unit__space__subject'),
        pk=pk, school=student.school)
    space = _space_for(student, note.item.unit.space_id)
    if space is None or not note.is_live():
        messages.error(request, 'Those notes are not available.')
        return redirect('darasa:subjects')
    view, _ = NoteView.objects.get_or_create(
        school=student.school, note=note, student=student,
        defaults={'version_seen': note.current_version})
    updated = note.current_version > view.version_seen
    if updated:
        view.version_seen = note.current_version
    view.last_opened_at = timezone.now()
    view.save(update_fields=['version_seen', 'last_opened_at'])

    latest_change = note.versions.order_by('-version_no').first()
    ctx = _learner_ctx(request, {
        'note': note, 'space': space, 'view': view, 'updated': updated,
        'latest_change': latest_change,
        'old_versions': note.versions.order_by('-version_no')[:10],
        'bookmark': PersonalBookmark.objects.filter(
            note=note, student=student).first(),
        'text_only': request.GET.get('text') == '1',
        'body_text': html_to_text(note.body) if request.GET.get('text') == '1' else '',
    })
    return render(request, 'darasa/learner/note_read.html', ctx)


@require_POST
@learner_required
def note_track(request, pk):
    """Percent-read + mark done pings (VC-30)."""
    student = _student(request)
    note = get_object_or_404(Note, pk=pk, school=student.school)
    view, _ = NoteView.objects.get_or_create(
        school=student.school, note=note, student=student,
        defaults={'version_seen': note.current_version})
    try:
        view.percent_read = max(view.percent_read,
                                min(100, int(request.POST.get('percent', 0))))
    except ValueError:
        pass
    if request.POST.get('done') == '1':
        view.marked_done = True
        view.version_seen = note.current_version
    view.last_opened_at = timezone.now()
    view.save()
    if request.POST.get('done') == '1':
        # The "I've finished" button is a normal form post — send the learner
        # back to the notes page; raw JSON only makes sense for scroll pings.
        return redirect('darasa:note_read', pk=pk)
    return JsonResponse({'ok': True})


@require_POST
@learner_required
def note_bookmark(request, pk):
    student = _student(request)
    note = get_object_or_404(Note, pk=pk, school=student.school)
    text = (request.POST.get('text') or '').strip()[:255]
    PersonalBookmark.objects.update_or_create(
        school=student.school, note=note, student=student,
        defaults={'text': text})
    messages.success(request, 'Saved to your private notes.')
    return redirect('darasa:note_read', pk=pk)


@learner_required
def note_version_view(request, pk, v):
    """Learner reads an earlier version (VC-28)."""
    student = _student(request)
    note = get_object_or_404(Note, pk=pk, school=student.school)
    if _space_for(student, note.item.unit.space_id) is None:
        return redirect('darasa:subjects')
    version = get_object_or_404(note.versions, version_no=v)
    ctx = _learner_ctx(request, {
        'note': note, 'version': version, 'old': True,
        'space': _space_for(student, note.item.unit.space_id)})
    return render(request, 'darasa/learner/note_version.html', ctx)


@learner_required
def note_file_download(request, fid):
    from django.http import FileResponse
    from .models import NoteFile
    student = _student(request)
    f = get_object_or_404(NoteFile.objects.select_related(
        'note', 'note__item__unit__space'), pk=fid,
        school=student.school)
    if _space_for(student, f.note.item.unit.space_id) is None:
        return redirect('darasa:subjects')
    allow = f.allow_download if f.allow_download is not None else f.note.allow_download
    if not allow:
        messages.error(request, 'Your Mwalimu made this file view-only.')
        return redirect('darasa:note_read', pk=f.note_id)
    return FileResponse(f.file.open('rb'), as_attachment=True,
                        filename=f.filename())


# ---------------------------------------------------------------------------
# Live classes + room (VC-05 … VC-08)
# ---------------------------------------------------------------------------
@learner_required
def live(request):
    student = _student(request)
    ctx = _learner_ctx(request)
    now = timezone.now()
    sessions = (VcSession.objects
                .filter(stream=student.stream)
                .exclude(status=VcSession.Status.DRAFT)
                .filter(Q(start_at__date__gte=now.date() - timedelta(days=14)))
                .select_related('subject', 'host', 'room')
                .order_by('start_at'))
    rows = []
    for s in sessions:
        allowed, reason = student_join_status(s, student)
        rows.append({'s': s, 'allowed': allowed, 'reason': reason,
                     'attendance': s.attendance.filter(
                         student=student).first()})
    ctx['rows'] = rows
    ctx['recordings'] = (VcRecording.objects
                         .filter(session__stream=student.stream,
                                 status=VcRecording.Status.READY,
                                 published=True)
                         .select_related('session', 'session__subject')[:20])
    return render(request, 'darasa/learner/live.html', ctx)


@learner_required
def session_join(request, pk):
    """Device-test page before joining (VC-08) then POST enters the room."""
    student = _student(request)
    session = get_object_or_404(
        VcSession.objects.select_related('stream', 'subject', 'host'),
        pk=pk, school=student.school)
    allowed, reason = student_join_status(session, student)
    if not allowed:
        messages.error(request, reason)
        return redirect('darasa:live')
    if request.method == 'POST':
        request.session['darasa_audio_only'] = request.POST.get('audio_only') == '1'
        return redirect('darasa:learner_room', pk=pk)
    ctx = _learner_ctx(request, {'s': session})
    return render(request, 'darasa/learner/join.html', ctx)


@learner_required
def room(request, pk):
    """The built-in room — LiveKit client when media is configured,
    otherwise the 'media pending' waiting screen (VC-07, VC-08)."""
    student = _student(request)
    session = get_object_or_404(
        VcSession.objects.select_related('stream', 'subject', 'host', 'room'),
        pk=pk, school=student.school)
    allowed, reason = student_join_status(session, student)
    if not allowed:
        messages.error(request, reason)
        return redirect('darasa:live')

    # Close previous open join rows for this student+session (re-join)
    open_row = session.participant_logs.filter(
        student=student, left_at__isnull=True).first()
    if open_row is None or request.GET.get('rejoin') == '1':
        name = f'{student.first_name} {student.last_name}'.strip()
        from .views import _issue_join  # shared token issuance
        join = _issue_join(request, session, student=student, name=name,
                           role='STUDENT')
    else:
        join = {'token': None, 'identity': f's{student.pk}',
                'jti': open_row.token_jti, 'ws_url': media.ws_url(),
                'configured': media.media_configured(),
                'role': 'STUDENT',
                'name': f'{student.first_name} {student.last_name}'}

    ctx = _learner_ctx(request, {
        's': session, 'room_obj': getattr(session, 'room', None),
        'join': join,
        'materials': session.materials.all(),
        'assessment_links': session.assessment_links.select_related('exam_link'),
        'chat_logs': session.chat_logs.all()[:100],
        'room': getattr(session, 'room', None),
    })
    return render(request, 'darasa/learner/room.html', ctx)


@require_POST
@learner_required
def room_leave(request, pk):
    student = _student(request)
    session = get_object_or_404(VcSession, pk=pk, school=student.school)
    for row in session.participant_logs.filter(
            student=student, left_at__isnull=True):
        record_leave(row)
    return redirect('darasa:live')


@require_POST
@learner_required
def room_chat(request, pk):
    """Fallback chat post when the media data-channel is unavailable —
    every message is logged for safeguarding (§14)."""
    student = _student(request)
    session = get_object_or_404(VcSession, pk=pk, school=student.school)
    room_obj = getattr(session, 'room', None)
    if room_obj and room_obj.chat_off:
        return JsonResponse({'ok': False, 'error': 'Chat is off.'}, status=403)
    allowed, _ = student_join_status(session, student)
    if not allowed:
        return JsonResponse({'ok': False, 'error': 'Not in room.'}, status=403)
    body = (request.POST.get('body') or '').strip()[:500]
    if body:
        from .models import VcChatLog
        VcChatLog.objects.create(
            school=student.school, session=session, student=student,
            name=f'{student.first_name} {student.last_name}', message=body)
        log_access(student.school, 'CHAT', session=session, student=student,
                   detail=body[:80])
    return JsonResponse({'ok': True})


@learner_required
def recording_watch(request, rid):
    student = _student(request)
    rec = get_object_or_404(
        VcRecording.objects.select_related('session', 'session__stream',
                                           'session__subject'),
        pk=rid, school=student.school,
        status=VcRecording.Status.READY, published=True)
    if rec.session.stream_id != student.stream_id:
        messages.error(request, 'That recording is for another class.')
        return redirect('darasa:live')
    if rec.expired:
        messages.error(request, 'That recording has expired under the school retention rule.')
        return redirect('darasa:live')
    ctx = _learner_ctx(request, {'rec': rec})
    return render(request, 'darasa/learner/watch.html', ctx)


# ---------------------------------------------------------------------------
# Tasks — assignments (VC-34 … VC-41, learner side)
# ---------------------------------------------------------------------------
@learner_required
def tasks(request):
    student = _student(request)
    ctx = _learner_ctx(request)
    rows = []
    now = timezone.now()
    for a in (Assignment.objects
              .filter(item__unit__space__in=student_spaces(student),
                      status='PUBLISHED')
              .select_related('item', 'item__unit', 'item__unit__space',
                              'item__unit__space__subject')
              .order_by('due_at')):
        subs = list(a.submissions.filter(student=student).order_by('attempt_no'))
        latest = subs[-1] if subs else None
        rows.append({
            'a': a, 'sub': latest, 'due': a.effective_due(student),
            'late': bool(a.effective_due(student) and a.effective_due(student) < now
                         and not (latest and latest.status != Submission.Status.DRAFT)),
        })
    ctx['rows'] = rows
    return render(request, 'darasa/learner/tasks.html', ctx)


@learner_required
def assignment_detail(request, pk):
    student = _student(request)
    a = get_object_or_404(
        Assignment.objects.select_related('item', 'item__unit',
                                          'item__unit__space',
                                          'item__unit__space__subject'),
        pk=pk, school=student.school)
    if _space_for(student, a.item.unit.space_id) is None:
        messages.error(request, 'That task is not yours.')
        return redirect('darasa:tasks')

    attempts = list(a.submissions.filter(student=student).order_by('attempt_no'))
    latest = attempts[-1] if attempts else None
    draft = next((s for s in attempts if s.status == Submission.Status.DRAFT), None)
    allowed, reason = a.accepts_submission(student)
    extension = a.extension_requests.filter(student=student).order_by(
        '-created_at').first()

    ctx = _learner_ctx(request, {
        'a': a, 'attempts': attempts, 'latest': latest, 'draft': draft,
        'allowed': allowed, 'reason': reason, 'extension': extension,
        'due': a.effective_due(student), 'now': timezone.now(),
        'space': _space_for(student, a.item.unit.space_id),
        'resubmit_open': bool(a.resubmit_until and a.resubmit_until > timezone.now()),
        'settings': DarasaSettings.for_school(student.school),
    })
    return render(request, 'darasa/learner/assignment.html', ctx)


@require_POST
@learner_required
def submission_save(request, pk):
    """Save draft or submit — upload and/or typed (VC-34 … VC-36)."""
    student = _student(request)
    a = get_object_or_404(
        Assignment.objects.select_related('item', 'item__unit__space'),
        pk=pk, school=student.school)
    if _space_for(student, a.item.unit.space_id) is None:
        return redirect('darasa:tasks')
    allowed, reason = a.accepts_submission(student)
    if not allowed:
        messages.error(request, reason)
        return redirect('darasa:assignment', pk=pk)

    settings = DarasaSettings.for_school(student.school)
    last_attempt = a.submissions.filter(student=student).order_by(
        '-attempt_no').first()
    draft = a.submissions.filter(
        student=student, status=Submission.Status.DRAFT).first()

    if draft is None:
        if last_attempt and not (a.resubmit_until and
                                 a.resubmit_until > timezone.now()):
            messages.error(request, 'This task allows one submission only.')
            return redirect('darasa:assignment', pk=pk)
        draft = Submission.objects.create(
            school=student.school, assignment=a, student=student,
            attempt_no=(last_attempt.attempt_no + 1 if last_attempt else 1),
            status=Submission.Status.DRAFT)

    if a.atype in (Assignment.Kind.TYPED, Assignment.Kind.GROUP) or request.POST.get('text_answer'):
        draft.text_answer = request.POST.get('text_answer', draft.text_answer)
    draft.group_label = (request.POST.get('group_label') or draft.group_label)[:60]
    draft.save()

    for f in request.FILES.getlist('files'):
        if f.size > settings.submission_file_limit_mb * 1024 * 1024:
            messages.warning(request, f'"{f.name}" skipped — over {settings.submission_file_limit_mb} MB.')
            continue
        SubmissionFile.objects.create(
            school=student.school, submission=draft, file=f, title=f.name)

    if request.POST.get('submit') == '1':
        if a.atype in (Assignment.Kind.UPLOAD, Assignment.Kind.GROUP) \
                and not draft.files.exists() and not draft.text_answer.strip():
            messages.error(request, 'Attach your work or type an answer before submitting.')
            return redirect('darasa:assignment', pk=pk)
        submit_submission(draft)
        messages.success(
            request, f'Submitted — receipt {draft.receipt_no}. Keep it safe.')
    else:
        messages.success(request, 'Draft saved — come back and submit before the due date.')
    return redirect('darasa:assignment', pk=pk)


@require_POST
@learner_required
def submission_file_delete(request, pk, fid):
    student = _student(request)
    SubmissionFile.objects.filter(
        pk=fid, submission__student=student,
        submission__status=Submission.Status.DRAFT).delete()
    messages.success(request, 'File removed from your draft.')
    return redirect('darasa:assignment', pk=pk)


@require_POST
@learner_required
def extension_request(request, pk):
    """Ask for more time with a reason (VC-37)."""
    student = _student(request)
    a = get_object_or_404(Assignment, pk=pk, school=student.school)
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'Give your Mwalimu a reason.')
        return redirect('darasa:assignment', pk=pk)
    pending = a.extension_requests.filter(
        student=student, status=ExtensionRequest.Status.PENDING)
    if pending.exists():
        messages.info(request, 'You already have a request waiting.')
        return redirect('darasa:assignment', pk=pk)
    ExtensionRequest.objects.create(
        school=student.school, assignment=a, student=student, reason=reason,
        new_due_at=None)
    messages.success(request, 'Extension requested — your Mwalimu will decide.')
    return redirect('darasa:assignment', pk=pk)


# ---------------------------------------------------------------------------
# Ask Mwalimu board + messages (VC-42)
# ---------------------------------------------------------------------------
@learner_required
def forum(request, pk):
    student = _student(request)
    space = _space_for(student, pk)
    if space is None:
        return redirect('darasa:subjects')
    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()[:180]
        body = (request.POST.get('body') or '').strip()
        if title and body:
            ForumThread.objects.create(
                school=student.school, space=space, student=student,
                title=title, body=body)
            messages.success(request, 'Question posted to Ask Mwalimu.')
        return redirect('darasa:forum', pk=pk)
    ctx = _learner_ctx(request, {
        'space': space,
        'threads': space.forum_threads.select_related('student', 'user')})
    return render(request, 'darasa/learner/forum.html', ctx)


@learner_required
def forum_thread(request, pk):
    student = _student(request)
    thread = get_object_or_404(
        ForumThread.objects.select_related('space', 'space__subject'),
        pk=pk, school=student.school)
    if _space_for(student, thread.space_id) is None:
        return redirect('darasa:subjects')
    if request.method == 'POST' and not thread.closed:
        body = (request.POST.get('body') or '').strip()
        if body:
            ForumPost.objects.create(
                school=student.school, thread=thread,
                student=student, body=body)
        return redirect('darasa:learner_thread', pk=pk)
    ctx = _learner_ctx(request, {
        'thread': thread, 'posts': thread.posts.select_related('user', 'student')})
    return render(request, 'darasa/learner/thread.html', ctx)


@learner_required
def space_messages(request, pk):
    """Student ↔ teacher private channel inside the Subject Space (VC-42)."""
    student = _student(request)
    space = _space_for(student, pk)
    if space is None:
        return redirect('darasa:subjects')
    thread, _ = MessageThread.objects.get_or_create(
        school=student.school, space=space, student=student)
    if request.method == 'POST':
        body = (request.POST.get('body') or '').strip()
        if body:
            Message.objects.create(
                school=student.school, thread=thread,
                student=student, body=body)
        return redirect('darasa:space_messages', pk=pk)
    thread.messages.filter(user__isnull=False).update(read_at=timezone.now())
    ctx = _learner_ctx(request, {
        'space': space, 'thread': thread,
        'msgs': thread.messages.select_related('user')})
    return render(request, 'darasa/learner/messages.html', ctx)


# ---------------------------------------------------------------------------
# Poll vote + rating (VC-50)
# ---------------------------------------------------------------------------
@require_POST
@learner_required
def poll_vote(request, pk):
    student = _student(request)
    poll = get_object_or_404(Poll.objects.select_related('item__unit'),
                             pk=pk, school=student.school)
    if _space_for(student, poll.item.unit.space_id) is None or not poll.is_open():
        messages.error(request, 'That poll is closed.')
        return redirect('darasa:subjects')
    try:
        idx = int(request.POST.get('option'))
        if not (0 <= idx < len(poll.options)):
            raise ValueError
    except (TypeError, ValueError):
        messages.error(request, 'Pick an option first.')
        return redirect('darasa:unit', pk=poll.item.unit_id)
    PollVote.objects.update_or_create(
        school=student.school, poll=poll, student=student,
        defaults={'option_index': idx})
    messages.success(request, 'Vote counted — asante!')
    return redirect('darasa:unit', pk=poll.item.unit_id)


@require_POST
@learner_required
def rate_space(request, pk):
    student = _student(request)
    space = _space_for(student, pk)
    if space is None:
        return redirect('darasa:subjects')
    try:
        stars = min(5, max(1, int(request.POST.get('stars', 0))))
    except ValueError:
        return redirect('darasa:space', pk=pk)
    SpaceRating.objects.update_or_create(
        school=student.school, space=space, student=student,
        defaults={'stars': stars})
    messages.success(request, 'Asante — your rating is anonymous.')
    return redirect('darasa:space', pk=pk)


# ---------------------------------------------------------------------------
# My Week, calendar, alerts, Msaada (VC-46 … VC-59)
# ---------------------------------------------------------------------------
@learner_required
def week(request):
    student = _student(request)
    ctx = _learner_ctx(request)
    now = timezone.now()
    days = []
    for i in range(7):
        day = (now + timedelta(days=i)).date()
        sessions = list(VcSession.objects.filter(
            stream=student.stream, start_at__date=day,
            status__in=[VcSession.Status.SCHEDULED, VcSession.Status.LIVE,
                        VcSession.Status.ENDED]).select_related('subject'))
        due = list(Assignment.objects.filter(
            item__unit__space__in=student_spaces(student),
            status='PUBLISHED', due_at__date=day).select_related('item'))
        days.append({'date': day, 'sessions': sessions, 'due': due})
    ctx['days'] = days
    return render(request, 'darasa/learner/week.html', ctx)


@learner_required
def alerts(request):
    student = _student(request)
    request.session['darasa_bell_seen'] = timezone.now().isoformat()
    ctx = _learner_ctx(request)
    return render(request, 'darasa/learner/alerts.html', ctx)


@learner_required
def msaada(request):
    ctx = _learner_ctx(request)
    return render(request, 'darasa/learner/msaada.html', ctx)


@learner_required
def saver_toggle(request):
    """Data saver on/off — stored in a cookie (VC-57)."""
    resp = redirect(request.GET.get('next') or 'darasa:learner_home')
    current = request.COOKIES.get('darasa_saver') == '1'
    resp.set_cookie('darasa_saver', '0' if current else '1', max_age=365 * 86400)
    return resp


# needed for the Q import used in live()
from django.db.models import Q  # noqa: E402
