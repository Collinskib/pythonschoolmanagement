"""Regression tests for FB-2027-00001 — dashboard Finance panel placement."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import Book, Borrowing, School, Student, TeacherProfile, User


class DashboardFinancePlacementTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Placement School', code='FB271',
            approval_status=School.ApprovalStatus.APPROVED, is_paid=True,
        )
        self.admin = User.objects.create_user(
            username='admin@fb271', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.student = Student.objects.create(
            school=self.school, first_name='Jane', last_name='Wanjiku',
            admission_number='FB27001',
        )
        self.book = Book.objects.create(
            school=self.school, title='Things Fall Apart', author='Chinua Achebe',
        )
        Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.localdate() + timedelta(days=7),
            status=Borrowing.Status.ISSUED,
        )
        teacher_user = User.objects.create_user(
            username='teacher@fb271', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        TeacherProfile.objects.create(
            school=self.school, user=teacher_user,
            first_name='Mary', last_name='Cherono',
        )
        self.client.force_login(self.admin)

    def test_finance_panel_is_rendered_below_library_card(self):
        response = self.client.get(reverse('portal:dashboard'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        library_pos = content.index('aria-label="Library"')
        finance_pos = content.index('aria-label="Finance overview"')
        self.assertLess(
            library_pos, finance_pos,
            'Finance overview should be emitted after the Library card on the dashboard',
        )
