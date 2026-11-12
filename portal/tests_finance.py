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
