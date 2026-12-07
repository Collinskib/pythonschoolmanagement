from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import School, TeacherProfile, SupportStaffProfile

User = get_user_model()


class StaffMessagingTests(TestCase):
    """FB-2026-00154 / FB-2026-00155 — SMS/WhatsApp compose modal on the
    staff registry (/teachers/) and support staff list (/support-staff/list/)."""

    def setUp(self):
        self.school = School.objects.create(
            name="Msg School", code="MSG001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@msg001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.teacher_user = User.objects.create_user(
            username="mwalimu@msg001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.teacher_user,
            first_name="Baraka", last_name="Mwangi", phone="0712 345 678",
        )
        self.no_phone_user = User.objects.create_user(
            username="nophone@msg001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.no_phone_teacher = TeacherProfile.objects.create(
            school=self.school, user=self.no_phone_user,
            first_name="No", last_name="Phone", phone="",
        )
        self.staff_user = User.objects.create_user(
            username="staff@msg001", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        self.staff = SupportStaffProfile.objects.create(
            school=self.school, user=self.staff_user,
            full_name="Lydia Librarian", role="Librarian",
            phone_number="0722 000 111",
        )
        self.client.force_login(self.admin)

    def test_teacher_list_shows_sms_whatsapp_modal(self):
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('staffMsgModal', body)
        self.assertIn('openStaffMsgModal', body)
        self.assertIn('staffMsgSms', body)
        self.assertIn('staffMsgWhatsApp', body)
        self.assertIn('sms:', body)
        self.assertIn('https://wa.me/', body)
        self.assertIn('Baraka Mwangi', body)
        self.assertIn('254712345678', body)
        self.assertIn('All reachable teachers', body)
        self.assertIn('value="254712345678" data-key="__all__"', body)

    def test_teacher_list_modal_skips_staff_without_phone(self):
        resp = self.client.get(reverse('portal:teacher_list'))
        body = resp.content.decode()
        # The phoneless teacher must not appear as a message target.
        self.assertNotIn('No Phone —', body)
        # openStaffMsgModal( occurs once in the Actions menu, once per
        # reachable teacher card, and once in the modal's own <script> —
        # so 3 means only the teacher WITH a phone got a card shortcut.
        self.assertEqual(body.count('openStaffMsgModal('), 3)

    def test_teacher_list_modal_hidden_for_non_admin(self):
        self.client.force_login(self.teacher_user)
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('staffMsgModal', resp.content.decode())

    def test_support_staff_list_shows_sms_whatsapp_modal(self):
        resp = self.client.get(reverse('portal:support_staff_list'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('staffMsgModal', body)
        self.assertIn('Lydia Librarian', body)
        self.assertIn('254722000111', body)
        self.assertIn('All reachable support staff', body)
        self.assertIn('openStaffMsgModal', body)

    def test_support_staff_list_requires_admin(self):
        self.client.force_login(self.teacher_user)
        resp = self.client.get(reverse('portal:support_staff_list'))
        self.assertEqual(resp.status_code, 302)
