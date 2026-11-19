"""Mwalimu Darasa — staff views (admin / teacher).

Sessions, rooms, attendance, recordings, reports, settings and the access
log. Subject Space content management lives in views_space.py; the learner
side is in views_learner.py; parent/secretary in views_public.py.
"""
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    AcademicTerm, Student, Subject, SubjectAssignment, TeacherProfile, User,
)

from . import media
from .access import (
    admin_required, can_host_session, can_manage_space, darasa_required,
    learner, log_access, module_available, staff_required,
    teacher_profile, teacher_streams, teacher_subjects,
)
from .models import (
    AssessmentLink, Assignment, DarasaSettings, Item, Note, NoteFile,
    NoteVersion, Notice, SpaceProgress, SubjectSpace, Submission, Unit,
    VcAccessLog, VcAttendance, VcJoinToken, VcMaterial, VcParticipantLog,
    VcRecording, VcRoom, VcSession, VcChatLog,
)
from .services import (
    cancel_session, close_open_join_rows, compute_attendance,
    ensure_spaces, finalize_attendance, notify_session, publish_session,
    record_join, record_leave, release_due, session_conflicts,
)


def _teacher(request):
    return getattr(request.user, 'teacher_profile', None)


def _is_admin(request):
    return request.darasa_kind == 'ADMIN'


def home(request):
    """Entry point — routes each actor to their home."""
    from .access import actor_kind, actor_school, module_available
    kind = actor_kind(request)
    school = actor_school(request)
    if kind == 'STUDENT':
        return redirect('darasa:learner_home')
    if kind in ('ADMIN', 'TEACHER'):
        if module_available(school):
            return redirect('darasa:dashboard')
        from .access import module_denied_response
        return module_denied_response(request, school)
    if kind == 'PARENT':
        return redirect('darasa:parent_home')
    if kind == 'SECRETARY':
        return redirect('darasa:schedule')
    if learner(request):
        return redirect('darasa:learner_home')
    return redirect('portal:login')


# ---------------------------------------------------------------------------
# Dashboard (teacher sees own sessions/spaces; admin sees all)
# ---------------------------------------------------------------------------
@staff_required
def dashboard(request):
    school = request.darasa_school
    teacher = _teacher(request)
    admin = _is_admin(request)
    now = timezone.now()
    release_due(school, now)
    ensure_spaces(school)

    sessions = VcSession.objects.filter(school=school)
    if not admin and teacher:
        sessions = sessions.filter(Q(host=teacher) | Q(cohost=teacher))
    today = sessions.filter(
        start_at__date=now.date(),
        status__in=[VcSession.Status.SCHEDULED, VcSession.Status.LIVE,
                    VcSession.Status.ENDED])
    upcoming = sessions.filter(
        start_at__gt=now, status=VcSession.Status.SCHEDULED)[:8]

    spaces = SubjectSpace.objects.filter(school=school)
    if not admin and teacher:
        space_ids = set(spaces.filter(owner=teacher).values_list('pk', flat=True))
        space_ids |= set(SubjectAssignment.objects.filter(
            school=school, teacher=teacher,
        ).values_list('stream_id', 'subject_id'))
        space_ids = {
            s.pk for s in spaces
            if s.owner_id == teacher.pk or (s.stream_id, s.subject_id) in space_ids}
        spaces = spaces.filter(pk__in=space_ids)

    to_mark = Submission.objects.filter(
        school=school, status__in=[Submission.Status.SUBMITTED,
                                   Submission.Status.LATE],
        assignment__item__unit__space__in=spaces).count()
    at_risk = SpaceProgress.objects.filter(
        school=school, at_risk=True, space__in=spaces).count()

    return render(request, 'darasa/staff/dashboard.html', {
        'today': today, 'upcoming': upcoming, 'spaces': spaces[:12],
        'to_mark': to_mark, 'at_risk': at_risk,
        'media': media.media_status(), 'admin': admin, 'teacher': teacher,
        'settings': DarasaSettings.for_school(school),
    })


# ---------------------------------------------------------------------------
# Sessions (VC-02, VC-03, VC-44)
# ---------------------------------------------------------------------------
@staff_required
def session_list(request):
    school = request.darasa_school
    teacher = _teacher(request)
    qs = VcSession.objects.filter(school=school)
    if not _is_admin(request) and teacher:
        qs = qs.filter(Q(host=teacher) | Q(cohost=teacher) | Q(stream__subject_assignments__teacher=teacher)).distinct()
    view = request.GET.get('view', 'upcoming')
    now = timezone.now()
    if request.GET.get('date'):
        qs = qs.filter(start_at__date=request.GET['date'])
    elif view == 'upcoming':
        qs = qs.filter(start_at__gte=now - timedelta(days=1)).exclude(
            status=VcSession.Status.CANCELLED)
    elif view == 'past':
        qs = qs.filter(start_at__lt=now - timedelta(days=1))
    if request.GET.get('stream'):
        qs = qs.filter(stream_id=request.GET['stream'])
    if request.GET.get('status'):
        qs = qs.filter(status=request.GET['status'])
    return render(request, 'darasa/staff/sessions.html', {
        'sessions': qs.select_related('stream', 'subject', 'host')[:300],
        'view': view,
        'streams': teacher_streams(school, teacher, request.user),
        'status_choices': VcSession.Status.choices,
        'params': request.GET,
    })


