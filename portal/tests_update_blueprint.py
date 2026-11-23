"""Tests for the update.pdf blueprint changes:
library policy engine (L1-L8), finance ledger + payment fixes (F1/F2/F8),
and timetable availability selection mode.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import (
    Availability, AvailabilityState, Book, Borrowing, BorrowPolicy, Day,
    Expense, FeeCategory, FeeStructure, Fine, GradeCategory, GradeDefinition,
    Hold, LedgerEntry, Period, School, Student, StudentFee, TeacherProfile,
    Transaction, TransportRoute,
)

User = get_user_model()


class BaseCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Blueprint School", code="BP001",
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,)
        self.admin = User.objects.create_user(
            username="admin@bp001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.client.force_login(self.admin)
        self.category = GradeCategory.objects.create(name="Junior School", code="JSS")
        GradeCategory.objects.get_or_create(name="Kindergarten", code="KINDERGARTEN")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=self.category,
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Doe",
            admission_number="BP1", grade=self.grade,
        )
        self.book = Book.objects.create(
            school=self.school, title="Test Book", author="A. Writer",
            total_copies=2, available_copies=2, price=Decimal("500"),
        )


class BorrowPolicyTests(BaseCase):
    def test_seed_defaults_creates_rules(self):
        created = BorrowPolicy.seed_defaults(self.school)
        self.assertEqual(created, 5)
        # idempotent
        self.assertEqual(BorrowPolicy.seed_defaults(self.school), 0)

    def test_resolve_specific_beats_general_and_default(self):
        BorrowPolicy.objects.create(
            school=self.school, borrower_type="STUDENT",
            grade_category=self.category, max_books=4, loan_days=21, daily_fine=5,
        )
        BorrowPolicy.objects.create(
            school=self.school, borrower_type="STUDENT",
            grade_category=None, max_books=3, loan_days=14, daily_fine=10,
        )
        pol = BorrowPolicy.for_student(self.school, self.student)
        self.assertEqual(pol.max_books, 4)
        self.assertEqual(pol.loan_days, 21)

    def test_resolve_falls_back_to_type_then_default(self):
        BorrowPolicy.objects.create(
            school=self.school, borrower_type="STUDENT", max_books=2,
            loan_days=10, daily_fine=8,
        )
        # different grade category -> falls back to type-only rule
        other_cat = GradeCategory.objects.create(name="Primary", code="PRIM")
        other_grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 3", sequence=3, category=other_cat)
        student = Student.objects.create(
            school=self.school, first_name="A", last_name="B",
            admission_number="BP2", grade=other_grade)
        pol = BorrowPolicy.for_student(self.school, student)
        self.assertEqual(pol.max_books, 2)
        # no rule at all -> system default
        BorrowPolicy.objects.filter(school=self.school).delete()
        pol = BorrowPolicy.for_student(self.school, student)
        self.assertEqual(pol.max_books, BorrowPolicy.DEFAULT_MAX_BOOKS)

    def test_policies_page_seeds_on_first_view(self):
        resp = self.client.get(reverse('portal:borrowing_policies'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(BorrowPolicy.objects.filter(school=self.school).exists())

    def test_policy_row_actions(self):
        p = BorrowPolicy.objects.create(
            school=self.school, borrower_type="STUDENT", max_books=3)
        # toggle off/on
        self.client.post(reverse('portal:toggle_borrow_policy', args=[p.pk]))
        p.refresh_from_db()
        self.assertFalse(p.is_active)
        # duplicate -> inactive copy
        self.client.post(reverse('portal:duplicate_borrow_policy', args=[p.pk]))
        self.assertEqual(BorrowPolicy.objects.filter(school=self.school).count(), 2)
        dup = BorrowPolicy.objects.filter(school=self.school).exclude(pk=p.pk).first()
        self.assertFalse(dup.is_active)
        # delete
        self.client.post(reverse('portal:delete_borrow_policy', args=[dup.pk]))
        self.assertEqual(BorrowPolicy.objects.filter(school=self.school).count(), 1)

    def test_export_policies_xlsx_and_pdf(self):
        BorrowPolicy.seed_defaults(self.school)
        r1 = self.client.get(reverse('portal:export_borrow_policies') + '?fmt=xlsx')
        self.assertEqual(r1.status_code, 200)
        self.assertIn('spreadsheetml', r1['Content-Type'])
        r2 = self.client.get(reverse('portal:export_borrow_policies') + '?fmt=pdf')
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2['Content-Type'], 'application/pdf')


class IssueReturnPolicyTests(BaseCase):
    def setUp(self):
        super().setUp()
        BorrowPolicy.objects.create(
            school=self.school, borrower_type="STUDENT",
            grade_category=self.category,
            max_books=1, loan_days=7, daily_fine=10, grace_days=2,
        )
        self.book2 = Book.objects.create(
            school=self.school, title="Second", author="B",
            total_copies=1, available_copies=1,
        )

    def test_issue_uses_policy_loan_days(self):
        resp = self.client.post(reverse('portal:issue_book'), {
            'book': self.book.id, 'borrower_type': 'student',
            'borrower_id': self.student.id, 'due_date': '',
        })
        self.assertEqual(resp.status_code, 302)
        b = Borrowing.objects.get(student=self.student, book=self.book)
        self.assertEqual(b.due_date, timezone.now().date() + timedelta(days=7))

    def test_max_books_blocks_second_issue(self):
        Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() + timedelta(days=7),
        )
        resp = self.client.post(reverse('portal:issue_book'), {
            'book': self.book2.id, 'borrower_type': 'student',
            'borrower_id': self.student.id,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            Borrowing.objects.filter(student=self.student, book=self.book2).exists())

    def test_limit_block_with_hold_flag_places_hold(self):
        Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() + timedelta(days=7),
        )
        resp = self.client.post(reverse('portal:issue_book'), {
            'book': self.book2.id, 'borrower_type': 'student',
            'borrower_id': self.student.id, 'place_hold': '1',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Hold.objects.filter(student=self.student, book=self.book2).exists())

    def test_overdue_return_creates_fine_and_ledger_entry(self):
        past = timezone.now().date() - timedelta(days=10)  # 10 days late, 2 grace -> 8 * 10 = 80
        b = Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() - timedelta(days=3),
            status=Borrowing.Status.OVERDUE,
        )
        resp = self.client.post(reverse('portal:return_book', args=[b.pk]))
        self.assertEqual(resp.status_code, 302)
        b.refresh_from_db()
        self.assertEqual(b.status, Borrowing.Status.RETURNED)
        fine = Fine.objects.get(borrowing=b)
        # 3 days overdue - 2 grace = 1 day * 10 = 10
        self.assertEqual(fine.amount, Decimal('10'))
        self.assertEqual(fine.status, Fine.Status.POSTED)
        self.assertIsNotNone(fine.ledger_entry)
        self.assertEqual(LedgerEntry.balance_for(self.student), Decimal('10'))

    def test_fine_capped_at_book_price(self):
        BorrowPolicy.objects.filter(school=self.school).update(grace_days=0)
        b = Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() - timedelta(days=365),
            status=Borrowing.Status.OVERDUE,
        )
        self.client.post(reverse('portal:return_book', args=[b.pk]))
        fine = Fine.objects.get(borrowing=b)
        self.assertEqual(fine.amount, Decimal('500'))  # capped at book price

    def test_waive_fine_reverses_ledger(self):
        b = Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() - timedelta(days=3),
            status=Borrowing.Status.OVERDUE,
        )
        self.client.post(reverse('portal:return_book', args=[b.pk]))
        fine = Fine.objects.get(borrowing=b)
        self.client.post(reverse('portal:waive_fine', args=[fine.pk]), {'reason': 'Good cause'})
        fine.refresh_from_db()
        self.assertEqual(fine.status, Fine.Status.WAIVED)
        self.assertEqual(LedgerEntry.balance_for(self.student), Decimal('0'))

    def test_renewal_extends_due_date(self):
        b = Borrowing.objects.create(
            school=self.school, book=self.book, student=self.student,
            due_date=timezone.now().date() + timedelta(days=2),
        )
        resp = self.client.post(reverse('portal:renew_borrowing', args=[b.pk]))
        self.assertEqual(resp.status_code, 302)
        b.refresh_from_db()
        self.assertEqual(b.renewals_used, 1)
        self.assertEqual(b.due_date, timezone.now().date() + timedelta(days=2 + 7))
        # second renewal exceeds renewals_allowed=1
        resp = self.client.post(reverse('portal:renew_borrowing', args=[b.pk]))
        b.refresh_from_db()
        self.assertEqual(b.renewals_used, 1)


class FinanceLedgerTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.cat = FeeCategory.objects.create(school=self.school, name="Tuition")
        self.structure = FeeStructure.objects.create(
            school=self.school, category=self.cat, grade=self.grade,
            amount=Decimal('1000'), term="Term 1, 2026",
        )
        self.fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.structure, amount_due=Decimal('1000'),
        )

    def test_payment_capped_at_invoice_excess_to_credit(self):
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_fee_id': self.fee.id, 'amount': '1500',
            'method': 'CASH', 'reference': 'X1',
        })
        self.assertEqual(resp.status_code, 302)
        self.fee.refresh_from_db()
        # Applied amount capped at the invoice total
        self.assertEqual(self.fee.amount_paid, Decimal('1000'))
        self.assertEqual(self.fee.status, 'PAID')
        txn = Transaction.objects.get(student_fee=self.fee)
        self.assertEqual(txn.credited_amount, Decimal('500'))
        # Ledger has payment + credit
        kinds = list(LedgerEntry.objects.filter(student=self.student)
                     .order_by('id').values_list('kind', flat=True))
        self.assertIn('PAYMENT', kinds)
        self.assertIn('CREDIT', kinds)
        credit = LedgerEntry.objects.get(student=self.student, kind='CREDIT')
        self.assertEqual(credit.amount, Decimal('500'))

    def test_split_payment_across_invoices(self):
        fee2 = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.structure, amount_due=Decimal('300'),
        )
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_id': self.student.id,
            f'pay_{self.fee.id}': '600',
            f'pay_{fee2.id}': '300',
            'method': 'MPESA', 'reference': 'R2',
        })
        self.assertEqual(resp.status_code, 302)
        self.fee.refresh_from_db(); fee2.refresh_from_db()
        self.assertEqual(self.fee.amount_paid, Decimal('600'))
        self.assertEqual(fee2.amount_paid, Decimal('300'))
        self.assertEqual(fee2.status, 'PAID')
        self.assertEqual(
            Transaction.objects.filter(
                payment_group=Transaction.objects.first().payment_group).count(), 2)

    def test_advance_deposit_on_paid_invoice_is_all_credit(self):
        self.fee.amount_paid = self.fee.amount_due
        self.fee.status = StudentFee.Status.PAID
        self.fee.save()
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_id': self.student.id, 'pay_advance': '700',
            'method': 'CASH',
        })
        self.assertEqual(resp.status_code, 302)
        self.fee.refresh_from_db()
        self.assertEqual(self.fee.amount_paid, Decimal('1000'))
        txn = Transaction.objects.get()
        self.assertEqual(txn.amount, Decimal('0'))
        self.assertEqual(txn.credited_amount, Decimal('700'))
        credit = LedgerEntry.objects.get(student=self.student, kind='CREDIT')
        self.assertEqual(credit.amount, Decimal('700'))
        self.assertEqual(LedgerEntry.balance_for(self.student), Decimal('-700'))

    def test_advance_deposit_applies_then_credits(self):
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_id': self.student.id, 'pay_advance': '1500',
            'method': 'CASH',
        })
        self.assertEqual(resp.status_code, 302)
        self.fee.refresh_from_db()
        self.assertEqual(self.fee.amount_paid, Decimal('1000'))
        txn = Transaction.objects.get()
        self.assertEqual(txn.amount, Decimal('1000'))
        self.assertEqual(txn.credited_amount, Decimal('500'))

    def test_advance_deposit_no_invoice_posts_ledger_credit(self):
        self.fee.delete()
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_id': self.student.id, 'pay_advance': '400',
            'method': 'CASH',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Transaction.objects.exists())
        credit = LedgerEntry.objects.get(student=self.student, kind='CREDIT')
        self.assertEqual(credit.amount, Decimal('400'))

    def test_advance_deposit_rejects_unverified_without_invoice(self):
        self.fee.delete()
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_id': self.student.id, 'pay_advance': '400',
            'method': 'MPESA', 'verified': '0',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Transaction.objects.exists())
        self.assertFalse(LedgerEntry.objects.exists())

    INITIATOR = {
        'initiator_name': 'Jane Wanjiru',
        'initiator_id': '12345678',
        'initiator_relationship': 'Mother',
    }

    def test_transfer_credit_moves_balance(self):
        LedgerEntry.post(
            school=self.school, student=self.student,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('900'))
        other = Student.objects.create(
            school=self.school, first_name="John", last_name="Doe",
            admission_number="BP2", grade=self.grade,
        )
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': other.id,
            'amount': '400', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LedgerEntry.balance_for(self.student), Decimal('-500'))
        self.assertEqual(LedgerEntry.balance_for(other), Decimal('-400'))
        kinds = list(LedgerEntry.objects.filter(student=self.student)
                     .values_list('kind', flat=True))
        self.assertIn('ADJUSTMENT', kinds)

    def test_transfer_credit_records_initiator(self):
        LedgerEntry.post(
            school=self.school, student=self.student,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('900'))
        other = Student.objects.create(
            school=self.school, first_name="John", last_name="Doe",
            admission_number="BP2", grade=self.grade,
        )
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': other.id,
            'amount': '400', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        from .models import CreditTransfer
        t = CreditTransfer.objects.get()
        self.assertEqual(t.from_student, self.student)
        self.assertEqual(t.to_student, other)
        self.assertEqual(t.amount, Decimal('400'))
        self.assertEqual(t.initiator_name, 'Jane Wanjiru')
        self.assertEqual(t.initiator_id_number, '12345678')
        self.assertEqual(t.initiator_relationship, 'Mother')
        desc = LedgerEntry.objects.get(student=other, kind='CREDIT').description
        self.assertIn('Jane Wanjiru', desc)

    def test_transfer_credit_requires_initiator(self):
        LedgerEntry.post(
            school=self.school, student=self.student,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('900'))
        other = Student.objects.create(
            school=self.school, first_name="John", last_name="Doe",
            admission_number="BP2", grade=self.grade,
        )
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': other.id,
            'amount': '400',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(LedgerEntry.objects.filter(kind='ADJUSTMENT').exists())

    def test_transfer_credit_missing_students_redirects_not_500(self):
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'amount': '50', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('portal:record_payment'))
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': '', 'to_student': '', 'amount': '50',
            **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)

    def test_transfer_credit_capped_at_available(self):
        LedgerEntry.post(
            school=self.school, student=self.student,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('100'))
        other = Student.objects.create(
            school=self.school, first_name="John", last_name="Doe",
            admission_number="BP2", grade=self.grade,
        )
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': other.id,
            'amount': '500', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LedgerEntry.balance_for(other), Decimal('0'))

    def test_transfer_credit_rejects_same_student(self):
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': self.student.id,
            'amount': '50', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(LedgerEntry.objects.filter(kind='ADJUSTMENT').exists())

    def test_transfer_credit_cross_school_rejected(self):
        other_school = School.objects.create(
            name="Other", code="OT1",
            approval_status=School.ApprovalStatus.APPROVED, is_paid=True)
        outsider = Student.objects.create(
            school=other_school, first_name="Out", last_name="Sider",
            admission_number="OT1",
        )
        resp = self.client.post(reverse('portal:transfer_credit'), {
            'from_student': self.student.id, 'to_student': outsider.id,
            'amount': '50', **self.INITIATOR,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(LedgerEntry.objects.filter(kind='ADJUSTMENT').exists())

    def test_zero_amount_rejected(self):
        resp = self.client.post(reverse('portal:record_payment'), {
            'student_fee_id': self.fee.id, 'amount': '0', 'method': 'CASH',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Transaction.objects.exists())

    def test_unverified_payment_not_posted_until_verify(self):
        self.client.post(reverse('portal:record_payment'), {
            'student_fee_id': self.fee.id, 'amount': '400',
            'method': 'MPESA', 'verified': '0',
        })
        txn = Transaction.objects.get()
        self.assertFalse(txn.verified)
        self.assertFalse(LedgerEntry.objects.filter(kind='PAYMENT').exists())
        self.client.post(reverse('portal:verify_transaction', args=[txn.pk]))
        txn.refresh_from_db()
        self.assertTrue(txn.verified)
        self.assertTrue(LedgerEntry.objects.filter(kind='PAYMENT').exists())

    def test_student_search_endpoint(self):
        resp = self.client.get(reverse('portal:finance_student_search') + '?q=BP1')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['results'][0]['admission_number'], 'BP1')

    def test_expenses_page_and_posting(self):
        resp = self.client.post(reverse('portal:expenses_income'), {
            'category': 'Stationery', 'amount': '250', 'vendor': 'Bookshop',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Expense.objects.filter(school=self.school).exists())
        resp = self.client.get(reverse('portal:expenses_income'))
        self.assertEqual(resp.status_code, 200)

    def test_routes_manager(self):
        resp = self.client.post(reverse('portal:transport_routes'), {
            'action': 'add', 'name': 'Test Route', 'one_way': '500',
            'two_way': '800', 'is_test': '1',
        })
        self.assertEqual(resp.status_code, 302)
        route = TransportRoute.objects.get(school=self.school)
        self.assertTrue(route.is_test)
        self.client.post(reverse('portal:archive_route', args=[route.pk]))
        route.refresh_from_db()
        self.assertTrue(route.is_archived)


class AvailabilityGridTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.teacher = TeacherProfile.objects.create(
            school=self.school, first_name="T", last_name="One",
            user=User.objects.create_user(
                username="t@bp001", password="x", role=User.Role.TEACHER,
                school=self.school),
        )
        self.period = Period.objects.create(
            school=self.school, name="P1", start_time="08:20", end_time="09:00",
            learning_stage='JUNIOR_SCHOOL',
        )

    def test_availability_save_creates_cells(self):
        resp = self.client.post(reverse('portal:availability_save'), {
            'entity_type': 'TEACHER', 'entity_id': self.teacher.id,
            'stage': 'JUNIOR_SCHOOL',
            'cell_MON_%s' % self.period.id: 'N',
        })
        self.assertEqual(resp.status_code, 302)
        av = Availability.objects.get(teacher=self.teacher, period=self.period)
        self.assertEqual(av.state, AvailabilityState.NOT_AVAILABLE)
        # legacy table kept in step
        from portal.models import TeacherAvailability
        self.assertTrue(TeacherAvailability.objects.filter(
            teacher=self.teacher, period=self.period).exists())

    def test_availability_copy(self):
        other = TeacherProfile.objects.create(
            school=self.school, first_name="T", last_name="Two",
            user=User.objects.create_user(
                username="t2@bp001", password="x", role=User.Role.TEACHER,
                school=self.school),
        )
        Availability.objects.create(
            school=self.school, entity_type='TEACHER', teacher=self.teacher,
            day='MON', period=self.period, state='N')
        self.client.post(reverse('portal:availability_copy'), {
            'entity_type': 'TEACHER', 'entity_id': self.teacher.id,
            'targets': [str(other.id)], 'stage': 'JUNIOR_SCHOOL',
        })
        self.assertTrue(Availability.objects.filter(
            teacher=other, period=self.period, state='N').exists())

    def test_grid_page_renders(self):
        resp = self.client.get(reverse('portal:availability_grid') +
                               f'?type=TEACHER&entity={self.teacher.id}&stage=JUNIOR_SCHOOL')
        self.assertEqual(resp.status_code, 200)

    def test_lesson_grid_pdf(self):
        self.school.is_paid = True
        self.school.save()
        resp = self.client.get(reverse('portal:download_lesson_grid_pdf') + '?stage=JUNIOR_SCHOOL')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')

    def test_lesson_grid_pdf_with_break_period(self):
        """Regression: break/assembly columns span the day rows — the SPAN
        end-row was off by one and reportlab raised KeyError (1, 1)."""
        self.school.is_paid = True
        self.school.save()
        Period.objects.create(
            school=self.school, name="Morning Break", kind='BREAK',
            start_time="10:00", end_time="10:30",
            learning_stage='JUNIOR_SCHOOL',
        )
        resp = self.client.get(reverse('portal:download_lesson_grid_pdf') + '?stage=JUNIOR_SCHOOL')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')

    def test_matrix_pdf(self):
        self.school.is_paid = True
        self.school.save()
        resp = self.client.get(reverse('portal:download_matrix_pdf') + '?stage=JUNIOR_SCHOOL')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')

    def test_publish_locks_grid(self):
        from portal.models import AcademicTerm, TimetableBatch
        term = AcademicTerm.objects.create(school=self.school, name="T1", year=2026)
        batch = TimetableBatch.objects.create(
            school=self.school, academic_term=term, learning_stage='JUNIOR_SCHOOL')
        self.client.post(reverse('portal:publish_timetable', args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'PUBLISHED')
        self.assertEqual(batch.published_by, self.admin)
        self.client.post(reverse('portal:unpublish_timetable', args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'DRAFT')
