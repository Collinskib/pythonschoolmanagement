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


class DashboardActivityFeedTests(TestCase):
    """The /dashboard/activity/ feed mirrors dashboard_view's role guards:
    parents and support staff have their own dashboards and must not read
    the school-wide audit feed."""

    def setUp(self):
        self.school = School.objects.create(
            name="Feed School", code="LOG003",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.log = ActivityLog.objects.create(
            school=self.school, actor_name="Admin",
            action="POST /students/add/", category="CREATE",
        )
        self.url = reverse('portal:dashboard_activity')

    def _user(self, username, role):
        return User.objects.create_user(
            username=username, password="password",
            role=role, school=self.school,
        )

    def _get(self, user):
        self.client.force_login(user)
        return self.client.get(self.url)

    def test_admin_and_teacher_can_read_feed(self):
        for role in (User.Role.ADMIN, User.Role.TEACHER):
            resp = self._get(self._user(
                "{}@log003".format(role.lower()), role))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "POST /students/add/")

    def test_feed_is_scoped_to_own_school(self):
        other = School.objects.create(
            name="Other", code="LOG004",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        ActivityLog.objects.create(
            school=other, actor_name="Other", action="SECRET /other/",
        )
        resp = self._get(self._user("scoped@log003", User.Role.ADMIN))
        self.assertNotContains(resp, "SECRET /other/")

    def test_parent_cannot_read_feed(self):
        resp = self._get(self._user("parent@log003", User.Role.PARENT))
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn(b"POST /students/add/", resp.content)

    def test_support_staff_cannot_read_feed(self):
        resp = self._get(self._user("ops@log003", User.Role.SUPPORT_STAFF))
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn(b"POST /students/add/", resp.content)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login/', resp.url)
