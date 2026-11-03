from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import (
    School, Student, Book, Borrowing, TeacherProfile, SchoolBranding,
)

User = get_user_model()


class BorrowingLetterTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Lib School", code="LIB001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@lib001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM200",
        )
        self.other_student = Student.objects.create(
            school=self.school, first_name="Peter", last_name="Kamau",
            admission_number="ADM201",
        )
        self.book_a = Book.objects.create(
            school=self.school, title="Things Fall Apart", author="Chinua Achebe",
        )
        self.book_b = Book.objects.create(
            school=self.school, title="The River and the Source", author="Margaret Ogola",
        )
        self.book_c = Book.objects.create(
            school=self.school, title="Betrayal in the City", author="Francis Imbuga",
        )
        today = timezone.now().date()
        self.b1 = Borrowing.objects.create(
            school=self.school, book=self.book_a, student=self.student,
            due_date=today - timedelta(days=10), status=Borrowing.Status.OVERDUE,
        )
        self.b2 = Borrowing.objects.create(
            school=self.school, book=self.book_b, student=self.student,
            due_date=today + timedelta(days=5), status=Borrowing.Status.ISSUED,
        )
        # A returned borrowing — must NOT appear on the outstanding list.
        Borrowing.objects.create(
            school=self.school, book=self.book_c, student=self.student,
            due_date=today - timedelta(days=30), status=Borrowing.Status.RETURNED,
            return_date=today - timedelta(days=20),
        )
        # Another student's overdue book — must NOT appear either.
        Borrowing.objects.create(
            school=self.school, book=self.book_c, student=self.other_student,
            due_date=today - timedelta(days=3), status=Borrowing.Status.OVERDUE,
        )
        self.client.login(username="admin@lib001", password="password")

    def test_single_book_letter(self):
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'OVERDUE LIBRARY BOOK')
        self.assertContains(resp, 'Things Fall Apart')
        self.assertNotContains(resp, 'The River and the Source')
        self.assertContains(resp, 'Include all outstanding books')

    def test_letter_includes_all_outstanding(self):
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]) + '?all=1')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'OUTSTANDING LIBRARY BOOKS')
        self.assertContains(resp, 'Things Fall Apart')
        self.assertContains(resp, 'The River and the Source')
        # Returned + other students' books excluded
        self.assertNotContains(resp, 'Betrayal in the City')
        self.assertContains(resp, 'This book only')

    def test_signatures_auto_placed_when_available(self):
        # Librarian = printing admin's teacher profile signature
        TeacherProfile.objects.create(
            school=self.school, user=self.admin,
            first_name="Amina", last_name="Otieno",
            signature='signatures/librarian.png',
        )
        SchoolBranding.objects.create(
            school=self.school, head_name="Dr. Kamau",
            head_signature='signatures/heads/head.png',
            school_stamp='stamps/stamp.png',
        )
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]))
        self.assertContains(resp, 'signatures/librarian.png')
        self.assertContains(resp, 'signatures/heads/head.png')
        self.assertContains(resp, 'stamps/stamp.png')

    def test_letter_without_signatures_still_renders(self):
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'class="sig-img"')
