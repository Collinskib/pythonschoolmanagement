"""Notification helpers — event-driven staff notifications.

Usage:
    from portal.notifications import notify

    notify(school, [user1, user2], title="...", body="...",
           kind=Notification.Kind.ASSESSMENT, link=reverse(...),
           dedupe_key='unique-per-event')
"""
from collections import defaultdict
from datetime import date, timedelta

from django.utils import timezone

from .models import (
    Assessment, GradeDefinition, Mark, Notification, Student,
    SubjectAssignment, TeacherProfile, User,
)


def _resolve_user(recipient):
    """Accept a User, a TeacherProfile, or a SupportStaffProfile-like object."""
    if recipient is None:
        return None
    if isinstance(recipient, User):
        return recipient
    user = getattr(recipient, 'user', None)
    return user if isinstance(user, User) else None


def notify(school, recipients, *, title, body='', kind=Notification.Kind.GENERIC,
           link='', actor=None, dedupe_key=''):
    """Create notifications for a set of recipients (users or profiles).

    Skips None users and duplicates. When ``dedupe_key`` is given, repeat
    triggers for the same event+recipient are silently ignored.
    Returns the number of notifications created."""
    seen, created = set(), 0
    for recipient in recipients:
        user = _resolve_user(recipient)
        if not user or user.pk in seen or user.school_id != school.pk:
            continue
        seen.add(user.pk)
        if actor and user.pk == actor.pk:
            continue  # don't notify the actor about their own action
        if dedupe_key:
            _, was_created = Notification.objects.get_or_create(
                school=school, recipient=user, dedupe_key=dedupe_key,
                defaults={
                    'actor': actor, 'kind': kind,
                    'title': title, 'body': body, 'link': link,
                },
            )
            created += int(was_created)
        else:
            Notification.objects.create(
                school=school, recipient=user, actor=actor, kind=kind,
                title=title, body=body, link=link,
            )
            created += 1
    return created


def _send_school_service_email(school, subject, body):
    """Best-effort transactional email to the school's recovery contact."""
    if not school.recovery_email:
        return
    try:
        from django.conf import settings
        from django.core.mail import EmailMessage
        EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[school.recovery_email],
        ).send(fail_silently=True)
    except Exception:
        pass


def notify_school_registered(school):
    """Confirm registration and set approval expectations for school admins."""
    recipients = User.objects.filter(
        school=school,
        role=User.Role.ADMIN,
        is_active=True,
    )
    created = notify(
        school,
        recipients,
        title='School registration submitted',
        body='Your school registration is awaiting platform approval. While you wait, download the student and teacher register templates and prepare your records.',
        kind=Notification.Kind.GENERIC,
        link='/pending-approval/',
        dedupe_key=f'school-registered-{school.pk}',
    )

    if created:
        _send_school_service_email(
            school,
            f'We received your Mwalimu Ease school registration',
            (
                f'{school.name} ({school.code}) has been successfully submitted for review.\n\n'
                'What happens next:\n'
                '1. The Mwalimu Ease team reviews your school registration.\n'
                '2. You receive an email once your school is approved.\n'
                '3. You can then sign in, configure classes, add teachers and import learners.\n\n'
                'Portal access remains restricted until approval is completed. While waiting, you can download the student and teacher register templates from the pending-approval page and prepare your records.'
            ),
        )
    return created


def notify_school_activated(school):
    """Celebrate the first teacher + learner activation milestone once."""
    recipients = User.objects.filter(
        school=school,
        role=User.Role.ADMIN,
        is_active=True,
    )
    created = notify(
        school,
        recipients,
        title='School activated',
        body='Congratulations — your school now has its first teacher and learner on Mwalimu Ease. Continue by completing the staff list and learner register.',
        kind=Notification.Kind.GENERIC,
        link='/dashboard/',
        dedupe_key=f'school-activated-{school.pk}',
    )

    if created:
        _send_school_service_email(
            school,
            f'Congratulations — {school.name} is activated on Mwalimu Ease',
            (
                f'Congratulations! {school.name} has reached its initial activation milestone on Mwalimu Ease.\n\n'
                'You have successfully added your first teacher and learner.\n\n'
                'Recommended next steps:\n'
                '1. Add your remaining teachers.\n'
                '2. Complete your learner register.\n'
                '3. Configure class and subject assignments.\n'
                '4. Explore marks, report cards, fees and school administration.\n\n'
                'Thank you for choosing Mwalimu Ease.'
            ),
        )
    return created


