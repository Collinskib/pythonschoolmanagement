"""Onboarding activation milestones, metrics and reminder helpers."""
from datetime import timedelta
from statistics import median

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import IntegrityError
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import (
    ActivationEvent, GradeDefinition, Notification, School, StreamDefinition,
    Student, TeacherProfile, User,
)
from .notifications import notify, notify_school_activated


def record_activation_event(school, event_type, *, actor=None, metadata=None):
    """Record a first-time activation milestone. Returns (event, created)."""
    if school is None:
        return None, False
    try:
        return ActivationEvent.objects.get_or_create(
            school=school,
            event_type=event_type,
            defaults={'actor': actor, 'metadata': metadata or {}},
        )
    except IntegrityError:
        # Concurrent creation/import requests can race on the unique milestone.
        return ActivationEvent.objects.get(
            school=school, event_type=event_type,
        ), False


def activation_status(school):
    """Current database-backed activation state for a school."""
    has_teacher = TeacherProfile.objects.filter(school=school).exists()
    has_student = Student.objects.filter(
        school=school, is_alumni=False, is_removed=False,
    ).exists()
    return {
        'has_teacher': has_teacher,
        'has_student': has_student,
        'activated': has_teacher and has_student,
    }


def onboarding_progress(school):
    """Current database-backed configuration and activation progress."""
    has_structure = GradeDefinition.objects.filter(school=school).exists() and StreamDefinition.objects.filter(school=school).exists()
    teacher_count = TeacherProfile.objects.filter(school=school).count()
    student_count = Student.objects.filter(
        school=school, is_alumni=False, is_removed=False,
    ).count()
    has_teacher = teacher_count > 0
    has_student = student_count > 0
    activated = has_teacher and has_student

    if school.approval_status == School.ApprovalStatus.PENDING:
        state = 'PENDING_APPROVAL'
    elif school.approval_status == School.ApprovalStatus.REJECTED:
        state = 'REJECTED'
    elif not has_structure:
        state = 'APPROVED_SETUP_REQUIRED'
    elif not activated:
        state = 'ACTIVATION_PENDING'
    else:
        state = 'ACTIVE'

    return {
        'state': state,
        'has_structure': has_structure,
        'configuration_complete': has_structure,
        'has_teacher': has_teacher,
        'has_student': has_student,
        'teacher_count': teacher_count,
        'student_count': student_count,
        'activated': activated,
    }


def record_first_post_approval_login(user):
    """Record an approved school admin's first return after approval."""
    school = getattr(user, 'school', None)
    if not school or getattr(user, 'role', None) != User.Role.ADMIN:
        return None, False
    if school.approval_status != School.ApprovalStatus.APPROVED:
        return None, False
    return record_activation_event(
        school,
        ActivationEvent.EventType.FIRST_POST_APPROVAL_LOGIN,
        actor=user,
    )


def has_returned_after_approval(school):
    """Whether an admin is known to have returned after approval.

    New events are exact. For legacy schools, fall back to an admin last_login
    at/after the recorded approval milestone so the health view remains useful
    for tenants that existed before first-return instrumentation.
    """
    if ActivationEvent.objects.filter(
        school=school,
        event_type=ActivationEvent.EventType.FIRST_POST_APPROVAL_LOGIN,
    ).exists():
        return True
    approved = ActivationEvent.objects.filter(
        school=school, event_type=ActivationEvent.EventType.SCHOOL_APPROVED,
    ).first()
    if not approved:
        return False
    last_login = User.objects.filter(
        school=school,
        role=User.Role.ADMIN,
        last_login__isnull=False,
    ).order_by('-last_login').values_list('last_login', flat=True).first()
    return bool(last_login and last_login >= approved.created_at)


