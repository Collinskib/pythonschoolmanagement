from django.test import TestCase
from django.urls import reverse

from .models import School, User


class BrochurePageTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Brochure School", code="BRC01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@brc", password="password",
            role=User.Role.ADMIN, school=self.school,
        )

    def test_anonymous_can_view(self):
        resp = self.client.get(reverse('portal:brochure'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Twelve books')

    def test_logged_in_not_redirected(self):
        # The whole point of the page: existing schools can read it too.
        self.client.login(username="admin@brc", password="password")
        resp = self.client.get(reverse('portal:brochure'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Your shelf is already stocked')

    def test_landing_still_redirects_logged_in(self):
        self.client.login(username="admin@brc", password="password")
        resp = self.client.get(reverse('portal:landing'))
        self.assertEqual(resp.status_code, 302)

    def test_referral_code_captured(self):
        resp = self.client.get(reverse('portal:brochure') + '?ref=abc123')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.client.session.get('referral_code'), 'ABC123')

    def test_sitemap_includes_brochure(self):
        resp = self.client.get('/sitemap.xml')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '/brochure/')