def notify_school_approved(school, actor=None):
    """Tell school admins their tenant is approved and what to do next.

    The in-app notification is idempotent; email delivery is best-effort and
    uses the school's recovery address when one exists.
    """
    # Bulk admin actions use queryset.update(), which bypasses model signals.
    # Recording the milestone here keeps approval metrics accurate for both
    # save()-based and bulk approval paths.
    from .activation import record_activation_event
    from .models import ActivationEvent
    record_activation_event(
        school, ActivationEvent.EventType.SCHOOL_APPROVED, actor=actor,
    )

    recipients = User.objects.filter(
        school=school,
        role=User.Role.ADMIN,
        is_active=True,
    )
    created = notify(
        school,
        recipients,
        title='School approved',
        body='Your school has been approved. Continue exactly where you left off: configure classes, then add the first teacher and learner.',
        kind=Notification.Kind.GENERIC,
        link='/onboarding/continue/',
        actor=actor,
        dedupe_key=f'school-approved-{school.pk}',
    )

    if created:
        _send_school_service_email(
            school,
            f'{school.name} approved on Mwalimu Ease',
            (
                f'Good news — {school.name} ({school.code}) has been approved.\n\n'
                'Your previous setup progress has been saved. Sign in and continue exactly where you left off.\n\n'
                'Next steps:\n'
                '1. Complete grades and streams if you have not already.\n'
                '2. Add your first teacher.\n'
                '3. Add your first learner or upload the student register.\n\n'
                'Continue setup: https://mwalimuease.com/onboarding/continue/ after signing in.'
            ),
        )
    return created


def _assessment_grade_ids(assessment):
    """GradeDefinition ids an assessment applies to."""
    if assessment.type == Assessment.Type.SPECIFIC_CLASSES:
        return set(assessment.applicable_grades.values_list('id', flat=True))
    return set(
        GradeDefinition.objects.filter(school=assessment.school)
        .values_list('id', flat=True)
    )


def assessment_audience(assessment):
    """TeacherProfiles who teach in the grades an assessment covers.

    Includes subject teachers (via SubjectAssignment into the grade or one of
    its streams) and class teachers assigned to those grades/streams."""
    school = assessment.school
    grade_ids = _assessment_grade_ids(assessment)

    teacher_ids = set(
        SubjectAssignment.objects.filter(school=school)
        .filter(_assignment_grade_q(grade_ids))
        .values_list('teacher_id', flat=True)
    )
    teacher_ids.update(
        TeacherProfile.objects.filter(
            school=school, is_class_teacher=True, assigned_grade_id__in=grade_ids
        ).values_list('id', flat=True)
    )
    teacher_ids.update(
        TeacherProfile.objects.filter(
            school=school, is_class_teacher=True,
            assigned_stream__grade_id__in=grade_ids,
        ).values_list('id', flat=True)
    )

    return list(
        TeacherProfile.objects.filter(pk__in=teacher_ids)
        .select_related('user')
    )


def _assignment_grade_q(grade_ids):
    from django.db.models import Q
    return Q(grade_id__in=grade_ids) | Q(stream__grade_id__in=grade_ids)