def _session_form_context(request, session=None):
    school = request.darasa_school
    teacher = _teacher(request)
    return {
        'session': session,
        'streams': teacher_streams(school, teacher, request.user),
        'teachers': TeacherProfile.objects.filter(
            school=school).select_related('user'),
        'spaces': SubjectSpace.objects.filter(
            school=school).select_related('subject', 'stream', 'term'),
        'mode_choices': VcSession.Mode.choices,
        'repeat_choices': VcSession.Repeat.choices,
    }


def _parse_session_form(request):
    """Read the session form; returns (data, errors)."""
    data = {
        'title': (request.POST.get('title') or '').strip(),
        'stream_id': request.POST.get('stream'),
        'subject_id': request.POST.get('subject') or None,
        'host_id': request.POST.get('host'),
        'cohost_id': request.POST.get('cohost') or None,
        'space_id': request.POST.get('space') or None,
        'mode': request.POST.get('mode', VcSession.Mode.ONLINE),
        'repeat': request.POST.get('repeat', VcSession.Repeat.NONE),
        'repeat_until': request.POST.get('repeat_until') or None,
        'description': (request.POST.get('description') or '').strip(),
    }
    errors = []
    try:
        naive = timezone.datetime.fromisoformat(request.POST.get('start_at', ''))
        data['start_at'] = timezone.make_aware(naive) if timezone.is_naive(naive) else naive
    except (ValueError, TypeError):
        errors.append('Start date/time is required.')
    duration = request.POST.get('duration_minutes', '')
    try:
        data['duration'] = max(5, int(duration))
    except (ValueError, TypeError):
        errors.append('Duration (minutes) is required.')
    if not data['title']:
        errors.append('Title is required.')
    if not errors:
        data['end_at'] = data['start_at'] + timedelta(minutes=data['duration'])
    return data, errors


def _session_editable(request, session):
    teacher = _teacher(request)
    return (_is_admin(request)
            or (teacher and (session.host_id == teacher.pk
                             or can_manage_space(request.user, teacher,
                                                 session.space) if session.space_id
                             else session.host_id == teacher.pk)))


@staff_required
def session_new(request):
    school = request.darasa_school
    teacher = _teacher(request)
    ctx = _session_form_context(request)
    if request.method == 'POST':
        data, errors = _parse_session_form(request)
        stream = ctx['streams'].filter(pk=data['stream_id']).first()
        if stream is None:
            errors.append('Choose one of your class groups.')
        host = None
        if _is_admin(request) and data['host_id']:
            host = TeacherProfile.objects.filter(
                school=school, pk=data['host_id']).first()
        else:
            host = teacher
        if host is None:
            errors.append('A host teacher is required.')
        subject = None
        if data['subject_id'] and stream:
            subject = teacher_subjects(
                school, teacher, stream, request.user).filter(
                    pk=data['subject_id']).first()
            if subject is None:
                errors.append('That subject is not assigned to you for this class.')
        space = None
        if data['space_id']:
            space = SubjectSpace.objects.filter(
                school=school, pk=data['space_id']).first()
        clashes = []
        if not errors:
            clashes = list(session_conflicts(
                school, stream=stream, host=host,
                start_at=data['start_at'], end_at=data['end_at']))
            if clashes and request.POST.get('confirm') != '1':
                ctx.update({'data': data, 'clashes': clashes, 'errors': errors})
                return render(request, 'darasa/staff/session_form.html', ctx)
        if not errors:
            with transaction_sessions() as created:
                base = VcSession.objects.create(
                    school=school, stream=stream, subject=subject, host=host,
                    cohost_id=data['cohost_id'], space=space,
                    title=data['title'], description=data['description'],
                    start_at=data['start_at'], end_at=data['end_at'],
                    mode=data['mode'], repeat_rule=data['repeat'],
                    repeat_until=data['repeat_until'], created_by=request.user,
                    status=VcSession.Status.DRAFT)
                created.append(base)
                if (data['repeat'] == VcSession.Repeat.WEEKLY
                        and data['repeat_until']):
                    day = timedelta(days=7)
                    start, end = data['start_at'] + day, data['end_at'] + day
                    until = timezone.datetime.combine(
                        data['repeat_until'], timezone.datetime.min.time(),
                        tzinfo=timezone.get_current_timezone())
                    while start <= until:
                        if not session_conflicts(
                                school, stream=stream, host=host,
                                start_at=start, end_at=end).exists():
                            created.append(VcSession.objects.create(
                                school=school, stream=stream, subject=subject,
                                host=host, cohost_id=data['cohost_id'],
                                space=space, title=data['title'],
                                description=data['description'],
                                start_at=start, end_at=end, mode=data['mode'],
                                repeat_rule=data['repeat'],
                                repeat_until=data['repeat_until'],
                                series_id=base.series_id,
                                created_by=request.user,
                                status=VcSession.Status.DRAFT))
                        start += day
                        end += day
            publish = request.POST.get('publish') == '1'
            for sess in created:
                if publish:
                    publish_session(sess, actor=request.user)
            log_activity(
                request,
                f'Created {len(created)} Darasa session(s): {data["title"]}',
                category='CREATE')
            messages.success(
                request,
                f'{len(created)} session(s) saved'
                + (' and published.' if publish else ' as drafts.'))
            return redirect('darasa:session_detail', pk=created[0].pk)
        ctx.update({'data': data, 'errors': errors})
        return render(request, 'darasa/staff/session_form.html', ctx)
    return render(request, 'darasa/staff/session_form.html', ctx)


