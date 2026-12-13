from django.test import TestCase
from django.urls import reverse

from portal.models import School, User


class RankingsMobileScrollTests(TestCase):
    """FB-2026-00204 — touch scrolling must not trigger sticky hover motion
    or repaint-heavy glass effects on the merit-list page."""

    def setUp(self):
        self.school = School.objects.create(
            name='Rankings School', code='RNK204',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@rnk204', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.client.force_login(self.admin)

    def test_glass_card_hover_motion_is_gated_to_precise_hover_devices(self):
        resp = self.client.get(reverse('portal:view_rankings'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()

        self.assertIn(
            'transition: box-shadow 0.4s cubic-bezier(0.16, 1, 0.3, 1), '
            'transform 0.4s cubic-bezier(0.16, 1, 0.3, 1);', content)
        hover_start = content.index('@media (hover: hover) and (pointer: fine)')
        hover_end = content.index('@media (hover: none), (pointer: coarse)', hover_start)
        hover_block = content[hover_start:hover_end]
        self.assertIn('.glass-card:hover', hover_block)
        self.assertIn('transform: translateY(-2px);', hover_block)

    def test_coarse_pointer_devices_use_non_blurring_cards(self):
        resp = self.client.get(reverse('portal:view_rankings'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()

        coarse_start = content.index('@media (hover: none), (pointer: coarse)')
        coarse_end = content.index('/* ── Custom Scrollbar ── */', coarse_start)
        coarse_block = content[coarse_start:coarse_end]
        self.assertIn('backdrop-filter: none;', coarse_block)
        self.assertIn('-webkit-backdrop-filter: none;', coarse_block)
        self.assertIn('.glass-card .blur-3xl', coarse_block)
        self.assertIn('display: none;', coarse_block)
