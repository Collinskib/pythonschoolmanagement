from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import (
    FeeCategory, FeeStructure, GradeCategory, GradeDefinition, School,
    StreamDefinition, Student, StudentFee, Transaction, User,
)


class ReceiptPrintTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Receipt School", code="RCT001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@rct001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        cat = GradeCategory.objects.create(name="Senior", code="SS")
        grade = GradeDefinition.objects.create(
            school=self.school, name="Form 4", sequence=12, category=cat,
        )
        stream = StreamDefinition.objects.create(
            school=self.school, grade=grade, name="East",
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM100", grade=grade, stream=stream,
        )
        fee_cat = FeeCategory.objects.create(school=self.school, name="Tuition")
        fs = FeeStructure.objects.create(
            school=self.school, category=fee_cat, grade=grade,
            amount=Decimal("5000"), term="Term 1 2026",
        )
        self.fee = StudentFee.objects.create(
            school=self.school, student=self.student, fee_structure=fs,
            amount_due=Decimal("5000"),
        )
        Transaction.objects.create(
            school=self.school, student_fee=self.fee,
            amount=Decimal("1500"), method=Transaction.Method.MPESA,
            reference="QBT123XYZ", payment_group="grp-test-0001",
            recorded_by=self.admin,
        )

    def test_receipt_renders_with_print_isolation_css(self):
        """Regression: printing must isolate #page-content so only the
        receipt data prints — not the surrounding page chrome."""
        self.client.login(username="admin@rct001", password="password")
        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("body > *:not(#page-content)", html)
        self.assertIn("Official Fee Payment Receipt", html)
        self.assertIn("QBT123XYZ", html)
        self.assertIn("KES 1500", html)

    def test_receipt_not_found_for_unknown_group(self):
        self.client.login(username="admin@rct001", password="password")
        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["does-not-exist"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 302)

    def test_receipt_other_school_not_found(self):
        other = School.objects.create(
            name="Other School", code="OTH001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        User.objects.create_user(
            username="admin@oth001", password="password",
            role=User.Role.ADMIN, school=other,
        )
        self.client.login(username="admin@oth001", password="password")
        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        # Transactions are scoped by request.user.school — cross-school
        # access redirects with "Receipt not found."
        self.assertEqual(resp.status_code, 302)


class PaymentPickerTests(TestCase):
    """The record-payment picker browses by grade/stream and keeps
    search, permissions and tenant isolation intact."""

    def setUp(self):
        self.school = School.objects.create(
            name="Picker School", code="PICK01",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@pick", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.client.force_login(self.admin)
        cat = GradeCategory.objects.create(name="Junior", code="J-PICK")
        self.g7 = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=cat)
        self.g8 = GradeDefinition.objects.create(
            school=self.school, name="Grade 8", sequence=8, category=cat)
        self.s_east = StreamDefinition.objects.create(
            school=self.school, grade=self.g7, name="East")
        self.s_west = StreamDefinition.objects.create(
            school=self.school, grade=self.g7, name="West")
        self.s8 = StreamDefinition.objects.create(
            school=self.school, grade=self.g8, name="East")
        self.s7e = Student.objects.create(
            school=self.school, first_name="Ann", last_name="Seven",
            admission_number="PK001", grade=self.g7, stream=self.s_east)
        self.s7w = Student.objects.create(
            school=self.school, first_name="Ben", last_name="Seven",
            admission_number="PK002", grade=self.g7, stream=self.s_west)
        self.s8e = Student.objects.create(
            school=self.school, first_name="Cleo", last_name="Eight",
            admission_number="PK003", grade=self.g8, stream=self.s8)

    def _ids(self, qs):
        resp = self.client.get(
            reverse("portal:finance_student_search") + qs)
        self.assertEqual(resp.status_code, 200)
        return {r["admission_number"] for r in resp.json()["results"]}

    def test_browse_all_lists_students(self):
        self.assertEqual(
            self._ids("?all=1"), {"PK001", "PK002", "PK003"})

    def test_grade_filter(self):
        self.assertEqual(self._ids(f"?grade={self.g7.pk}"), {"PK001", "PK002"})
        self.assertEqual(self._ids(f"?grade={self.g8.pk}"), {"PK003"})

    def test_stream_filter(self):
        self.assertEqual(self._ids(f"?stream={self.s_east.pk}"), {"PK001"})

    def test_grade_and_stream_combined(self):
        qs = f"?grade={self.g7.pk}&stream={self.s_west.pk}"
        self.assertEqual(self._ids(qs), {"PK002"})

    def test_search_still_works_and_combines_with_grade(self):
        self.assertEqual(self._ids("?q=PK00"), {"PK001", "PK002", "PK003"})
        self.assertEqual(
            self._ids(f"?q=PK00&grade={self.g8.pk}"), {"PK003"})

    def test_other_school_excluded(self):
        other = School.objects.create(
            name="Other", code="OTH02",
            approval_status=School.ApprovalStatus.APPROVED)
        Student.objects.create(
            school=other, first_name="Zed", last_name="Out",
            admission_number="PK999")
        self.assertEqual(
            self._ids("?all=1"), {"PK001", "PK002", "PK003"})
        self.assertEqual(self._ids("?q=PK999"), set())

    def test_parent_denied(self):
        parent = User.objects.create_user(
            username="parent@pick", password="password",
            role=User.Role.PARENT, school=self.school)
        self.client.force_login(parent)
        resp = self.client.get(
            reverse("portal:finance_student_search") + "?all=1")
        self.assertEqual(resp.status_code, 403)

    def test_record_payment_page_has_filters(self):
        resp = self.client.get(reverse("portal:record_payment"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("grade-filter", html)
        self.assertIn("stream-filter", html)