class transaction_sessions:
    """Tiny helper: collect created sessions inside an atomic block."""
    def __init__(self):
        self.items = []

    def __enter__(self):
        from django.db import transaction
        self._ctx = transaction.atomic()
        self._ctx.__enter__()
        return self.items

    def __exit__(self, *exc):
        return self._ctx.__exit__(*exc)


@staff_required
def session_start_now(request):
    """"Start now" instant class — creates a session beginning immediately
    and opens the room (VC feature set: instant class)."""
    school = request.darasa_school
    teacher = _teacher(request)
    if request.method == 'POST':
        stream = teacher_streams(school, teacher, request.user).filter(
            pk=request.POST.get('stream')).first()
        if stream is None:
            messages.error(request, 'Choose one of your class groups.')
            return redirect('darasa:dashboard')
        subject = teacher_subjects(school, teacher, stream, request.user).filter(
            pk=request.POST.get('subject')).first() if request.POST.get('subject') else None
        now = timezone.now()
        settings = DarasaSettings.for_school(school)
        host = teacher if request.user.role != 'ADMIN' or not request.POST.get('host') else get_object_or_404(TeacherProfile, pk=request.POST['host'], school=school)
        if host is None:
            messages.error(request, 'Only teachers can start a class.')
            return redirect('darasa:dashboard')
        session = VcSession.objects.create(
            school=school, stream=stream, subject=subject, host=host,
            title=request.POST.get('title') or f'Live class · {stream}',
            start_at=now, end_at=now + timedelta(
                minutes=settings.max_session_minutes),
            status=VcSession.Status.SCHEDULED, created_by=request.user,
            mode=VcSession.Mode.ONLINE)
        publish_session(session, actor=request.user)
        _open_room(request, session)
        return redirect('darasa:room', pk=session.pk)
    return render(request, 'darasa/staff/start_now.html',
                  _session_form_context(request))


@staff_required
def session_detail(request, pk):
    session = get_object_or_404(
        VcSession.objects.select_related('stream', 'subject', 'host', 'space'),
        pk=pk, school=request.darasa_school)
    teacher = _teacher(request)
    editable = _session_editable(request, session)
    can_host = can_host_session(request.user, teacher, session)
    attendance = list(session.attendance.select_related('student'))
    materials = session.materials.all()
    participants = session.participant_logs.all()
    exam_links = _exam_links_for(request.darasa_school, session.stream)
    link_spaces = (SubjectSpace.objects
                   .filter(school=request.darasa_school)
                   .prefetch_related('units')
                   .select_related('subject', 'stream'))
    if not _is_admin(request) and teacher:
        taught = set(SubjectAssignment.objects.filter(
            school=request.darasa_school, teacher=teacher,
        ).values_list('stream_id', 'subject_id'))
        link_spaces = [sp for sp in link_spaces
                       if sp.owner_id == teacher.pk
                       or (sp.stream_id, sp.subject_id) in taught]
    return render(request, 'darasa/staff/session_detail.html', {
        's': session, 'editable': editable, 'can_host': can_host,
        'attendance': attendance, 'materials': materials,
        'participants': participants, 'room': getattr(session, 'room', None),
        'recording': getattr(session, 'recording', None),
        'assessment_links': session.assessment_links.select_related('exam_link'),
        'exam_links': exam_links, 'link_spaces': link_spaces,
        'can_record': DarasaSettings.for_school(
            request.darasa_school).recording_allowed,
    })


def _exam_links_for(school, stream):
    """Exam links usable as a session assessment link (VC-12)."""
    try:
        from assessments.models import ExamLink
        return ExamLink.objects.filter(
            school=school,
            assignments__stream=stream).distinct()[:50]
    except Exception:
        return []


