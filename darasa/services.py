"""Darasa business logic — scheduling rules, attendance, notifications,
progress tracking and the learner alert feed."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from portal.models import (
    Notification, ParentStudentLink, Student, SubjectAssignment, User,
)
from portal.notifications import notify

from .models import (
    AssessmentLink, Assignment, ExtensionRequest, ForumPost, ForumThread,
    Item, Note, NoteView, NoteVersion, Notice, Poll, PollVote, SpaceEnrolment,
    SpaceProgress, SpaceRating, SubjectSpace, Submission, Unit, VcAccessLog,
    VcAttendance, VcJoinToken, VcParticipantLog, VcRecording, VcSession,
)


# ---------------------------------------------------------------------------
# Scheduling (VC-02, VC-03)
# ---------------------------------------------------------------------------
def session_conflicts(school, *, stream, host, start_at, end_at, exclude_pk=None):
    """Sessions that clash for the same host or class group (VC-03)."""
    qs = VcSession.objects.filter(
        school=school,
        status__in=[VcSession.Status.SCHEDULED, VcSession.Status.LIVE],
        start_at__lt=end_at, end_at__gt=start_at,
    ).filter(Q(host=host) | Q(stream=stream))
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.select_related('stream', 'host')


def publish_session(session, actor=None):
    """DRAFT → SCHEDULED + notifications (VC-04)."""
    session.status = VcSession.Status.SCHEDULED
    session.save(update_fields=['status', 'updated_at'])
    notify_session(session, 'scheduled', actor=actor)


def cancel_session(session, actor=None, reason=''):
    session.status = VcSession.Status.CANCELLED
    session.cancelled_at = timezone.now()
    session.cancel_reason = reason
    session.save(update_fields=['status', 'cancelled_at', 'cancel_reason',
                                'updated_at'])
    notify_session(session, 'cancelled', actor=actor)


def _session_user_recipients(session):
    """Staff/parent Users who care about a session — class teachers and
    parents of learners on the stream (students get the in-app bell feed)."""
    school = session.school
    users = list(User.objects.filter(
        school=school, role=User.Role.ADMIN, is_active=True))
    users += list(User.objects.filter(
        school=school, role=User.Role.PARENT, is_active=True,
        children_links__student__stream=session.stream,
        children_links__is_verified=True).distinct())
    return users


def notify_session(session, event, *, actor=None):
    """In-app notices for schedule changes (VC-04). Students see the change
    on their Darasa bell feed; staff and parents get Notification rows."""
    title = {
        'scheduled': f'Live class: {session.title}',
        'rescheduled': f'Class moved: {session.title}',
        'cancelled': f'Class cancelled: {session.title}',
        'reminder': f'Starting soon: {session.title}',
    }.get(event, session.title)
    body = (f'{session.subject.name if session.subject else "Class"} · '
            f'{session.stream} · {session.start_at:%a %d %b %H:%M}')
    if event == 'cancelled' and session.cancel_reason:
        body += f' — {session.cancel_reason}'
    link = '/darasa/sessions/%d/' % session.pk
    notify(session.school, _session_user_recipients(session),
           title=title, body=body, kind=Notification.Kind.TIMETABLE,
           link=link, actor=actor,
           dedupe_key=f'darasa-sess-{session.pk}-{event}')


# ---------------------------------------------------------------------------
# Subject Spaces — auto-build for the active term (VC-24)
# ---------------------------------------------------------------------------
def ensure_spaces(school, term=None):
    """Create the Subject Space for every (stream, subject) the school's
    SubjectAssignments cover in the active term. Idempotent."""
    from .access import active_term
    term = term or active_term(school)
    if term is None:
        return 0
    pairs = (SubjectAssignment.objects
             .filter(school=school, stream__isnull=False)
             .values_list('stream_id', 'subject_id', 'teacher_id'))
    made = 0
    for stream_id, subject_id, teacher_id in pairs:
        _, created = SubjectSpace.objects.get_or_create(
            school=school, stream_id=stream_id, subject_id=subject_id,
            term=term,
            defaults={'owner_id': teacher_id})
        made += int(created)
    return made


# ---------------------------------------------------------------------------
# Join + attendance (VC-05, VC-09, VC-10)
# ---------------------------------------------------------------------------
def student_join_status(session, student):
    """(allowed, reason) — the VC-05 gate plus the optional fee rule (VC-21)."""
    from .access import settings_for
    settings = settings_for(session.school)
    if session.status == VcSession.Status.CANCELLED:
        return False, 'This class was cancelled.'
    if session.status == VcSession.Status.ENDED:
        return False, 'This class has ended.'
    if session.status == VcSession.Status.DRAFT:
        return False, 'This class is not published yet.'
    if student.stream_id != session.stream_id and not (
            session.space_id and session.space.is_revision
            and session.space.is_enrolled(student)):
        return False, 'This class is for another class group.'
    now = timezone.now()
    if session.status == VcSession.Status.SCHEDULED:
        if now < session.join_opens_at:
            return False, f'Join opens at {session.join_opens_at:%H:%M}.'
        if now > session.end_at:
            return False, 'This class has ended.'
    room = getattr(session, 'room', None)
    if room and room.locked:
        return False, 'The room is locked by the host.'
    if settings.fee_rule_on and student_fee_blocked(student):
        return False, 'Please see the Bursar — joining is paused for this learner.'
    return True, ''


def student_fee_blocked(student):
    """Fee flag (VC-21): learner has a positive ledger balance flagged by the
    Bursar. Uses the existing finance ledger — a student is flagged when
    their balance is positive (they owe fees)."""
    from portal.models import LedgerEntry
    balance = (LedgerEntry.objects
               .filter(school=student.school, student=student)
               .order_by('-created_at').values_list('balance', flat=True)
               .first())
    return bool(balance and balance > 0)


def record_join(session, *, user=None, student=None, name='', role='STUDENT',
                jti='', device=''):
    VcParticipantLog.objects.create(
        school=session.school, session=session, user=user, student=student,
        name=name, role=role, token_jti=jti, device=device[:200])
    VcAccessLog.objects.create(
        school=session.school, session=session, user=user, student=student,
        name=name, action='JOIN', detail=f'role={role}')
    touch_progress(session, student)


def record_leave(log_row):
    if log_row.left_at is None:
        log_row.left_at = timezone.now()
        log_row.save(update_fields=['left_at'])
        VcAccessLog.objects.create(
            school=log_row.school, session=log_row.session,
            user=log_row.user, student=log_row.student, name=log_row.name,
            action='LEAVE')


def open_join_rows(session):
    return session.participant_logs.filter(left_at__isnull=True)


def compute_attendance(session):
    """Derive attendance per learner from join/leave logs (VC-09).

    Rules: minutes = total time inside the room (re-joins within the grace
    window count); late = first join more than late_after_minutes after the
    scheduled start; present needs >= min_present_pct of the session length.
    """
    from .access import settings_for
    settings = settings_for(session.school)
    duration = session.duration_minutes
    if session.status == VcSession.Status.ENDED and session.end_at and session.start_at:
        duration = max(1, int((session.end_at - session.start_at).total_seconds() // 60))
    duration = max(1, duration)

    logs = {}
    for row in session.participant_logs.filter(
            role=VcParticipantLog.Role.STUDENT, student__isnull=False,
    ).select_related('student'):
        logs.setdefault(row.student_id, []).append(row)

    out = {}
    for student in session.stream.student_set.filter(is_alumni=False, is_removed=False):
        rows = sorted(logs.get(student.pk, []), key=lambda r: r.joined_at)
        minutes = 0
        grace = timedelta(minutes=settings.rejoin_grace_minutes)
        span_start = span_end = None
        for r in rows:
            end = r.left_at or session.end_at or timezone.now()
            if span_start is None:
                span_start, span_end = r.joined_at, end
            elif r.joined_at - span_end <= grace:
                span_end = max(span_end, end)  # same span — gap under grace
            else:
                minutes += (span_end - span_start).total_seconds() / 60
                span_start, span_end = r.joined_at, end
        if span_start is not None:
            minutes += (span_end - span_start).total_seconds() / 60
        minutes = int(minutes)

        first_join = rows[0].joined_at if rows else None
        late_min = 0
        if first_join:
            late_min = max(0, int((first_join - session.start_at).total_seconds() // 60)
                           - settings.late_after_minutes)
        if not rows:
            status = VcAttendance.Status.ABSENT
        elif minutes >= duration * settings.min_present_pct / 100:
            status = (VcAttendance.Status.LATE if late_min
                      else VcAttendance.Status.PRESENT)
        else:
            status = VcAttendance.Status.ABSENT
        out[student.pk] = {
            'student': student, 'status': status,
            'minutes_present': minutes, 'late_minutes': max(0, late_min)}
    return out


def finalize_attendance(session):
    """Write VcAttendance rows from computed data — teacher can still correct
    until locked."""
    computed = compute_attendance(session)
    for student_id, data in computed.items():
        VcAttendance.objects.update_or_create(
            school=session.school, session=session, student_id=student_id,
            defaults={
                'status': data['status'],
                'minutes_present': data['minutes_present'],
                'late_minutes': data['late_minutes'],
            })


def close_open_join_rows(session):
    for row in open_join_rows(session):
        record_leave(row)


# ---------------------------------------------------------------------------
# Scheduled releases — lazy activation (no cron needed for reads)
# ---------------------------------------------------------------------------
def release_due(school, now=None):
    """Activate scheduled units, notes and date-released marks. Lazy —
    called on read paths so no scheduler is required for correctness."""
    now = now or timezone.now()
    Unit.objects.filter(
        school=school, status=Unit.Status.SCHEDULED,
        release_at__lte=now).update(status=Unit.Status.PUBLISHED)
    Note.objects.filter(
        school=school, status=Note.Status.SCHEDULED,
        publish_at__lte=now).update(
        status=Note.Status.PUBLISHED, published_at=now)
    (Submission.objects
     .filter(school=school, released_at__isnull=True,
             assignment__release_mode='DATE',
             assignment__release_at__lte=now,
             status__in=[Submission.Status.MARKED, Submission.Status.RETURNED])
     .update(released_at=now))


# ---------------------------------------------------------------------------
# Learner item status + progress (VC-25, VC-43)
# ---------------------------------------------------------------------------
def item_status(item, student, now=None):
    """Per-learner status: not_started | in_progress | done | late."""
    now = now or timezone.now()
    kind = item.kind
    if kind == Item.Kind.NOTE:
        note = getattr(item, 'note', None)
        if note is None:
            return 'done'
        view = note.views.filter(student=student).first()
        if view is None:
            return 'late' if item.visible_from and item.visible_from < now - timedelta(days=14) else 'not_started'
        return 'done' if view.marked_done else 'in_progress'
    if kind == Item.Kind.ASSIGNMENT:
        a = getattr(item, 'assignment', None)
        if a is None:
            return 'not_started'
        subs = list(a.submissions.filter(student=student))
        done = any(s.status in (Submission.Status.SUBMITTED, Submission.Status.LATE,
                                Submission.Status.MARKED, Submission.Status.RETURNED)
                   for s in subs)
        if done:
            return 'done'
        due = a.effective_due(student)
        if due and due < now:
            return 'late'
        drafts = any(s.status == Submission.Status.DRAFT for s in subs)
        return 'in_progress' if drafts else 'not_started'
    if kind == Item.Kind.SESSION:
        sess = VcSession.objects.filter(pk=item.ref_id).first()
        if sess is None:
            return 'done'
        att = sess.attendance.filter(student=student).first()
        if att:
            return 'done' if att.status in (
                VcAttendance.Status.PRESENT, VcAttendance.Status.LATE,
                VcAttendance.Status.EXCUSED) else 'late'
        return 'late' if sess.status in (
            VcSession.Status.ENDED, VcSession.Status.LIVE) else 'not_started'
    if kind == Item.Kind.RECORDING:
        rec = VcRecording.objects.filter(pk=item.ref_id).first()
        return 'done' if rec and rec.status == VcRecording.Status.READY else 'not_started'
    if kind == Item.Kind.POLL:
        poll = getattr(item, 'poll', None)
        if poll is None:
            return 'done'
        return 'done' if poll.votes.filter(student=student).exists() else 'not_started'
    if kind == Item.Kind.ASSESSMENT:
        return 'not_started'
    return 'not_started'


def touch_progress(session_or_space, student):
    """Mark a learner active for at-risk tracking."""
    if student is None:
        return
    space = getattr(session_or_space, 'space', None) or (
        session_or_space if isinstance(session_or_space, SubjectSpace) else None)
    if space is None:
        return
    SpaceProgress.objects.update_or_create(
        school=space.school, space=space, student=student,
        defaults={'last_active_at': timezone.now()})


def recompute_progress(space, student, now=None):
    """Recalculate items_done/total and the at-risk flag for one learner."""
    now = now or timezone.now()
    units = space.units.filter(status=Unit.Status.PUBLISHED)
    items = list(Item.objects.filter(
        unit__in=units).select_related('note', 'assignment', 'poll'))
    visible = [i for i in items if i.is_visible(now)]
    done = sum(1 for i in visible if item_status(i, student, now) == 'done')
    prog, _ = SpaceProgress.objects.update_or_create(
        school=space.school, space=space, student=student,
        defaults={'items_done': done, 'items_total': len(visible)})

    from .access import settings_for
    st = settings_for(space.school)
    days = (now - (prog.last_active_at or prog.computed_at)).days
    missed = VcAttendance.objects.filter(
        session__space=space, student=student,
        status=VcAttendance.Status.ABSENT).count()
    missing_tasks = sum(
        1 for i in visible
        if i.kind == Item.Kind.ASSIGNMENT and item_status(i, student, now) == 'late')
    prog.at_risk = missed >= 2 or missing_tasks >= 2 or days >= st.at_risk_days
    prog.save(update_fields=['at_risk'])
    return prog


def space_progress_map(space, student):
    prog = SpaceProgress.objects.filter(space=space, student=student).first()
    if prog is None:
        prog = recompute_progress(space, student)
    return prog


def unit_counts(unit, student):
    """(tasks, done) shown as 'Tasks: n · Done: x of y' on unit blocks."""
    items = list(unit.items.all())
    tasks = [i for i in items
             if i.kind in (Item.Kind.ASSIGNMENT, Item.Kind.NOTE,
                           Item.Kind.POLL, Item.Kind.ASSESSMENT)]
    done = sum(1 for i in tasks if item_status(i, student) == 'done')
    return len(tasks), done


# ---------------------------------------------------------------------------
# Learner alert feed — the Darasa bell (students aren't Users, so the
# Notification table can't reach them; the feed is computed on read)
# ---------------------------------------------------------------------------
def student_alerts(student, limit=30):
    """Bell feed items for a learner: changed notes, new sessions, due
    tasks, released marks, notices, extension decisions, message replies."""
    from .access import student_spaces
    now = timezone.now()
    alerts = []

    # New/changed notes in my spaces (VC-29)
    views = {v.note_id: v for v in NoteView.objects.filter(student=student)}
    for note in (Note.objects
                 .filter(item__unit__space__in=student_spaces(student),
                         status=Note.Status.PUBLISHED)
                 .select_related('item', 'item__unit', 'item__unit__space')):
        if not note.is_live(now):
            continue
        seen = views.get(note.pk)
        if seen is None or note.current_version > seen.version_seen:
            latest = note.versions.first()
            if latest and latest.minor and seen is not None:
                continue
            alerts.append({
                'kind': 'notes', 'icon': '📝',
                'title': ('Notes updated' if seen else 'New notes') +
                         f': {note.item.title}',
                'body': latest.what_changed if latest else '',
                'when': note.published_at or note.updated_at,
                'link': f'/darasa/learn/note/{note.pk}/',
            })

    # Upcoming + live sessions
    for sess in (VcSession.objects
                 .filter(stream=student.stream,
                         status__in=[VcSession.Status.SCHEDULED,
                                     VcSession.Status.LIVE],
                         start_at__gte=now - timedelta(hours=2),
                         start_at__lte=now + timedelta(days=3))
                 .select_related('subject')):
        alerts.append({
            'kind': 'live', 'icon': '🔴',
            'title': f'{"Live now" if sess.status == "LIVE" else "Coming up"}: {sess.title}',
            'body': f'{sess.start_at:%a %d %b %H:%M}',
            'when': sess.start_at, 'link': '/darasa/learn/live/',
        })

    # Assignment due soon / released marks / extension decisions
    for a in (Assignment.objects
              .filter(item__unit__space__in=student_spaces(student),
                      status='PUBLISHED')
              .select_related('item', 'item__unit', 'item__unit__space')):
        due = a.effective_due(student)
        subs = a.submissions.filter(student=student)
        submitted = subs.exclude(status=Submission.Status.DRAFT).exists()
        if due and not submitted and now <= due <= now + timedelta(days=2):
            alerts.append({
                'kind': 'task', 'icon': '📌',
                'title': f'Due soon: {a.item.title}',
                'body': f'Due {due:%a %d %b %H:%M}',
                'when': due, 'link': f'/darasa/learn/task/{a.pk}/',
            })
        for s in subs.filter(released_at__isnull=False):
            alerts.append({
                'kind': 'marks', 'icon': '✅',
                'title': f'Marks released: {a.item.title}',
                'body': '', 'when': s.released_at,
                'link': f'/darasa/learn/task/{a.pk}/',
            })
        for ext in a.extension_requests.filter(
                student=student).exclude(status=ExtensionRequest.Status.PENDING):
            alerts.append({
                'kind': 'task', 'icon': '⏳',
                'title': f'Extension {ext.get_status_display().lower()}: {a.item.title}',
                'body': f'New due {ext.new_due_at:%d %b %H:%M}' if ext.new_due_at else '',
                'when': ext.decided_at or ext.created_at,
                'link': f'/darasa/learn/task/{a.pk}/',
            })

    # Notices + teacher replies in my spaces
    for n in Notice.objects.filter(
            space__in=student_spaces(student)).select_related('space'):
        alerts.append({
            'kind': 'notice', 'icon': '📣', 'title': n.title,
            'body': n.space.subject.name, 'when': n.created_at,
            'link': f'/darasa/learn/space/{n.space_id}/',
        })
    from .models import Message
    for m in (Message.objects
              .filter(thread__student=student, user__isnull=False)
              .select_related('thread', 'thread__space')):
        alerts.append({
            'kind': 'message', 'icon': '💬',
            'title': f'Mwalimu replied · {m.thread.space.subject.name}',
            'body': m.body[:80], 'when': m.created_at,
            'link': f'/darasa/learn/space/{m.thread.space_id}/messages/',
        })

    alerts.sort(key=lambda a: a['when'] or now, reverse=True)
    return alerts[:limit]


def unread_alert_count(student):
    """Bell badge — alerts newer than the student's last bell open."""
    last = student.__dict__.get('_darasa_bell_seen')
    alerts = student_alerts(student, limit=50)
    if not last:
        return len(alerts)
    return sum(1 for a in alerts if a['when'] and a['when'] > last)


