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


class ParentListPdfTests(TestCase):
    """FB-2026-00183 — parents list PDF scoped to school / grade / stream."""

    def setUp(self):
        self.school = School.objects.create(
            name='Pdf School', code='PDF183', is_paid=True,
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@pdf183', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.g7 = GradeDefinition.objects.create(school=self.school, name='Grade 7', sequence=7)
        self.g8 = GradeDefinition.objects.create(school=self.school, name='Grade 8', sequence=8)
        self.east = StreamDefinition.objects.create(school=self.school, grade=self.g7, name='East')
        self.west = StreamDefinition.objects.create(school=self.school, grade=self.g7, name='West')
        self.ann = Student.objects.create(
            school=self.school, grade=self.g7, stream=self.east,
            first_name='Ann', last_name='East', admission_number='1',
            guardian_phone='0712 345 678')
        self.ben = Student.objects.create(
            school=self.school, grade=self.g7, stream=self.west,
            first_name='Ben', last_name='West', admission_number='2')
        self.cara = Student.objects.create(
            school=self.school, grade=self.g8,
            first_name='Cara', last_name='Eight', admission_number='3')
        other = School.objects.create(
            name='Other', code='OTH183', approval_status=School.ApprovalStatus.APPROVED)
        self.other_grade = GradeDefinition.objects.create(school=other, name='Grade 7', sequence=7)
        Student.objects.create(school=other, grade=self.other_grade,
                               first_name='Zed', last_name='Leak', admission_number='9')
        self.client.force_login(self.admin)

    def _names(self, scope):
        from portal.views import _parent_pdf_scope
        qs, label = _parent_pdf_scope(self.school, scope)
        return {s.first_name for s in qs}, label

    def test_scope_filters_are_tenant_scoped(self):
        self.assertEqual(self._names(''), ({'Ann', 'Ben', 'Cara'}, 'Whole School'))
        self.assertEqual(self._names(f'g{self.g7.pk}'), ({'Ann', 'Ben'}, 'Grade 7'))
        self.assertEqual(self._names(f's{self.east.pk}'), ({'Ann'}, 'Grade 7 EAST'))
        # Another school's grade id falls back to this school only.
        names, label = self._names(f'g{self.other_grade.pk}')
        self.assertNotIn('Zed', names)
        self.assertEqual(label, 'Whole School')

    def test_pdf_download_draws_letterhead_with_watermark(self):
        from unittest import mock
        from portal import views as portal_views
        real_header = portal_views._draw_timetable_branding_header
        with mock.patch.object(portal_views, '_draw_timetable_branding_header') as header:
            header.side_effect = real_header
            with mock.patch('portal.views.draw_school_logo_watermark') as wm:
                resp = self.client.get(
                    reverse('portal:parent_list_pdf') + f'?scope=s{self.east.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertIn('Grade_7_EAST', resp['Content-Disposition'])
        self.assertTrue(header.called)
        self.assertFalse(header.call_args.kwargs.get('include_logo', True))
        self.assertTrue(wm.called)

    def test_parent_list_page_offers_pdf_scopes(self):
        resp = self.client.get(reverse('portal:parent_list'))
        self.assertContains(resp, reverse('portal:parent_list_pdf'))
        self.assertContains(resp, f'value="g{self.g7.pk}"')
        self.assertContains(resp, f'value="s{self.west.pk}"')

    def test_pdf_requires_admin(self):
        teacher = User.objects.create_user(
            username='teacher@pdf183', password='password',
            role=User.Role.TEACHER, school=self.school)
        self.client.force_login(teacher)
        resp = self.client.get(reverse('portal:parent_list_pdf'))
        self.assertNotEqual(resp.status_code, 200)