@staff_required
def session_edit(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'You can only edit your own sessions.')
        return redirect('darasa:session_detail', pk=pk)
    if session.status in (VcSession.Status.ENDED, VcSession.Status.CANCELLED):
        messages.error(request, 'Ended and cancelled sessions cannot be edited.')
        return redirect('darasa:session_detail', pk=pk)
    ctx = _session_form_context(request, session)
    if request.method == 'POST':
        data, errors = _parse_session_form(request)
        stream = ctx['streams'].filter(pk=data['stream_id']).first() or session.stream
        clashes = session_conflicts(
            request.darasa_school, stream=stream, host=session.host,
            start_at=data.get('start_at', session.start_at),
            end_at=data.get('end_at', session.end_at),
            exclude_pk=session.pk)
        if clashes and request.POST.get('confirm') != '1':
            ctx.update({'data': data, 'clashes': list(clashes), 'errors': errors})
            return render(request, 'darasa/staff/session_form.html', ctx)
        if not errors:
            moved = (session.start_at != data['start_at']
                     or session.end_at != data['end_at'])
            session.title = data['title']
            session.stream = stream
            session.subject_id = data['subject_id'] or session.subject_id
            session.start_at = data['start_at']
            session.end_at = data['end_at']
            session.mode = data['mode']
            session.description = data['description']
            if _is_admin(request) and data['host_id']:
                session.host_id = data['host_id']
            session.cohost_id = data['cohost_id']
            if data['space_id']:
                session.space_id = data['space_id']
            session.save()
            if moved and session.status == VcSession.Status.SCHEDULED:
                notify_session(session, 'rescheduled', actor=request.user)
            messages.success(request, 'Session updated.')
            return redirect('darasa:session_detail', pk=pk)
        ctx.update({'data': data, 'errors': errors})
    return render(request, 'darasa/staff/session_form.html', ctx)


@require_POST
@staff_required
def session_cancel(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'You can only cancel your own sessions.')
        return redirect('darasa:session_detail', pk=pk)
    cancel_session(session, actor=request.user,
                   reason=(request.POST.get('reason') or '').strip())
    if request.POST.get('series') == '1':
        for s in VcSession.objects.filter(
                school=request.darasa_school, series_id=session.series_id,
                status=VcSession.Status.SCHEDULED,
                start_at__gt=session.start_at):
            cancel_session(s, actor=request.user, reason=session.cancel_reason)
        messages.success(request, 'This and all later sessions in the series were cancelled.')
    else:
        messages.success(request, 'Session cancelled — learners and parents notified.')
    return redirect('darasa:session_detail', pk=pk)