def teachers_with_missing_marks(assessment):
    """Teachers (with users) who still have students lacking marks for this
    assessment in a subject they teach — the right audience for deadline
    reminders."""
    school = assessment.school
    grade_ids = _assessment_grade_ids(assessment)
    if not grade_ids:
        return []

    assignments = list(
        SubjectAssignment.objects.filter(school=school)
        .filter(_assignment_grade_q(grade_ids))
        .select_related('teacher__user', 'stream')
    )
    if not assignments:
        return []

    # Students per stream / stream-less grade
    stream_students = defaultdict(list)
    grade_students = defaultdict(list)
    for sid, stream_id, grade_id in Student.objects.filter(
        school=school, is_alumni=False, is_removed=False
    ).values_list('id', 'stream_id', 'grade_id'):
        if stream_id:
            stream_students[stream_id].append(sid)
        elif grade_id in grade_ids:
            grade_students[grade_id].append(sid)

    marked = set(
        Mark.objects.filter(school=school, assessment=assessment)
        .values_list('student_id', 'subject_id')
    )

    pending = {}
    for a in assignments:
        if not a.teacher_id or not a.subject_id:
            continue
        if a.stream_id:
            student_ids = stream_students.get(a.stream_id, [])
        else:
            student_ids = grade_students.get(a.grade_id, [])
        if any((sid, a.subject_id) not in marked for sid in student_ids):
            pending[a.teacher_id] = a.teacher

    return [t for t in pending.values() if getattr(t, 'user', None)]


def notify_assessment_event(assessment, *, actor=None, event='created'):
    """Fan out an assessment-created / deadline-changed notification."""
    grades_label = (
        "all classes" if assessment.type == Assessment.Type.ALL_CLASSES
        else "selected classes"
    )
    deadline = assessment.deadline
    if isinstance(deadline, str):  # views may assign the raw POST value
        from django.utils.dateparse import parse_date
        deadline = parse_date(deadline)
    deadline_txt = deadline.strftime('%d %b %Y') if deadline else "not set"
    if event == 'created':
        title = f"New assessment: {assessment.name}"
        body = (
            f"Assessment '{assessment.name}' ({assessment.academic_year} "
            f"{assessment.get_term_display()}) was created for {grades_label}. "
            f"Marks entry deadline: {deadline_txt}."
        )
    else:
        title = f"Deadline updated: {assessment.name}"
        body = (
            f"The marks entry deadline for '{assessment.name}' is now {deadline_txt}."
        )
    return notify(
        assessment.school, assessment_audience(assessment),
        title=title, body=body,
        kind=Notification.Kind.ASSESSMENT,
        link='/academics/assessments/', actor=actor,
    )


def send_assessment_deadline_reminders(*, days_ahead=3, today=None):
    """Notify teachers with missing marks for assessments whose marks-entry
    deadline is within ``days_ahead`` days. Idempotent — one notification per
    teacher per day-count per assessment.
    Returns (reminders_sent, assessments_seen)."""
    today = today or timezone.now().date()
    horizon = today + timedelta(days=days_ahead)

    assessments = Assessment.objects.filter(
        is_active=True, deadline__isnull=False,
        deadline__lte=horizon, deadline__gte=today,
    ).prefetch_related('applicable_grades')

    sent = 0
    for assessment in assessments:
        days_left = (assessment.deadline - today).days
        urgency = "today" if days_left == 0 else f"in {days_left} day{'s' if days_left != 1 else ''}"
        teachers = teachers_with_missing_marks(assessment)
        sent += notify(
            assessment.school, teachers,
            title=f"Marks deadline {urgency}: {assessment.name}",
            body=(
                f"Marks for '{assessment.name}' are due {urgency} "
                f"({assessment.deadline:%d %b %Y}) and some of your students "
                "still have no scores entered."
            ),
            kind=Notification.Kind.ASSESSMENT_DEADLINE,
            link='/academics/assessments/',
            dedupe_key=f"deadline:{assessment.pk}:{days_left}",
        )
    return sent, assessments.count()


