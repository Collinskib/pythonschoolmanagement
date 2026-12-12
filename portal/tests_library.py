from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import (
    School, Student, Book, Borrowing, Fine, TeacherProfile, SchoolBranding,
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

    def test_letter_shows_school_logo_watermark(self):
        # FB-2026-00151 — generated letters carry the school logo as a
        # faint centred watermark.
        SchoolBranding.objects.create(
            school=self.school, logo='branding/logo.png',
        )
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]))
        self.assertContains(resp, 'watermark-logo')
        self.assertContains(resp, 'branding/logo.png')

    def test_letter_without_signatures_still_renders(self):
        resp = self.client.get(reverse('portal:borrowing_letter', args=[self.b1.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'class="sig-img"')


class ManualLibraryLetterTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Lib School", code="LIB001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.other_school = School.objects.create(
            name="Other School", code="LIB002",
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
        self.teacher_user = User.objects.create_user(
            username="teacher@lib001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.teacher_user,
            first_name="Moses", last_name="Kiptoo",
        )
        self.book_a = Book.objects.create(
            school=self.school, title="Things Fall Apart", author="Chinua Achebe",
        )
        self.book_b = Book.objects.create(
            school=self.school, title="Betrayal in the City", author="Francis Imbuga",
        )
        today = timezone.now().date()
        # Student's overdue circulation book — appears with add_system_books.
        self.b1 = Borrowing.objects.create(
            school=self.school, book=self.book_a, student=self.student,
            due_date=today - timedelta(days=10), status=Borrowing.Status.OVERDUE,
        )
        # Returned — must not appear.
        Borrowing.objects.create(
            school=self.school, book=self.book_b, student=self.student,
            due_date=today - timedelta(days=30), status=Borrowing.Status.RETURNED,
            return_date=today - timedelta(days=20),
        )
        # Another school's student — must never be addressable.
        self.outsider = Student.objects.create(
            school=self.other_school, first_name="Out", last_name="Sider",
            admission_number="ADM999",
        )
        self.client.login(username="admin@lib001", password="password")
        self.url = reverse('portal:library_letter')

    def _post(self, **overrides):
        data = {
            'borrower_type': 'student',
            'student_id': str(self.student.pk),
            'book_title': ['Kipepeo Science Grade 8'],
            'book_author': ['J. Mwangi'],
            'book_isbn': ['978-1234'],
            'book_issued': ['2026-09-01'],
            'book_due': ['2026-10-01'],
            'book_status': ['OVERDUE'],
        }
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_get_renders_form(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Outstanding Book Letters')
        self.assertContains(resp, 'name="book_title"')
        self.assertContains(resp, 'Letters')

    def test_student_letter_with_manual_books(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Jane Wanjiku')
        self.assertContains(resp, 'Adm No: ADM200')
        self.assertContains(resp, 'OUTSTANDING LIBRARY BOOKS')
        self.assertContains(resp, 'Kipepeo Science Grade 8')
        self.assertContains(resp, 'J. Mwangi')
        self.assertContains(resp, '978-1234')
        self.assertContains(resp, 'LIB/MAN-')
        self.assertContains(resp, 'New letter')
        # System borrowings are NOT merged unless asked.
        self.assertNotContains(resp, 'Things Fall Apart')

    def test_teacher_letter(self):
        resp = self._post(borrower_type='teacher', teacher_id=str(self.teacher.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Moses Kiptoo')
        self.assertContains(resp, 'Teaching Staff')

    def test_freeform_borrower(self):
        resp = self._post(
            borrower_type='other', student_id='',
            manual_name='Parent of Jane Wanjiku', manual_detail='Grade 8 East',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Parent of Jane Wanjiku')
        self.assertContains(resp, 'Grade 8 East')

    def test_add_system_books_merges_circulation(self):
        resp = self._post(add_system_books='1')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Kipepeo Science Grade 8')
        self.assertContains(resp, 'Things Fall Apart')
        # Returned book excluded.
        self.assertNotContains(resp, 'Betrayal in the City')

    def test_custom_ref_used(self):
        resp = self._post(letter_ref='LIB/OCT/042')
        self.assertContains(resp, 'LIB/OCT/042')

    def test_missing_borrower_rerenders_form(self):
        resp = self._post(student_id='')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Pick a student or teacher')

    def test_missing_book_title_rerenders_form(self):
        resp = self._post(book_title=[''])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Add at least one book title')

    def test_blank_rows_are_skipped(self):
        resp = self._post(
            book_title=['Kipepeo Science Grade 8', ''],
            book_author=['', ''], book_isbn=['', ''],
            book_issued=['', ''], book_due=['', ''],
            book_status=['OVERDUE', 'OVERDUE'],
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'OUTSTANDING LIBRARY BOOKS (1)')

    def test_other_school_student_rejected(self):
        resp = self._post(student_id=str(self.outsider.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Pick a student or teacher')

    def test_non_library_user_denied(self):
        self.client.login(username="teacher@lib001", password="password")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)


class LibraryOverviewReportTests(TestCase):
    """FB-2026-00192 — the Library Reports tab produces a school-scoped
    overview page and branded PDF export."""

    def setUp(self):
        self.school = School.objects.create(
            name="Report Lib School", code="LIB192",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.other_school = School.objects.create(
            name="Other Lib School", code="LIB193",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@lib192", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM192",
        )
        self.book = Book.objects.create(
            school=self.school, title="Things Fall Apart", author="Chinua Achebe",
            total_copies=3, available_copies=2, location="Shelf A1",
        )
        self.foreign_book = Book.objects.create(
            school=self.other_school, title="Foreign Library Book", author="Outsider",
        )
        today = timezone.now().date()
        self.borrowing = Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=today - timedelta(days=4), status=Borrowing.Status.OVERDUE,
        )
        Fine.objects.create(
            school=self.school, borrowing=self.borrowing, amount=40,
            reason="4 overdue days",
        )
        self.client.force_login(self.admin)

    def test_reports_query_renders_overview(self):
        resp = self.client.get(reverse('portal:book_list') + '?reports=1')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Library Overview Report')
        self.assertContains(resp, 'Librarian introduction')
        self.assertContains(resp, 'Things Fall Apart')
        self.assertContains(resp, 'Jane Wanjiku')
        self.assertContains(resp, 'KES 40.00')
        self.assertContains(resp, 'How the library sections fit together')
        self.assertContains(resp, reverse('portal:library_report_pdf'))
        self.assertNotContains(resp, 'Foreign Library Book')

    def test_dedicated_reports_route_uses_reports_tab(self):
        resp = self.client.get(reverse('portal:library_reports'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Library Reports')
        self.assertContains(resp, 'Complete circulation record')

    def test_pdf_export_returns_branded_pdf(self):
        resp = self.client.get(reverse('portal:library_report_pdf'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('Library_Report_LIB192.pdf', resp['Content-Disposition'])
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_non_library_user_denied(self):
        teacher_user = User.objects.create_user(
            username="teacher@lib192", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.force_login(teacher_user)
        resp = self.client.get(reverse('portal:library_reports'))
        self.assertEqual(resp.status_code, 302)
