import base64
import re
import zlib
from datetime import date

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import School, SchoolEvent, Notification

User = get_user_model()


def _pdf_text(response):
    """Extract readable text from a ReportLab PDF response (ASCII85 + Flate)."""
    body = response.getvalue()
    text = []
    for m in re.finditer(rb'stream\r?\n(.*?)endstream', body, re.S):
        data = m.group(1)
        if data.endswith(b'~>'):
            data = data[:-2]
        try:
            text.append(zlib.decompress(base64.a85decode(data)).decode('latin-1'))
        except Exception:
            continue
    return ' '.join(text)


class CalendarExportTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Calendar School", code="CALT1", approval_status='APPROVED',
            is_paid=True,)
        self.admin = User.objects.create_user(
            username="admin@calt", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        SchoolEvent.objects.create(
            school=self.school, title="March Event", start_date=date(2026, 3, 10),
        )
        SchoolEvent.objects.create(
            school=self.school, title="August Event", start_date=date(2026, 8, 15),
        )
        SchoolEvent.objects.create(
            school=self.school, title="Jan-Mar Event",
            start_date=date(2026, 1, 20), end_date=date(2026, 3, 5),
        )
        self.client.login(username="admin@calt", password="password")

    def test_calendar_page_renders(self):
        resp = self.client.get(reverse('portal:academic_calendar'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'cal-layout')

    def test_month_export_scope(self):
        resp = self.client.get(
            reverse('portal:calendar_export_pdf'),
            {'tab': 'calendar', 'year': 2026, 'month': 3, 'scope': 'month'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('March_2026', resp['Content-Disposition'])
        text = _pdf_text(resp)
        self.assertIn('March Event', text)
        self.assertNotIn('August Event', text)

    def test_year_export_scope(self):
        resp = self.client.get(
            reverse('portal:calendar_export_pdf'),
            {'tab': 'calendar', 'year': 2026, 'scope': 'year'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('2026_Full_Year', resp['Content-Disposition'])
        text = _pdf_text(resp)
        self.assertIn('March Event', text)
        self.assertIn('August Event', text)
        self.assertIn('Jan-Mar Event', text)

    def test_default_scope_is_month(self):
        resp = self.client.get(
            reverse('portal:calendar_export_pdf'),
            {'tab': 'calendar', 'year': 2026, 'month': 8},
        )
        text = _pdf_text(resp)
        self.assertIn('August Event', text)
        self.assertNotIn('March Event', text)


class CalendarEventNotificationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Notify School", code="CALN1", approval_status='APPROVED',
            is_paid=True,)
        self.admin = User.objects.create_user(
            username="admin@caln", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.teacher = User.objects.create_user(
            username="teacher@caln", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.login(username="admin@caln", password="password")

    def test_create_notifies_staff(self):
        self.client.post(reverse('portal:calendar_event_save'), {
            'title': 'Sports Day', 'event_type': 'SPORTS',
            'start_date': '2026-10-15',
        })
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.teacher, kind=Notification.Kind.EVENT,
                title__icontains='New event',
            ).exists()
        )
        # The actor is not notified about their own action.
        self.assertFalse(Notification.objects.filter(recipient=self.admin).exists())

    def test_update_notifies_only_on_schedule_change(self):
        ev = SchoolEvent.objects.create(
            school=self.school, title='Sports Day',
            event_type=SchoolEvent.EventType.SPORTS,
            start_date=date(2026, 10, 15),
        )
        # Title-only edit → silent
        self.client.post(reverse('portal:calendar_event_save'), {
            'event_id': ev.pk, 'title': 'Sports Day Gala',
            'event_type': 'SPORTS', 'start_date': '2026-10-15',
        })
        self.assertFalse(Notification.objects.filter(recipient=self.teacher).exists())

        # Date change → notified; repeat save of the same schedule is deduped.
        for _ in range(2):
            self.client.post(reverse('portal:calendar_event_save'), {
                'event_id': ev.pk, 'title': 'Sports Day Gala',
                'event_type': 'SPORTS', 'start_date': '2026-10-20',
            })
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.teacher, kind=Notification.Kind.EVENT,
                title__icontains='updated',
            ).count(), 1,
        )

    def test_delete_notifies_staff(self):
        ev = SchoolEvent.objects.create(
            school=self.school, title='Trip',
            event_type=SchoolEvent.EventType.TRIP,
            start_date=date(2026, 11, 1),
        )
        self.client.post(reverse('portal:calendar_event_delete', args=[ev.pk]))
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.teacher, kind=Notification.Kind.EVENT,
                title__icontains='cancelled',
            ).exists()
        )
