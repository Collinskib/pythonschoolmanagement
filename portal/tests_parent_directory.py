from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    GradeDefinition, ParentStudentLink, School, StreamDefinition, Student,
)
from portal.views import _parent_contact_rows

User = get_user_model()


class ParentDirectoryTests(TestCase):
    """FB-2026-00157 — parent/guardian SMS directory grouped by phone."""

    def setUp(self):
        self.school = School.objects.create(
            name='Directory School', code='DIR157',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@dir157', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Ann', last_name='Chebet', admission_number='201',
            guardian_phone='0712 345 678')
        self.sibling = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Ben', last_name='Chebet', admission_number='202',
            guardian_phone='0712 345 678')
        self.missing = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Cara', last_name='NoPhone', admission_number='203')
        self.client.force_login(self.admin)

    def test_contact_rows_group_siblings_and_keep_missing_visible(self):
        rows = _parent_contact_rows(self.school)
        reachable = [r for r in rows if r['phone']]
        missing = [r for r in rows if r['no_phone']]
        self.assertEqual(len(reachable), 1)
        self.assertEqual(reachable[0]['phone'], '254712345678')
        self.assertEqual(reachable[0]['student_count'], 2)
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]['students'][0]['name'], 'Cara NoPhone')

    def test_parent_account_phone_is_included(self):
        self.student.guardian_phone = ''
        self.student.save()
        parent = User.objects.create_user(
            username='0722000111', password='password',
            role=User.Role.PARENT, school=self.school,
            first_name='Mary', last_name='Guardian')
        ParentStudentLink.objects.create(
            school=self.school, parent=parent, student=self.student,
            relationship=ParentStudentLink.Relationship.MOTHER)
        rows = _parent_contact_rows(self.school)
        phones = {r['phone'] for r in rows if r['phone']}
        self.assertIn('254722000111', phones)
        row = next(r for r in rows if r['phone'] == '254722000111')
        self.assertEqual(row['display_name'], 'Mary Guardian')

    def test_parent_list_page_shows_directory_and_bulk_option(self):
        resp = self.client.get(reverse('portal:parent_list'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Parents Directory', body)
        self.assertIn('Guardian of Ann Chebet +1', body)
        self.assertIn('254712345678', body)
        self.assertIn('All reachable parent/guardian', body)
        self.assertIn('data-key="__all__"', body)
        self.assertIn('No usable phone number', body)
        self.assertIn('Cara NoPhone', body)

    def test_parent_list_requires_admin(self):
        teacher = User.objects.create_user(
            username='teacher@dir157', password='password',
            role=User.Role.TEACHER, school=self.school)
        self.client.force_login(teacher)
        resp = self.client.get(reverse('portal:parent_list'))
        self.assertEqual(resp.status_code, 302)