@require_POST
@staff_required
def session_publish(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
    elif session.status != VcSession.Status.DRAFT:
        messages.error(request, 'Only drafts can be published.')
    else:
        publish_session(session, actor=request.user)
        messages.success(request, 'Session published — class notified.')
    return redirect('darasa:session_detail', pk=pk)


# ---------------------------------------------------------------------------
# Room (VC-05 … VC-08): start, join, actions, end
# ---------------------------------------------------------------------------
def _open_room(request, session):
    """Host pressed Start — room opens, session goes LIVE."""
    if session.status == VcSession.Status.DRAFT:
        publish_session(session, actor=request.user)
    session.status = VcSession.Status.LIVE
    session.save(update_fields=['status', 'updated_at'])
    settings = DarasaSettings.for_school(session.school)
    room, _ = VcRoom.objects.get_or_create(
        school=session.school, session=session)
    if media.media_configured():
        media.create_room(room.room_name(),
                          max_participants=settings.max_participants)
    room.save()
    log_access(session.school, 'ROOM_OPEN', session=session,
               user=request.user, name=request.user.get_full_name())
    return room


def _issue_join(request, session, *, user=None, student=None, name='', role='STUDENT'):
    """Create the join token + participant log and return join context."""
    jt = VcJoinToken.objects.create(
        school=session.school, session=session, user=user, student=student,
        expires_at=timezone.now() + timedelta(hours=3))
    record_join(session, user=user, student=student, name=name, role=role,
                jti=jt.jti,
                device=(request.META.get('HTTP_USER_AGENT') or '')[:200])
    identity = (f'u{user.pk}' if user else f's{student.pk}')
    token = media.issue_join_token(
        room_name=getattr(session.room, 'media_ref', '') or f'school{session.school_id}-sess{session.pk}',
        identity=identity, display_name=name, role=role, jti=jt.jti)
    return {
        'token': token, 'identity': identity, 'jti': jt.jti,
        'ws_url': media.ws_url(), 'configured': media.media_configured(),
        'role': role, 'name': name,
    }


@staff_required
def session_start(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not can_host_session(request.user, _teacher(request), session):
        messages.error(request, 'Only the host or an administrator can start the room.')
        return redirect('darasa:session_detail', pk=pk)
    if session.status == VcSession.Status.ENDED:
        messages.error(request, 'This session already ended.')
        return redirect('darasa:session_detail', pk=pk)
    if session.status != VcSession.Status.LIVE:
        _open_room(request, session)
    return redirect('darasa:room', pk=pk)


def _room_ctx(request, session, join, *, is_host):
    room = getattr(session, 'room', None)
    settings = DarasaSettings.for_school(session.school)
    return {
        's': session, 'room': room, 'join': join, 'is_host': is_host,
        'media': media.media_status(),
        'settings': settings,
        'recording_allowed': settings.recording_allowed,
        'chat_off': bool(room and room.chat_off),
        'locked': bool(room and room.locked),
        'recording_on': bool(room and room.recording_on),
        'participants': session.participant_logs.select_related('student', 'user'),
        'chat_logs': session.chat_logs.all()[:200],
        'materials': session.materials.all(),
    }


@staff_required
def room(request, pk):
    """Host/staff room page — LiveKit room when media is configured,
    otherwise a clear 'media pending' panel over the same controls."""
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    teacher = _teacher(request)
    is_host = can_host_session(request.user, teacher, session)
    is_observer = _is_admin(request) and not is_host
    if not (is_host or is_observer):
        messages.error(request, 'This page is only for the host or an administrator.')
        return redirect('darasa:session_detail', pk=pk)
    if session.status != VcSession.Status.LIVE:
        if session.status == VcSession.Status.SCHEDULED and is_host:
            _open_room(request, session)
            session.refresh_from_db()
        else:
            return redirect('darasa:session_detail', pk=pk)
    name = request.user.get_full_name() or request.user.username
    join = _issue_join(
        request, session, user=request.user, name=name,
        role=VcParticipantLog.Role.OBSERVER if is_observer
        else (VcParticipantLog.Role.COHOST if not is_host
              else VcParticipantLog.Role.HOST))
    return render(request, 'darasa/staff/room.html',
                  _room_ctx(request, session, join, is_host=is_host))


@require_POST
@staff_required
def room_action(request, pk):
    """Host controls: mute-all, remove, lock/unlock, chat off/on, record,
    admit (waiting area), extend, end (VC-06, VC-20)."""
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not can_host_session(request.user, _teacher(request), session):
        return JsonResponse({'ok': False, 'error': 'Host or admin only.'}, status=403)
    room = getattr(session, 'room', None)
    action = request.POST.get('action')
    log_name = request.user.get_full_name() or request.user.username
    ok, detail = True, ''

    if action == 'lock' and room:
        room.locked = True
        room.save(update_fields=['locked'])
        media.update_room_metadata(room.room_name(), '{"locked": true}')
    elif action == 'unlock' and room:
        room.locked = False
        room.save(update_fields=['locked'])
        media.update_room_metadata(room.room_name(), '{"locked": false}')
    elif action == 'chat_off' and room:
        room.chat_off = True
        room.save(update_fields=['chat_off'])
    elif action == 'chat_on' and room:
        room.chat_off = False
        room.save(update_fields=['chat_off'])
    elif action == 'remove' and room:
        identity = request.POST.get('identity', '')
        ok, detail = media.remove_participant(room.room_name(), identity)
        plog = session.participant_logs.filter(
            left_at__isnull=True).order_by('-joined_at')
        for row in plog:
            if row.token_jti and identity in (f'u{row.user_id}', f's{row.student_id}', identity):
                row.left_at = timezone.now()
                row.save(update_fields=['left_at'])
        log_access(session.school, 'REMOVE', session=session,
                   user=request.user, name=log_name, detail=identity)
    elif action == 'mute' and room:
        identity = request.POST.get('identity', '')
        ok, detail = media.mute_participant(room.room_name(), identity)
        log_access(session.school, 'MUTE', session=session,
                   user=request.user, name=log_name, detail=identity)
    elif action == 'admit':
        log_access(session.school, 'ADMIT', session=session,
                   user=request.user, name=log_name,
                   detail=request.POST.get('identity', ''))
    elif action == 'record_start' and room:
        settings = DarasaSettings.for_school(session.school)
        if not settings.recording_allowed:
            return JsonResponse({'ok': False, 'error': 'Recording is off for this school.'}, status=403)
        room.recording_on = True
        room.recording_started_at = timezone.now()
        room.save(update_fields=['recording_on', 'recording_started_at'])
        VcRecording.objects.get_or_create(
            school=session.school, session=session,
            defaults={'created_by': request.user})
        log_access(session.school, 'RECORDING_START', session=session,
                   user=request.user, name=log_name)
    elif action == 'record_stop' and room:
        room.recording_on = False
        room.save(update_fields=['recording_on'])
        log_access(session.school, 'RECORDING_STOP', session=session,
                   user=request.user, name=log_name)
    elif action == 'extend':
        minutes = int(request.POST.get('minutes', 30))
        session.end_at = session.end_at + timedelta(minutes=minutes)
        session.save(update_fields=['end_at', 'updated_at'])
    elif action == 'end':
        return _end_session(request, session)
    else:
        return JsonResponse({'ok': False, 'error': 'Unknown action.'}, status=400)

    if action in ('lock', 'unlock', 'chat_off', 'chat_on', 'extend'):
        log_access(session.school, action.upper(), session=session,
                   user=request.user, name=log_name)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'ok': ok, 'detail': detail})
    if not ok and detail:
        messages.warning(request, detail)
    return redirect('darasa:room', pk=session.pk)


def _end_session(request, session):
    room = getattr(session, 'room', None)
    session.status = VcSession.Status.ENDED
    session.end_at = timezone.now()
    session.save(update_fields=['status', 'end_at', 'updated_at'])
    if room:
        room.closed_at = timezone.now()
        room.save(update_fields=['closed_at'])
        media.delete_room(room.room_name())
    close_open_join_rows(session)
    finalize_attendance(session)
    log_access(session.school, 'END', session=session,
               user=request.user, name=request.user.get_full_name())
    messages.success(request, 'Class ended — attendance calculated. Review and lock it.')
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'ok': True})
    return redirect('darasa:session_attendance', pk=session.pk)


@staff_required
def session_join(request, pk):
    """Staff observer join — admin watches without hosting."""
    return redirect('darasa:room', pk=pk)