# ---------------------------------------------------------------------------
# Notes helpers
# ---------------------------------------------------------------------------
def publish_note(note, *, actor=None, publish_at=None):
    """Publish now or schedule (VC-27); routes through approval when the
    school requires it (VC-33)."""
    from .access import settings_for
    settings = settings_for(note.school)
    if settings.notes_require_approval or note.requires_approval:
        if not note.approved_by_id:
            note.status = Note.Status.PENDING
            note.publish_at = publish_at
            note.save(update_fields=['status', 'publish_at', 'updated_at'])
            return 'pending'
    if publish_at and publish_at > timezone.now():
        note.status = Note.Status.SCHEDULED
        note.publish_at = publish_at
    else:
        note.status = Note.Status.PUBLISHED
        note.published_at = timezone.now()
    note.save(update_fields=['status', 'publish_at', 'published_at',
                             'updated_at'])
    return 'published'


def snapshot_version(note, *, what_changed='', minor=False, editor=None):
    """Store the CURRENT body as a new version row (VC-28)."""
    version = NoteVersion.objects.create(
        school=note.school, note=note, version_no=note.current_version,
        body=note.body, what_changed=what_changed, minor=minor,
        file_names=[f.filename() for f in note.files.all()],
        edited_by=editor)
    return version


def save_note_edit(note, new_body, *, what_changed='', minor=False,
                   editor=None, files_changed=False):
    """Editing published notes bumps the version (VC-28). The previous body
    is kept on the old version row."""
    if note.status == Note.Status.PUBLISHED:
        snapshot_version(note, what_changed=what_changed, minor=minor,
                         editor=editor)
        note.current_version += 1
    else:
        # Draft edits still keep a version trail starting at v1.
        if not note.versions.exists():
            snapshot_version(note, editor=editor)
        note.current_version = note.versions.count() + 1
    note.body = new_body
    note.save(update_fields=['body', 'current_version', 'updated_at'])


