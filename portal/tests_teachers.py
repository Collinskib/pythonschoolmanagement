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


class ClassTeachersRegistryTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Class Teacher School", code="CT001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@ct001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.class_teacher = TeacherProfile.objects.create(
            school=self.school, first_name="Alice", last_name="Class",
            is_class_teacher=True,
        )
        self.other_teacher = TeacherProfile.objects.create(
            school=self.school, first_name="Brian", last_name="Plain",
        )
        self.client.login(username="admin@ct001", password="password")

    def test_registry_has_class_teacher_tab_and_download_link(self):
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-filter="class-teachers"')
        self.assertContains(resp, 'Download class teachers only')
        self.assertContains(resp, 'data-class-teacher="1"', count=1)
        self.assertContains(resp, 'data-class-teacher="0"', count=1)

    def test_class_teachers_pdf_includes_only_class_teachers(self):
        from unittest.mock import patch
        from django.http import HttpResponse

        captured = {}

        def fake_pdf(request, title, headers, rows, filename, col_widths=None):
            captured.update(title=title, rows=rows, filename=filename)
            return HttpResponse(b'pdf', content_type='application/pdf')

        with patch('portal.views._branded_register_pdf', side_effect=fake_pdf):
            resp = self.client.get(reverse('portal:teachers_list_pdf') + '?class_teachers=1')

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured['title'], 'CLASS TEACHERS LIST')
        self.assertEqual(captured['filename'], 'Class_Teachers_List_CT001.pdf')
        names = [row[1] for row in captured['rows']]
        self.assertEqual(names, ['Alice Class'])

    def test_full_staff_pdf_still_includes_all_teachers(self):
        from unittest.mock import patch
        from django.http import HttpResponse

        captured = {}

        def fake_pdf(request, title, headers, rows, filename, col_widths=None):
            captured.update(title=title, rows=rows, filename=filename)
            return HttpResponse(b'pdf', content_type='application/pdf')

        with patch('portal.views._branded_register_pdf', side_effect=fake_pdf):
            resp = self.client.get(reverse('portal:teachers_list_pdf'))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured['title'], 'TEACHING STAFF LIST')
        names = [row[1] for row in captured['rows']]
        self.assertEqual(names, ['Alice Class', 'Brian Plain'])
