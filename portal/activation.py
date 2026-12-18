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
from .notifications import notify


def record_activation_event(school, event_type, *, actor=None, metadata=None):
    """Record a first-time activation milestone. Returns (event, created)."""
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


def check_activation(school, *, actor=None):
    """Record ACTIVATED once the first teacher and first learner both exist."""
    if not activation_status(school)['activated']:
        return None, False
    event, created = record_activation_event(
        school, ActivationEvent.EventType.ACTIVATED, actor=actor,
    )
    # Activation is intentionally recorded without creating a notification.
    # Teacher/student creation is often part of a larger setup/import flow, and
    # an immediate bell notification would be noise; the dashboard checklist
    # already reflects completion and the metrics event remains available.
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
    """Send idempotent 24h/48h activation reminders to approved schools.

    Returns (notifications_created, schools_checked). Email delivery is
    best-effort and only attempted when the corresponding in-app reminder is
    newly created, so repeated cron runs do not spam the school.
    """
    now = now or timezone.now()
    sent = 0
    checked = 0
    schools = School.objects.filter(
        approval_status=School.ApprovalStatus.APPROVED,
    ).order_by('id')

    for school in schools.iterator():
        status = activation_status(school)
        if status['activated']:
            continue
        checked += 1
        started = _activation_start(school)
        age = now - started
        admins = User.objects.filter(
            school=school, role=User.Role.ADMIN, is_active=True,
        )

        if not status['has_teacher'] and age >= timedelta(hours=24):
            created = notify(
                school,
                admins,
                title='Add your first teacher',
                body='Your school is approved but does not have a teacher yet. Add the first teacher to continue activation.',
                kind=Notification.Kind.GENERIC,
                link='/teachers/add/',
                dedupe_key=f'onboarding-no-teacher-24h-{school.pk}',
            )
            sent += created
            if created:
                _send_service_email(
                    school,
                    f'Next step for {school.name}: add your first teacher',
                    (
                        f'{school.name} is approved on Mwalimu Ease, but no teacher has been added yet.\n\n'
                        'Sign in and use the dashboard activation checklist to add your first teacher, then add or import learners.'
                    ),
                )

        if not status['has_student'] and age >= timedelta(hours=48):
            created = notify(
                school,
                admins,
                title='Add or import your first learners',
                body='Your school does not have learners yet. Add one learner, upload the Excel register, or scan a paper register.',
                kind=Notification.Kind.GENERIC,
                link='/students/bulk-upload/',
                dedupe_key=f'onboarding-no-students-48h-{school.pk}',
            )
            sent += created
            if created:
                _send_service_email(
                    school,
                    f'Next step for {school.name}: add learners',
                    (
                        f'{school.name} is approved on Mwalimu Ease, but no learners have been added yet.\n\n'
                        'You can add one learner, upload the Excel student register, or scan a paper register from the dashboard activation checklist.'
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
    teachers = count(ActivationEvent.EventType.FIRST_TEACHER)
    students = count(ActivationEvent.EventType.FIRST_STUDENT)
    activated = count(ActivationEvent.EventType.ACTIVATED)

    delays = []
    within_24h = within_7d = 0
    empty_after_7d = 0
    backfilled_activations = 0
    now = timezone.now()
    for school in schools:
        registered_row = events.get((school.id, ActivationEvent.EventType.SCHOOL_REGISTERED))
        registered = registered_row['created_at'] if registered_row else school.created_at
        activated_row = events.get((school.id, ActivationEvent.EventType.ACTIVATED))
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
        'timed_activations': len(delays),
        'backfilled_activations_excluded_from_timing': backfilled_activations,
        'median_hours_registration_to_activation': round(median(delays) / 3600, 1) if delays else None,
        'inactive_after_7d': empty_after_7d,
        'acquisition_sources': top_rows(acquisition_sources),
        'acquisition_landing_paths': top_rows(acquisition_landings),
    }