def school_onboarding_health(school, *, now=None):
    """Operational onboarding health used by the platform master-school view."""
    now = now or timezone.now()
    progress = onboarding_progress(school)
    approved = ActivationEvent.objects.filter(
        school=school, event_type=ActivationEvent.EventType.SCHOOL_APPROVED,
    ).first()
    approved_at = approved.created_at if approved else None
    returned = has_returned_after_approval(school) if school.approval_status == School.ApprovalStatus.APPROVED else False
    inactive_after_7d = bool(
        school.approval_status == School.ApprovalStatus.APPROVED
        and not progress['activated']
        and approved_at
        and now - approved_at >= timedelta(days=7)
    )

    if school.approval_status == School.ApprovalStatus.PENDING:
        key, label = 'pending_approval', 'Awaiting approval'
    elif school.approval_status == School.ApprovalStatus.REJECTED:
        key, label = 'rejected', 'Rejected'
    elif progress['activated']:
        key, label = 'activated', 'Activated'
    elif not returned:
        key, label = 'never_returned', 'Approved — never returned'
    elif not progress['has_structure']:
        key, label = 'setup_incomplete', 'Configuration incomplete'
    elif not progress['has_teacher']:
        key, label = 'needs_teacher', 'Needs first teacher'
    elif not progress['has_student']:
        key, label = 'needs_student', 'Needs first learner'
    else:
        key, label = 'activation_pending', 'Activation pending'

    return {
        **progress,
        'key': key,
        'label': label,
        'returned_after_approval': returned,
        'approved_at': approved_at,
        'inactive_after_7d': inactive_after_7d,
    }


def check_activation(school, *, actor=None):
    """Record and celebrate ACTIVATED once teacher and learner both exist."""
    if not activation_status(school)['activated']:
        return None, False
    event, created = record_activation_event(
        school, ActivationEvent.EventType.ACTIVATED, actor=actor,
    )
    if created:
        notify_school_activated(school)
    return event, created


@receiver(post_save, sender=School, dispatch_uid='activation_school_events')
def school_activation_events(sender, instance, created, **kwargs):
    if created:
        record_activation_event(
            instance, ActivationEvent.EventType.SCHOOL_REGISTERED,
        )
    if instance.approval_status == School.ApprovalStatus.APPROVED:
        record_activation_event(
            instance, ActivationEvent.EventType.SCHOOL_APPROVED,
        )


def check_structure_configured(school):
    """Record structure setup only when at least one grade and stream exist."""
    if not GradeDefinition.objects.filter(school=school).exists():
        return None, False
    if not StreamDefinition.objects.filter(school=school).exists():
        return None, False
    return record_activation_event(
        school, ActivationEvent.EventType.STRUCTURE_CONFIGURED,
    )


@receiver(post_save, sender=GradeDefinition, dispatch_uid='activation_grade_structure_events')
def grade_structure_activation_event(sender, instance, created, **kwargs):
    if created:
        check_structure_configured(instance.school)


@receiver(post_save, sender=StreamDefinition, dispatch_uid='activation_stream_structure_events')
def stream_structure_activation_event(sender, instance, created, **kwargs):
    if created:
        check_structure_configured(instance.school)


@receiver(post_save, sender=TeacherProfile, dispatch_uid='activation_teacher_events')
def teacher_activation_event(sender, instance, created, **kwargs):
    if created:
        record_activation_event(
            instance.school, ActivationEvent.EventType.FIRST_TEACHER,
            actor=getattr(instance, 'user', None),
        )
        check_activation(instance.school, actor=getattr(instance, 'user', None))


@receiver(post_save, sender=Student, dispatch_uid='activation_student_events')
def student_activation_event(sender, instance, created, **kwargs):
    if created and not instance.is_alumni and not instance.is_removed:
        record_activation_event(
            instance.school, ActivationEvent.EventType.FIRST_STUDENT,
        )
        check_activation(instance.school)


def _activation_start(school):
    approved = ActivationEvent.objects.filter(
        school=school, event_type=ActivationEvent.EventType.SCHOOL_APPROVED,
    ).first()
    return approved.created_at if approved else school.created_at