def note_is_updated(note, student):
    """True when a learner has an UPDATED badge to see (VC-29)."""
    view = note.views.filter(student=student).first()
    return view is not None and note.current_version > view.version_seen


# ---------------------------------------------------------------------------
# Assignment helpers
# ---------------------------------------------------------------------------
def submit_submission(submission, now=None):
    """Draft → submitted: stamp receipt + late flag (VC-35, VC-36)."""
    now = now or timezone.now()
    a = submission.assignment
    due = a.effective_due(submission.student)
    late = bool(due and now > due)
    submission.status = (Submission.Status.LATE if late
                         else Submission.Status.SUBMITTED)
    submission.submitted_at = now
    submission.late_minutes = (
        int((now - due).total_seconds() // 60) if late else 0)
    if not submission.receipt_no:
        with transaction.atomic():
            from .models import ReceiptSequence
            submission.receipt_no = ReceiptSequence.next()
    submission.save()
    return submission


def submissions_for_marking(assignment):
    """Latest submitted attempt per learner (what the marking list shows)."""
    best = {}
    for s in (assignment.submissions
              .exclude(status=Submission.Status.DRAFT)
              .select_related('student').order_by('student__last_name',
                                                  'student__first_name',
                                                  'attempt_no')):
        best[s.student_id] = s  # last row wins = highest attempt_no
    return sorted(best.values(),
                  key=lambda s: (s.student.last_name, s.student.first_name))


def missing_students(assignment):
    """Enrolled learners with no submitted attempt."""
    space = assignment.item.unit.space
    submitted = set(assignment.submissions.exclude(
        status=Submission.Status.DRAFT).values_list('student_id', flat=True))
    return [s for s in space.students().order_by('last_name', 'first_name')
            if s.pk not in submitted]