def notify_timetable_published(batch, *, actor=None):
    """When a timetable batch is published: teachers with entries get a personal
    'your schedule is ready' note; all other teachers get a generic heads-up."""
    school = batch.school
    with_entries = set(
        batch.entries.exclude(assignment__teacher__isnull=True)
        .values_list('assignment__teacher_id', flat=True)
    ) | set(
        batch.entries.exclude(elective_group_subject__teacher__isnull=True)
        .values_list('elective_group_subject__teacher_id', flat=True)
    )
    teachers = list(
        TeacherProfile.objects.filter(school=school).select_related('user')
    )
    label = f"{batch.academic_term} — {batch.get_learning_stage_display()}"
    sent = 0
    for t in teachers:
        if t.pk in with_entries:
            sent += notify(
                school, [t],
                title=f"Your timetable is available: {label}",
                body="Your teaching schedule has been published — open your timetable to view your periods.",
                kind=Notification.Kind.TIMETABLE,
                link=f'/timetable/teacher/{t.pk}/', actor=actor,
                dedupe_key=f"timetable:{batch.pk}",
            )
    sent += notify(
        school,
        [t for t in teachers if t.pk not in with_entries],
        title=f"New timetable published: {label}",
        body="A new school timetable was published — open Timetable to view it.",
        kind=Notification.Kind.TIMETABLE,
        link='/timetable/public/', actor=actor,
        dedupe_key=f"timetable:{batch.pk}",
    )
    return sent


def notify_calendar_event(event, *, actor=None, updated=False, deleted=False):
    """Tell all staff about a new, rescheduled or cancelled calendar event."""
    school = event.school
    staff = User.objects.filter(
        school=school,
        role__in=[User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF],
    )
    when = f"{event.start_date:%d %b %Y}"
    if event.end_date and event.end_date != event.start_date:
        when += f" → {event.end_date:%d %b %Y}"
    label = f"{event.get_event_type_display()} · {when}"
    if deleted:
        title, body = (
            f"Event cancelled: {event.title}",
            f"{label} — removed from the school calendar.",
        )
        dedupe_key = f"event-deleted:{event.pk}"
    elif updated:
        title, body = (
            f"Event updated: {event.title}",
            f"{label} — details changed; check the school calendar.",
        )
        # Only re-notify when the schedule actually changed.
        dedupe_key = f"event-schedule:{event.pk}:{event.start_date}:{event.end_date}:{event.event_type}"
    else:
        title, body = (
            f"New event: {event.title}",
            f"{label} — added to the school calendar.",
        )
        dedupe_key = f"event-created:{event.pk}"
    return notify(
        school, staff,
        title=title, body=body,
        kind=Notification.Kind.EVENT,
        link='/academics/calendar/',
        actor=actor,
        dedupe_key=dedupe_key,
    )


def notify_election_closed(election, *, actor=None):
    """Voting closed — tell admins and the returning officer to tally."""
    recipients = list(
        User.objects.filter(school=election.school, role=User.Role.ADMIN)
    )
    officer = election.returning_officer
    if officer and getattr(officer, 'user', None):
        recipients.append(officer.user)
    return notify(
        election.school, recipients,
        title=f"Voting closed: {election.title}",
        body="Balloting has ended — tally the results and declare winners from the election detail page.",
        kind=Notification.Kind.ELECTION,
        link=f'/elections/{election.pk}/results/', actor=actor,
        dedupe_key=f"election-closed:{election.pk}",
    )


def notify_election_declared(election, *, actor=None):
    """Results declared — inform all staff; admins/officer get a results link."""
    staff = list(
        User.objects.filter(
            school=election.school,
            role__in=[User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF],
        )
    )
    # Results page is admin-only — only admins get the link.
    officers = [u for u in staff if u.role == User.Role.ADMIN]

    sent = notify(
        election.school, officers,
        title=f"Election results declared: {election.title}",
        body="Winners have been declared — view the official results.",
        kind=Notification.Kind.ELECTION,
        link=f'/elections/{election.pk}/results/', actor=actor,
        dedupe_key=f"election-declared:{election.pk}",
    )
    sent += notify(
        election.school, [u for u in staff if u not in officers],
        title=f"Election results declared: {election.title}",
        body="The election has concluded and winners have been officially declared.",
        kind=Notification.Kind.ELECTION, actor=actor,
        dedupe_key=f"election-declared:{election.pk}",
    )
    return sent


def purge_old_notifications(*, days=14, school=None):
    """Delete notifications older than ``days`` days. Returns rows deleted."""
    qs = Notification.objects.filter(
        created_at__lt=timezone.now() - timedelta(days=days)
    )
    if school is not None:
        qs = qs.filter(school=school)
    return qs.delete()[0]
