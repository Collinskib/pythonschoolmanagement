"""Send Darasa reminders — run from cron (e.g. every 15 min).

    venv/bin/python manage.py darasa_reminders

Covers (blueprint §11):
- Session starting soon → notify class parents + teacher (in-app).
- Assignment due in <24h with no submission → learner bell alert (computed
  feed covers it; here we push a parent copy for due-tomorrow tasks).
- Scheduled notes/units/recordings that came due → release_due handles on
  page load; this command forces it for offline delivery anyway.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from portal.models import Notification, School, User
from portal.notifications import notify

from darasa.access import module_available
from darasa.models import Assignment, VcSession
from darasa.services import (
    ensure_spaces, missing_students, notify_session, release_due,
)


class Command(BaseCommand):
    help = 'Darasa: release scheduled content + send session/task reminders.'

    def handle(self, *args, **opts):
        now = timezone.now()
        total = 0
        for school in School.objects.filter(is_paid=True, is_active=True):
            if not module_available(school):
                continue
            ensure_spaces(school)
            release_due(school, now)

            # Sessions starting within 45 min — remind (dedupe keyed per send)
            soon = now + timedelta(minutes=45)
            for s in VcSession.objects.filter(
                    school=school, status=VcSession.Status.SCHEDULED,
                    start_at__lte=soon, start_at__gte=now):
                total += notify_session(s, 'reminder')

            # Tasks due tomorrow — parent copy
            horizon = now + timedelta(hours=24)
            for a in Assignment.objects.filter(
                    school=school, status='PUBLISHED',
                    due_at__lte=horizon, due_at__gte=now):
                missing = missing_students(a)
                if not missing:
                    continue
                parents = User.objects.filter(
                    school=school, role=User.Role.PARENT,
                    children_links__student__in=missing,
                    children_links__is_verified=True)
                total += notify(
                    school, parents,
                    title=f'Darasa task due: {a.item.title}',
                    body=(f'Due {a.due_at:%a %d %b %H:%M} — '
                          'a gentle reminder at home helps.'),
                    kind=Notification.Kind.ASSESSMENT_DEADLINE,
                    link='/darasa/parent/',
                    dedupe_key=f'darasa-due-{a.pk}-{a.due_at.date()}')

        self.stdout.write(self.style.SUCCESS(
            f'darasa_reminders: {total} notification(s) sent'))