def _send_service_email(school, subject, body):
    if not school.recovery_email:
        return
    try:
        EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[school.recovery_email],
        ).send(fail_silently=True)
    except Exception:
        pass


def send_onboarding_reminders(*, now=None):
    """Send idempotent state-aware onboarding lifecycle reminders.

    Returns (notifications_created, schools_checked). Email delivery is
    best-effort and only attempted when the corresponding in-app reminder is
    newly created, so repeated cron runs do not spam the school.
    """
    now = now or timezone.now()
    sent = 0
    checked = 0
    schools = School.objects.filter(
        approval_status__in=[
            School.ApprovalStatus.PENDING,
            School.ApprovalStatus.APPROVED,
        ],
    ).order_by('id')

    def remind(school, admins, key, title, body, link, email_subject, email_body):
        created = notify(
            school,
            admins,
            title=title,
            body=body,
            kind=Notification.Kind.GENERIC,
            link=link,
            dedupe_key=f'{key}-{school.pk}',
        )
        if created:
            _send_service_email(school, email_subject, email_body)
        return created

    for school in schools.iterator():
        progress = onboarding_progress(school)
        if progress['activated']:
            continue
        checked += 1
        started = _activation_start(school)
        age = now - started
        admins = User.objects.filter(
            school=school, role=User.Role.ADMIN, is_active=True,
        )

        if school.approval_status == School.ApprovalStatus.PENDING:
            if age >= timedelta(hours=24):
                sent += remind(
                    school, admins,
                    'onboarding-pending-24h',
                    'Your school is still under review',
                    'Your registration is awaiting platform approval. While you wait, download the register templates and prepare your school records.',
                    '/pending-approval/',
                    f'{school.name} is still being reviewed on Mwalimu Ease',
                    (
                        f'{school.name} is still awaiting approval on Mwalimu Ease.\n\n'
                        'Portal access remains restricted until approval is completed. While waiting, you can sign in to the pending-approval page, download the student and teacher register templates, and prepare your records.\n\n'
                        'You will receive another email once the school is approved.'
                    ),
                )
            continue

        if age < timedelta(days=7) and not progress['has_structure'] and age >= timedelta(hours=24):
            sent += remind(
                school, admins,
                'onboarding-setup-incomplete-24h',
                'Resume your school setup',
                'Your school has been approved, but academic setup is not complete. Continue exactly where you left off — you do not need to start again.',
                '/onboarding/continue/',
                f'Your Mwalimu Ease school setup is waiting for you',
                (
                    f'{school.name} has been approved, but its Mwalimu Ease setup is not yet complete.\n\n'
                    'You can continue exactly where you left off. You do not need to start again.\n\n'
                    'Complete your academic structure, including grades and streams, so that you can proceed to adding teachers and learners.\n\n'
                    'Continue setup: https://mwalimuease.com/onboarding/continue/\n\nIf you need assistance completing setup, contact Mwalimu Ease support.'
                ),
            )
        elif age >= timedelta(days=7):
            sent += remind(
                school, admins,
                'onboarding-inactive-7d',
                'Need help getting your school started?',
                'Your school is approved, but setup is not yet complete. Mwalimu Ease support can guide you through adding teachers and importing learners.',
                '/support/',
                f'Need help getting {school.name} started?',
                (
                    f'{school.name} is approved on Mwalimu Ease, but the school has not reached its initial activation milestone yet.\n\n'
                    'Our support team can guide you through configuring classes, adding teachers and importing your student register.\n\n'
                    'Continue setup: https://mwalimuease.com/onboarding/continue/\n'
                    'Get help: https://mwalimuease.com/support/\n\n'
                    'You can also reply to this email if you would like help completing setup.'
                ),
            )
        elif not progress['has_teacher'] and age >= timedelta(hours=24):
            sent += remind(
                school, admins,
                'onboarding-no-teacher-24h',
                'Add your first teacher',
                'Your school is approved but does not have a teacher yet. Start with one teacher — you can add the rest later.',
                '/teachers/add/',
                f'One important step remaining for {school.name}',
                (
                    f'{school.name} is progressing on Mwalimu Ease, but no teacher has been added yet.\n\n'
                    'Adding a teacher is an important step towards getting your school operational. You can start with just one teacher and add the rest later.\n\n'
                    'Once the teacher is registered, continue by adding or importing learners.'
                ),
            )
        elif not progress['has_student'] and age >= timedelta(hours=48):
            sent += remind(
                school, admins,
                'onboarding-no-students-48h',
                'Add or import your first learners',
                'Your school does not have learners yet. Add one learner, upload the Excel register, or scan a paper register.',
                '/students/bulk-upload/',
                f'Ready to add learners to {school.name}?',
                (
                    f'{school.name} is almost ready on Mwalimu Ease, but no learners have been added yet.\n\n'
                    'You can add learners individually or save time by uploading the student register using the Excel template. If you have an existing paper register, you can also use the scanning feature where supported.'
                ),
            )
    return sent, checked


