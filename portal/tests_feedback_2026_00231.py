"""Regression tests for FB-2026-00231 — structured learner name capture."""

from django.test import TestCase
from django.urls import reverse

from portal.models import GradeDefinition, School, StreamDefinition, Student, User


class StudentNameCaptureTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Name School', code='NM231',
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username='admin@nm231', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.client.force_login(self.admin)

    def _payload(self, **overrides):
        payload = {
            'first_name': 'Baraka',
            'second_name': 'Kimani',
            'surname': 'Njoroge',
            'gender': 'M',
            'admission_number': 'NM001',
            'stream': str(self.stream.id),
        }
        payload.update(overrides)
        return payload

    def test_add_page_captures_required_second_name_and_optional_surname(self):
        resp = self.client.get(reverse('portal:add_student'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="second_name"')
        self.assertContains(resp, 'name="surname"')
        self.assertContains(resp, 'Student Second Name')
        self.assertContains(resp, 'Surname (Optional)')

    def test_add_student_combines_second_name_and_optional_surname(self):
        resp = self.client.post(reverse('portal:add_student'), self._payload())
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(school=self.school, admission_number='NM001')
        self.assertEqual(student.first_name, 'Baraka')
        self.assertEqual(student.last_name, 'Kimani Njoroge')

    def test_first_and_second_names_are_required_server_side(self):
        for field, admission_number in (('first_name', 'NM002'), ('second_name', 'NM003')):
            with self.subTest(field=field):
                payload = self._payload(**{field: '', 'admission_number': admission_number})
                resp = self.client.post(reverse('portal:add_student'), payload)
                self.assertEqual(resp.status_code, 302)
                self.assertFalse(Student.objects.filter(school=self.school, admission_number=admission_number).exists())

    def test_surname_is_optional(self):
        payload = self._payload(surname='', admission_number='NM004')
        resp = self.client.post(reverse('portal:add_student'), payload)
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(school=self.school, admission_number='NM004')
        self.assertEqual(student.last_name, 'Kimani')

    def test_legacy_last_name_post_remains_accepted(self):
        payload = self._payload(second_name='', surname='', last_name='Kimani', admission_number='NM005')
        resp = self.client.post(reverse('portal:add_student'), payload)
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(school=self.school, admission_number='NM005')
        self.assertEqual(student.last_name, 'Kimani')

    def test_edit_page_splits_stored_second_name_and_surname(self):
        student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Ann', last_name='Chebet Njeri', admission_number='NM006',
        )
        resp = self.client.get(reverse('portal:edit_student', args=[student.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="second_name" value="Chebet"')
        self.assertContains(resp, 'name="surname" value="Njeri"')

    def test_edit_student_combines_second_name_and_optional_surname(self):
        student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Ann', last_name='Chebet', admission_number='NM007',
        )
        resp = self.client.post(reverse('portal:edit_student', args=[student.id]), {
            'first_name': 'Ann',
            'second_name': 'Chebet',
            'surname': 'Njeri',
            'gender': 'F',
            'admission_number': 'NM007',
            'stream': str(self.stream.id),
        })
        self.assertEqual(resp.status_code, 302)
        student.refresh_from_db()
        self.assertEqual(student.last_name, 'Chebet Njeri')
