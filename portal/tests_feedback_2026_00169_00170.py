from django.test import TestCase
from django.urls import reverse

from portal.models import School, User


class FeedbackNavBrandingTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Nav School', code='NAV169',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@nav169', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.client.force_login(self.admin)

    def _nav_html(self):
        resp = self.client.get(reverse('portal:upgrade'))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_student_payments_subtitle_is_learner_pro_subscription(self):
        html = self._nav_html()
        self.assertIn("'Student Payments':'Learner Pro subscription'", html)
        self.assertNotIn("'Student Payments':'Learner purchases'", html)

    def test_topbar_uses_mwalimu_logo_blue_not_green(self):
        html = self._nav_html()
        self.assertIn('--mw-blue-800:#003df0', html)
        self.assertIn('linear-gradient(135deg,var(--mw-blue-900)', html)
        self.assertNotIn('linear-gradient(135deg,var(--mw-green-900)', html)