def activation_metrics():
    """Aggregate activation funnel metrics from ActivationEvent rows."""
    schools = list(School.objects.all().order_by('id'))
    total = len(schools)
    events = {
        (row.school_id, row.event_type): {
            'created_at': row.created_at,
            'backfilled': bool((row.metadata or {}).get('backfilled')),
            'metadata': row.metadata or {},
        }
        for row in ActivationEvent.objects.all()
    }

    def count(event_type):
        return sum(1 for school in schools if (school.id, event_type) in events)

    approved = count(ActivationEvent.EventType.SCHOOL_APPROVED)
    returned = count(ActivationEvent.EventType.FIRST_POST_APPROVAL_LOGIN)
    structure = count(ActivationEvent.EventType.STRUCTURE_CONFIGURED)
    teachers = count(ActivationEvent.EventType.FIRST_TEACHER)
    students = count(ActivationEvent.EventType.FIRST_STUDENT)
    activated = count(ActivationEvent.EventType.ACTIVATED)
    teacher_started = count(ActivationEvent.EventType.TEACHER_CREATION_STARTED)
    student_started = count(ActivationEvent.EventType.STUDENT_CREATION_STARTED)
    student_import_started = count(ActivationEvent.EventType.STUDENT_IMPORT_STARTED)
    student_import_completed = count(ActivationEvent.EventType.STUDENT_IMPORT_COMPLETED)

    delays = []
    teacher_delays = []
    student_delays = []
    within_24h = within_7d = 0
    empty_after_7d = 0
    backfilled_activations = 0
    approved_cohort_7d = 0
    activated_within_7d_of_approval = 0
    now = timezone.now()

    for school in schools:
        registered_row = events.get((school.id, ActivationEvent.EventType.SCHOOL_REGISTERED))
        approved_row = events.get((school.id, ActivationEvent.EventType.SCHOOL_APPROVED))
        activated_row = events.get((school.id, ActivationEvent.EventType.ACTIVATED))
        registered = registered_row['created_at'] if registered_row else school.created_at

        if activated_row:
            if activated_row['backfilled']:
                # Legacy first-teacher/student timestamps do not exist, so the
                # migration marks those rows instead of inventing a duration.
                backfilled_activations += 1
            else:
                delay = activated_row['created_at'] - registered
                delays.append(delay.total_seconds())
                within_24h += int(delay <= timedelta(hours=24))
                within_7d += int(delay <= timedelta(days=7))
        elif now - registered >= timedelta(days=7):
            empty_after_7d += 1

        if approved_row:
            for event_type, target in (
                (ActivationEvent.EventType.FIRST_TEACHER, teacher_delays),
                (ActivationEvent.EventType.FIRST_STUDENT, student_delays),
            ):
                end_row = events.get((school.id, event_type))
                if end_row and not end_row['backfilled']:
                    delta = end_row['created_at'] - approved_row['created_at']
                    if delta.total_seconds() >= 0:
                        target.append(delta.total_seconds())

            if now - approved_row['created_at'] >= timedelta(days=7):
                approved_cohort_7d += 1
                if activated_row and not activated_row['backfilled']:
                    activation_delay = activated_row['created_at'] - approved_row['created_at']
                    if timedelta(0) <= activation_delay <= timedelta(days=7):
                        activated_within_7d_of_approval += 1

    def pct(part, whole):
        return round((part / whole) * 100, 1) if whole else 0.0

    acquisition_sources = {}
    acquisition_landings = {}
    for school in schools:
        registered_row = events.get((school.id, ActivationEvent.EventType.SCHOOL_REGISTERED))
        acquisition = ((registered_row or {}).get('metadata') or {}).get('acquisition') or {}
        source = acquisition.get('source') or 'unattributed'
        landing = acquisition.get('landing_path') or 'unattributed'
        for bucket, key in ((acquisition_sources, source), (acquisition_landings, landing)):
            row = bucket.setdefault(key, {
                'registrations': 0,
                'approved': 0,
                'first_teacher': 0,
                'first_student': 0,
                'activated': 0,
            })
            row['registrations'] += 1
            row['approved'] += int((school.id, ActivationEvent.EventType.SCHOOL_APPROVED) in events)
            row['first_teacher'] += int((school.id, ActivationEvent.EventType.FIRST_TEACHER) in events)
            row['first_student'] += int((school.id, ActivationEvent.EventType.FIRST_STUDENT) in events)
            row['activated'] += int((school.id, ActivationEvent.EventType.ACTIVATED) in events)

    for bucket in (acquisition_sources, acquisition_landings):
        for row in bucket.values():
            row['activation_rate'] = pct(row['activated'], row['registrations'])

    def top_rows(bucket):
        return dict(sorted(bucket.items(), key=lambda item: item[1]['registrations'], reverse=True)[:20])

    return {
        'schools_registered': total,
        'schools_approved': approved,
        'approval_rate': pct(approved, total),
        'schools_returned_after_approval': returned,
        'approval_to_return_rate': pct(returned, approved),
        'schools_with_structure': structure,
        'configuration_completion_rate': pct(structure, approved),
        'configuration_to_activation_rate': pct(activated, structure),
        'teacher_creation_started': teacher_started,
        'student_creation_started': student_started,
        'student_imports_started': student_import_started,
        'student_imports_completed': student_import_completed,
        'student_import_completion_rate': pct(student_import_completed, student_import_started),
        'schools_with_first_teacher': teachers,
        'teacher_conversion_from_approved': pct(teachers, approved),
        'schools_with_first_student': students,
        'student_conversion_from_approved': pct(students, approved),
        'schools_activated': activated,
        'activation_rate': pct(activated, total),
        'activated_within_24h': within_24h,
        'activated_within_24h_rate': pct(within_24h, len(delays)),
        'activated_within_7d': within_7d,
        'activated_within_7d_rate': pct(within_7d, len(delays)),
        'approved_cohort_7d': approved_cohort_7d,
        'activated_within_7d_of_approval': activated_within_7d_of_approval,
        'seven_day_activation_rate_from_approval': pct(activated_within_7d_of_approval, approved_cohort_7d),
        'timed_activations': len(delays),
        'backfilled_activations_excluded_from_timing': backfilled_activations,
        'median_hours_registration_to_activation': round(median(delays) / 3600, 1) if delays else None,
        'median_hours_approval_to_first_teacher': round(median(teacher_delays) / 3600, 1) if teacher_delays else None,
        'median_hours_approval_to_first_student': round(median(student_delays) / 3600, 1) if student_delays else None,
        'inactive_after_7d': empty_after_7d,
        'acquisition_sources': top_rows(acquisition_sources),
        'acquisition_landing_paths': top_rows(acquisition_landings),
    }
