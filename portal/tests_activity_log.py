from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import School, ActivityLog

User = get_user_model()


class ActivityLogPurgeTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Log School", code="LOG001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@log001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.old_log = ActivityLog.objects.create(
            school=self.school, user=self.admin,
            actor_name="Admin", action="Old action",
        )
        ActivityLog.objects.filter(pk=self.old_log.pk).update(
            created_at=timezone.now() - timedelta(days=8)
        )
        self.new_log = ActivityLog.objects.create(
            school=self.school, user=self.admin,
            actor_name="Admin", action="Fresh action",
        )
        # An old log belonging to a different school must survive.
        self.other_school = School.objects.create(
            name="Other School", code="LOG002",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.other_log = ActivityLog.objects.create(
            school=self.other_school, action="Other school action",
        )
        ActivityLog.objects.filter(pk=self.other_log.pk).update(
            created_at=timezone.now() - timedelta(days=30)
        )
        self.client.login(username="admin@log001", password="password")

    def test_purge_deletes_only_old_logs_for_own_school(self):
        resp = self.client.post(
            reverse('portal:activity_logs'), {'action': 'purge_old'}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ActivityLog.objects.filter(pk=self.old_log.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(pk=self.new_log.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(pk=self.other_log.pk).exists())

    def test_non_admin_cannot_purge(self):
        teacher = User.objects.create_user(
            username="t@log001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.login(username="t@log001", password="password")
        self.client.post(reverse('portal:activity_logs'), {'action': 'purge_old'})
        self.assertTrue(ActivityLog.objects.filter(pk=self.old_log.pk).exists())