# ---------------------------------------------------------------------------
# Attendance (VC-09, VC-10)
# ---------------------------------------------------------------------------
@staff_required
def session_attendance(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
        return redirect('darasa:session_detail', pk=pk)
    if request.method == 'POST':
        if session.attendance.filter(locked=True).exists():
            messages.error(request, 'Attendance is locked.')
            return redirect('darasa:session_attendance', pk=pk)
        for att in session.attendance.select_related('student'):
            status = request.POST.get(f'status_{att.pk}')
            if status in VcAttendance.Status.values:
                att.status = status
                att.note = (request.POST.get(f'note_{att.pk}') or '')[:255]
                att.edited_by = request.user
                att.save(update_fields=['status', 'note', 'edited_by',
                                        'updated_at'])
        messages.success(request, 'Attendance saved.')
        return redirect('darasa:session_attendance', pk=pk)
    if not session.attendance.exists() and session.status in (
            VcSession.Status.ENDED, VcSession.Status.LIVE):
        finalize_attendance(session)
    return render(request, 'darasa/staff/attendance.html', {
        's': session,
        'attendance': session.attendance.select_related('student'),
        'computed': compute_attendance(session),
        'status_choices': VcAttendance.Status.choices,
        'locked': session.attendance.filter(locked=True).exists(),
    })


@require_POST
@staff_required
def attendance_lock(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
    else:
        session.attendance.update(locked=True, edited_by=request.user)
        messages.success(request, 'Attendance locked — feeding reports now.')
    return redirect('darasa:session_attendance', pk=pk)


@staff_required
def attendance_summary(request):
    """Attendance by student / class / subject (VC-10, VC-17)."""
    school = request.darasa_school
    teacher = _teacher(request)
    rows = VcAttendance.objects.filter(school=school)
    if not _is_admin(request) and teacher:
        rows = rows.filter(Q(session__host=teacher) | Q(session__cohost=teacher))
    if request.GET.get('stream'):
        rows = rows.filter(session__stream_id=request.GET['stream'])
    if request.GET.get('student'):
        rows = rows.filter(student_id=request.GET['student'])
    summary = (rows.values('status').annotate(n=Count('pk')))
    by_student = (rows.values('student__first_name', 'student__last_name',
                              'student__admission_number', 'student_id')
                  .annotate(total=Count('pk'),
                            present=Count('pk', filter=Q(status__in=[
                                'PRESENT', 'LATE', 'EXCUSED'])))
                  .order_by('student__last_name')[:400])
    return render(request, 'darasa/staff/attendance_summary.html', {
        'summary': {r['status']: r['n'] for r in summary},
        'by_student': by_student,
        'streams': teacher_streams(school, teacher, request.user),
        'params': request.GET,
    })


# ---------------------------------------------------------------------------
# Materials + assessment link (VC-11, VC-12)
# ---------------------------------------------------------------------------
@require_POST
@staff_required
def material_add(request, pk):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
        return redirect('darasa:session_detail', pk=pk)
    kind = request.POST.get('kind', 'FILE')
    title = (request.POST.get('title') or '').strip() or 'Material'
    if kind == 'FILE' and request.FILES.get('file'):
        VcMaterial.objects.create(
            school=session.school, session=session, kind='FILE', title=title,
            file=request.FILES['file'], uploaded_by=request.user)
    elif kind in ('LINK', 'HUB') and request.POST.get('url'):
        VcMaterial.objects.create(
            school=session.school, session=session, kind=kind, title=title,
            url=request.POST['url'], uploaded_by=request.user)
    else:
        messages.error(request, 'Attach a file or paste a link.')
        return redirect('darasa:session_detail', pk=pk)
    messages.success(request, 'Material attached.')
    return redirect('darasa:session_detail', pk=pk)


@require_POST
@staff_required
def material_delete(request, pk, mid):
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if _session_editable(request, session):
        session.materials.filter(pk=mid).delete()
        messages.success(request, 'Material removed.')
    return redirect('darasa:session_detail', pk=pk)


@require_POST
@staff_required
def assessment_link_add(request, pk):
    """Attach an existing exam link to a session (VC-12)."""
    from assessments.models import ExamLink
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
        return redirect('darasa:session_detail', pk=pk)
    link = get_object_or_404(ExamLink, pk=request.POST.get('exam_link'),
                             school=session.school)
    AssessmentLink.objects.create(
        school=session.school, session=session, exam_link=link,
        title=(request.POST.get('title') or str(link))[:160])
    messages.success(request, 'Assessment linked — learners open it with their usual exam PIN.')
    return redirect('darasa:session_detail', pk=pk)


# ---------------------------------------------------------------------------
# Recordings (VC-14, VC-15)
# ---------------------------------------------------------------------------
@staff_required
def recordings(request):
    school = request.darasa_school
    qs = (VcRecording.objects.filter(school=school)
          .exclude(status=VcRecording.Status.DELETED)
          .select_related('session', 'session__stream', 'session__subject'))
    if not _is_admin(request):
        teacher = _teacher(request)
        qs = qs.filter(Q(session__host=teacher) | Q(session__cohost=teacher)
                       | Q(session__stream__subject_assignments__teacher=teacher)).distinct()
    return render(request, 'darasa/staff/recordings.html', {'recordings': qs[:300]})


@require_POST
@staff_required
def recording_upload(request, pk):
    """Teacher uploads a recorded file manually when no media server does it."""
    session = get_object_or_404(VcSession, pk=pk, school=request.darasa_school)
    settings = DarasaSettings.for_school(session.school)
    if not settings.recording_allowed:
        messages.error(request, 'Recording is off for this school (Darasa Settings).')
        return redirect('darasa:session_detail', pk=pk)
    if not _session_editable(request, session):
        messages.error(request, 'Not your session.')
        return redirect('darasa:session_detail', pk=pk)
    f = request.FILES.get('file')
    if not f:
        messages.error(request, 'Choose a recording file.')
        return redirect('darasa:session_detail', pk=pk)
    rec, _ = VcRecording.objects.get_or_create(
        school=session.school, session=session,
        defaults={'created_by': request.user})
    rec.file = f
    rec.size_mb = round(f.size / (1024 * 1024), 2)
    rec.status = VcRecording.Status.READY
    rec.expires_at = timezone.localdate() + timedelta(days=settings.retention_days)
    rec.created_by = request.user
    rec.save()
    log_access(session.school, 'RECORDING_UPLOAD', session=session,
               user=request.user, name=request.user.get_full_name(),
               detail=f.name)
    messages.success(request, 'Recording saved — the class can watch it now.')
    return redirect('darasa:session_detail', pk=pk)


@require_POST
@staff_required
def recording_delete(request, rid):
    rec = get_object_or_404(VcRecording, pk=rid, school=request.darasa_school)
    if not (_is_admin(request) or can_host_session(
            request.user, _teacher(request), rec.session)):
        messages.error(request, 'Not allowed.')
        return redirect('darasa:recordings')
    rec.status = VcRecording.Status.DELETED
    if rec.file:
        rec.file.delete(save=False)
    rec.file = None
    rec.save(update_fields=['status', 'file'])
    log_access(rec.school, 'RECORDING_DELETE', session=rec.session,
               user=request.user, name=request.user.get_full_name())
    messages.success(request, 'Recording deleted — it cannot be restored.')
    return redirect('darasa:recordings')


# ---------------------------------------------------------------------------
# Reports (VC-17), access log (VC-22), settings (VC-01)
# ---------------------------------------------------------------------------
@staff_required
def reports(request):
    school = request.darasa_school
    teacher = _teacher(request)
    admin = _is_admin(request)
    sessions = VcSession.objects.filter(school=school)
    if not admin and teacher:
        sessions = sessions.filter(Q(host=teacher) | Q(cohost=teacher))

    held = sessions.filter(status__in=[VcSession.Status.ENDED,
                                       VcSession.Status.LIVE]).count()
    planned = sessions.exclude(status=VcSession.Status.DRAFT).count()
    cancelled = sessions.filter(status=VcSession.Status.CANCELLED).count()

    att = VcAttendance.objects.filter(school=school, session__in=sessions)
    by_status = {r['status']: r['n'] for r in
                 att.values('status').annotate(n=Count('pk'))}
    by_stream = (att.values('session__stream__grade__name',
                            'session__stream__name', 'session__stream_id')
                 .annotate(total=Count('pk'),
                           present=Count('pk', filter=Q(status__in=[
                               'PRESENT', 'LATE', 'EXCUSED'])))
                 .order_by('session__stream__grade__name'))
    by_subject = (att.values('session__subject__name')
                  .annotate(total=Count('pk'),
                            present=Count('pk', filter=Q(status__in=[
                                'PRESENT', 'LATE', 'EXCUSED'])))
                  .order_by('session__subject__name'))
    delivery = (sessions.values('host__first_name', 'host__last_name')
                .annotate(total=Count('pk'),
                          held=Count('pk', filter=Q(status__in=[
                              'ENDED', 'LIVE'])))
                .order_by('-held'))
    peak = (VcParticipantLog.objects.filter(school=school, left_at__isnull=True)
            .values('session').annotate(n=Count('pk')).order_by('-n')
            .first())
    rec_usage = VcRecording.objects.filter(
        school=school).aggregate(n=Count('pk'), mb=Sum('size_mb'))

    return render(request, 'darasa/staff/reports.html', {
        'held': held, 'planned': planned, 'cancelled': cancelled,
        'by_status': by_status, 'by_stream': by_stream,
        'by_subject': by_subject, 'delivery': delivery,
        'live_now': peak, 'rec_usage': rec_usage, 'admin': admin,
    })


@admin_required
def access_log(request):
    qs = VcAccessLog.objects.filter(
        school=request.darasa_school).select_related('session')
    if request.GET.get('session'):
        qs = qs.filter(session_id=request.GET['session'])
    if request.GET.get('action'):
        qs = qs.filter(action=request.GET['action'])
    return render(request, 'darasa/staff/access_log.html', {
        'rows': qs[:500],
        'actions': VcAccessLog.objects.filter(
            school=request.darasa_school).values_list(
                'action', flat=True).distinct(),
        'params': request.GET,
    })


@admin_required
def settings_view(request):
    settings = DarasaSettings.for_school(request.darasa_school)
    if request.method == 'POST':
        for field in ('enabled', 'recording_allowed', 'auto_admit',
                      'chat_enabled', 'fee_rule_on', 'notes_require_approval',
                      'skills_tab', 'parent_copy_cancellations',
                      'alert_notes_updated'):
            setattr(settings, field, request.POST.get(field) == 'on')
        for field in ('retention_days', 'min_present_pct',
                      'late_after_minutes', 'rejoin_grace_minutes',
                      'max_participants', 'max_session_minutes',
                      'notes_file_limit_mb', 'submission_file_limit_mb',
                      'at_risk_days'):
            try:
                setattr(settings, field, int(request.POST.get(field) or 0))
            except (TypeError, ValueError):
                pass
        settings.recording_policy_text = request.POST.get(
            'recording_policy_text', '')
        settings.save()
        log_activity(request, 'Updated Mwalimu Darasa settings', category='UPDATE')
        messages.success(request, 'Darasa settings saved.')
        return redirect('darasa:settings')
    return render(request, 'darasa/staff/settings.html', {
        'settings': settings, 'media': media.media_status()})


# ---------------------------------------------------------------------------
# Media webhook — join/leave + recording-ready from the provider (§12 API)
# ---------------------------------------------------------------------------
@csrf_exempt
@require_POST
def media_events(request):
    """POST /darasa/media-events/ — LiveKit webhook receiver.

    Events handled: participant_joined / participant_left / room_finished /
    egress_ended (recording). Signature verified against the shared secret."""
    event = media.verify_webhook(
        request.body, request.headers.get('Authorization', ''))
    if event is None:
        return JsonResponse({'ok': False, 'error': 'bad signature'}, status=401)

    room_name = (event.get('room') or {}).get('name', '')
    try:
        school_id, session_pk = _parse_room_name(room_name)
    except ValueError:
        return JsonResponse({'ok': True, 'skipped': 'unknown room'})

    etype = event.get('event', '')
    participant = event.get('participant') or {}
    identity = participant.get('identity', '')
    session = VcSession.objects.filter(
        pk=session_pk, school_id=school_id).first()
    if session is None:
        return JsonResponse({'ok': True, 'skipped': 'no session'})

    student = _student_from_identity(session.school, identity)
    user = _user_from_identity(session.school, identity)

    if etype == 'participant_joined' and (student or user):
        record_join(session, user=user, student=student,
                    name=participant.get('name', ''),
                    role=(participant.get('metadata') or '').strip('"{}role: ') or 'STUDENT')
    elif etype == 'participant_left' and (student or user):
        qs = session.participant_logs.filter(left_at__isnull=True)
        if student:
            qs = qs.filter(student=student)
        else:
            qs = qs.filter(user=user)
        for row in qs:
            record_leave(row)
        if session.status == VcSession.Status.ENDED or _room_empty(session):
            if session.status == VcSession.Status.LIVE and _host_gone(session):
                _auto_end_session(session)
    elif etype == 'room_finished':
        if session.status == VcSession.Status.LIVE:
            _auto_end_session(session)
    elif etype in ('egress_ended', 'egress_updated') and event.get('egressInfo'):
        _recording_from_egress(session, event['egressInfo'])
    return JsonResponse({'ok': True})


def _parse_room_name(name):
    # media_ref format: school{sid}-sess{pk}
    if not name.startswith('school') or '-sess' not in name:
        raise ValueError(name)
    school_id, _, sess = name[len('school'):].partition('-sess')
    return int(school_id), int(sess)


def _student_from_identity(school, identity):
    if identity.startswith('s'):
        return Student.objects.filter(
            pk=identity[1:], school=school).first()
    return None


def _user_from_identity(school, identity):
    if identity.startswith('u'):
        return User.objects.filter(
            pk=identity[1:], school=school).first()
    return None


def _room_empty(session):
    return not session.participant_logs.filter(left_at__isnull=True).exists()


def _host_gone(session):
    return not session.participant_logs.filter(
        left_at__isnull=True,
        role__in=[VcParticipantLog.Role.HOST,
                  VcParticipantLog.Role.COHOST]).exists()


def _auto_end_session(session):
    """Host dropped with no co-host — room ends, attendance saved (§7D)."""
    session.status = VcSession.Status.ENDED
    session.end_at = timezone.now()
    session.save(update_fields=['status', 'end_at', 'updated_at'])
    if room := getattr(session, 'room', None):
        room.closed_at = timezone.now()
        room.save(update_fields=['closed_at'])
    close_open_join_rows(session)
    finalize_attendance(session)


def _recording_from_egress(session, egress):
    settings = DarasaSettings.for_school(session.school)
    url = ''
    results = egress.get('fileResults') or []
    if results:
        url = results[0].get('downloadUrl', '') or results[0].get('filename', '')
    rec, _ = VcRecording.objects.get_or_create(
        school=session.school, session=session)
    rec.url = url
    rec.duration_s = int(egress.get('duration', 0) or 0)
    rec.status = VcRecording.Status.READY
    rec.expires_at = timezone.localdate() + timedelta(days=settings.retention_days)
    rec.save()
    log_access(session.school, 'RECORDING_READY', session=session,
               name='media-server', detail=url[:200])
