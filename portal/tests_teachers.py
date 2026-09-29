import base64

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import School, TeacherProfile

User = get_user_model()

# 1x1 transparent PNG
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class TeacherSignaturesTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Sig School", code="SIG001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@sig001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, first_name="Baraka", last_name="Mwangi",
        )

    def test_admin_can_view_signatures_page(self):
        self.client.login(username="admin@sig001", password="password")
        resp = self.client.get(reverse('portal:teacher_signatures'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Baraka Mwangi')
        self.assertContains(resp, 'Not set')

    def test_signature_draw_save_and_remove(self):
        # File upload is not accepted — only a drawn (base64) signature.
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.login(username="admin@sig001", password="password")

        resp = self.client.post(reverse('portal:teacher_signatures'), {
            'teacher_id': self.teacher.pk,
            'signature': SimpleUploadedFile('sig.png', _PNG, content_type='image/png'),
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.signature)

        data_url = "data:image/png;base64," + base64.b64encode(_PNG).decode()
        resp = self.client.post(reverse('portal:teacher_signatures'), {
            'teacher_id': self.teacher.pk,
            'signature_base64': data_url,
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.signature)

        resp = self.client.post(reverse('portal:teacher_signatures'), {
            'teacher_id': self.teacher.pk,
            'action': 'remove',
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.signature)

    def test_non_admin_denied(self):
        other = User.objects.create_user(
            username="t@sig001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.login(username="t@sig001", password="password")
        resp = self.client.get(reverse('portal:teacher_signatures'))
        self.assertEqual(resp.status_code, 302)
