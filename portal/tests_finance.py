import base64
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import (
    AcademicTerm, CreditTransfer, FeeCategory, FeeStructure, GradeCategory,
    GradeDefinition, LedgerEntry, OpsRole, School, SchoolBranding,
    StreamDefinition, Student, StudentFee, SupportStaffProfile, TeacherProfile,
    Transaction, User,
)

# 1x1 transparent PNG
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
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

    def test_receipt_has_logo_watermark_and_pdf_link(self):
        """FB-2026-00205 — the printable receipt carries the school-logo
        watermark and links to the branded PDF download."""
        logo = SimpleUploadedFile(
            'logo.gif',
            (b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
             b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
             b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'),
            content_type='image/gif')
        branding = SchoolBranding.objects.create(school=self.school, logo=logo)
        self.addCleanup(lambda: branding.logo.delete(save=False))
        self.client.login(username="admin@rct001", password="password")

        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'class="watermark-logo"')
        self.assertContains(resp, branding.logo.url)
        self.assertContains(resp, reverse(
            "portal:payment_receipt_group_pdf", args=["grp-test-0001"]))
        self.assertContains(resp, "Download PDF")

    def test_receipt_pdf_downloads_with_shared_watermark_pipeline(self):
        from unittest import mock
        self.client.login(username="admin@rct001", password="password")
        with mock.patch('portal.pdf_brand.add_pdf_watermark_and_footer') as watermark:
            resp = self.client.get(reverse(
                "portal:payment_receipt_group_pdf", args=["grp-test-0001"]),
                HTTP_HOST="127.0.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn('filename="fee_receipt_grp-test.pdf"', resp["Content-Disposition"])
        self.assertTrue(watermark.called)

        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('OFFICIAL FEE PAYMENT RECEIPT', text)
        self.assertIn('Jane Wanjiku', text)
        self.assertIn('Tuition', text)
        self.assertIn('1,500.00', text)
        self.assertIn('QBT123XYZ', text)

    def test_receipt_names_school_bursar_as_receiver(self):
        """FB-2026-00206 — receipts name the accountable school bursar,
        not whichever staff member happened to key in the payment."""
        bursar_user = User.objects.create_user(
            username="bursar@rct001", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        SupportStaffProfile.objects.create(
            school=self.school, user=bursar_user, full_name="Mary Bursar",
            role="Bursar", ops_role=OpsRole.BURSAR,
            phone_number="+254700000003",
        )
        self.client.login(username="admin@rct001", password="password")

        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mary Bursar")

        pdf = self.client.get(
            reverse("portal:payment_receipt_group_pdf", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(pdf.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('Mary Bursar', text)
        self.assertIn('Mary Bursar — Received By', text)

    def test_bursar_signature_appears_on_html_and_pdf_receipt(self):
        """FB-2026-00219 — the bursar's uploaded signature prints with their
        name on the on-screen receipt and is embedded in the PDF receipt."""
        bursar_user = User.objects.create_user(
            username="signed.bursar@rct001", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        bursar = SupportStaffProfile.objects.create(
            school=self.school, user=bursar_user, full_name="Mary Bursar",
            role="Bursar", ops_role=OpsRole.BURSAR,
            phone_number="+254700000004",
            signature=SimpleUploadedFile('sig.png', _PNG, content_type='image/png'),
        )
        self.addCleanup(lambda: bursar.signature.delete(save=False))
        self.client.login(username="admin@rct001", password="password")

        resp = self.client.get(
            reverse("portal:payment_receipt_group", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, bursar.signature.url)
        self.assertContains(resp, "Mary Bursar — Received By")

        pdf = self.client.get(
            reverse("portal:payment_receipt_group_pdf", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(pdf.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        page = PdfReader(BytesIO(pdf.content)).pages[0]
        resources = page.get('/Resources') or {}
        xobjects = resources.get('/XObject')
        if xobjects:
            xobjects = xobjects.get_object()
        self.assertTrue(xobjects, 'receipt PDF does not embed the bursar signature image')

    def test_finance_dashboard_explains_where_to_assign_bursar(self):
        self.client.login(username="admin@rct001", password="password")
        resp = self.client.get(reverse('portal:finance_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'No bursar assigned for fee receipts')
        self.assertContains(resp, 'Support Staff → Add New Staff')
        self.assertContains(resp, reverse('portal:add_support_staff'))

    def test_edit_support_staff_uploads_and_clears_signature(self):
        staff_user = User.objects.create_user(
            username="edit.bursar@rct001", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        staff = SupportStaffProfile.objects.create(
            school=self.school, user=staff_user, full_name="Edit Bursar",
            role="Bursar", ops_role=OpsRole.BURSAR,
            phone_number="+254700000005",
        )
        self.client.login(username="admin@rct001", password="password")

        resp = self.client.post(reverse('portal:edit_support_staff', args=[staff.pk]), {
            'full_name': staff.full_name,
            'role': staff.role,
            'phone_number': staff.phone_number,
            'ops_role': staff.ops_role,
            'signature': SimpleUploadedFile('sig.png', _PNG, content_type='image/png'),
        })
        self.assertEqual(resp.status_code, 302)
        staff.refresh_from_db()
        self.assertTrue(staff.signature)
        uploaded_name = staff.signature.name
        self.addCleanup(
            lambda: staff.signature.storage.delete(uploaded_name)
            if staff.signature.storage.exists(uploaded_name) else None
        )

        resp = self.client.post(reverse('portal:edit_support_staff', args=[staff.pk]), {
            'full_name': staff.full_name,
            'role': staff.role,
            'phone_number': staff.phone_number,
            'ops_role': staff.ops_role,
            'signature_clear': '1',
        })
        self.assertEqual(resp.status_code, 302)
        staff.refresh_from_db()
        self.assertFalse(staff.signature)

    def test_receipt_pdf_other_school_not_found(self):
        other = School.objects.create(
            name="Other School PDF", code="OTH002",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        User.objects.create_user(
            username="admin@oth002", password="password",
            role=User.Role.ADMIN, school=other,
        )
        self.client.login(username="admin@oth002", password="password")
        resp = self.client.get(
            reverse("portal:payment_receipt_group_pdf", args=["grp-test-0001"]),
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 302)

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


class FeeStructurePdfTests(TestCase):
    """FB-2026-00188 — the full fee structure downloads as one branded PDF."""

    def setUp(self):
        self.school = School.objects.create(
            name="Structure School", code="FSPDF",
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username="admin@fspdf", password="password",
            role=User.Role.ADMIN, school=self.school)
        self.parent = User.objects.create_user(
            username="parent@fspdf", password="password",
            role=User.Role.PARENT, school=self.school)
        self.term = AcademicTerm.objects.create(
            school=self.school, name="Term 1", year=2026, is_active=True)
        self.g7 = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7)
        self.g8 = GradeDefinition.objects.create(
            school=self.school, name="Grade 8", sequence=8)
        tuition = FeeCategory.objects.create(school=self.school, name="Tuition")
        lunch = FeeCategory.objects.create(school=self.school, name="Lunch")
        FeeStructure.objects.create(
            school=self.school, category=tuition, grade=self.g7,
            amount=Decimal("12000"), term="Term 1 2026")
        FeeStructure.objects.create(
            school=self.school, category=lunch, grade=self.g7,
            amount=Decimal("3000"), term="Term 1 2026")
        FeeStructure.objects.create(
            school=self.school, category=tuition, grade=self.g8,
            amount=Decimal("13500"), term="Term 1 2026")

    def test_pdf_downloads_with_shared_watermark_pipeline(self):
        from unittest import mock
        self.client.force_login(self.admin)
        with mock.patch('portal.pdf_brand.add_pdf_watermark_and_footer') as watermark:
            resp = self.client.get(reverse("portal:fee_structure_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn('filename="fee_structure.pdf"', resp["Content-Disposition"])
        self.assertTrue(watermark.called)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('OFFICIAL FEE STRUCTURE', text)
        self.assertIn('Grade 7', text)
        self.assertIn('Tuition', text)
        self.assertIn('15,000.00', text)

    def test_signature_strip_is_bursar_and_head_not_generator(self):
        """FB-2026-00199 — fee structures are authorised by the bursar and
        head of institution, not whichever admin generated the document."""
        bursar_user = User.objects.create_user(
            username="bursar@fspdf", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school)
        SupportStaffProfile.objects.create(
            school=self.school, user=bursar_user, full_name="Mary Bursar",
            role="Bursar", ops_role=OpsRole.BURSAR, phone_number="+254700000001")
        SchoolBranding.objects.create(
            school=self.school, head_name="Jane Principal")

        self.client.force_login(self.admin)
        resp = self.client.get(reverse("portal:fee_structure_pdf"))
        self.assertEqual(resp.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('Mary Bursar — Bursar', text)
        self.assertIn('Jane Principal — Head of Institution', text)
        self.assertNotIn('admin@fspdf — Generated By', text)

    def test_structure_page_links_pdf_and_parent_is_denied(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("portal:fee_structure"))
        self.assertContains(page, reverse("portal:fee_structure_pdf"))
        self.assertContains(page, "Download PDF")

        self.client.force_login(self.parent)
        resp = self.client.get(reverse("portal:fee_structure_pdf"))
        self.assertEqual(resp.status_code, 302)


class StreamFinancePdfTests(TestCase):
    """FB-2026-00189 — stream fee records download as a branded official PDF."""

    def setUp(self):
        self.school = School.objects.create(
            name="Records School", code="RECPDF",
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username="admin@recpdf", password="password",
            role=User.Role.ADMIN, school=self.school)
        self.parent = User.objects.create_user(
            username="parent@recpdf", password="password",
            role=User.Role.PARENT, school=self.school)
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East")
        self.other_stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="West")
        self.student = Student.objects.create(
            school=self.school, first_name="Amina", last_name="Records",
            admission_number="REC001", grade=self.grade, stream=self.stream)
        fee_cat = FeeCategory.objects.create(school=self.school, name="Tuition")
        structure = FeeStructure.objects.create(
            school=self.school, category=fee_cat, grade=self.grade,
            amount=Decimal("5000"), term="Term 1 2026")
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=structure, amount_due=Decimal("5000"))
        activity_cat = FeeCategory.objects.create(
            school=self.school, name="Activity")
        activity_structure = FeeStructure.objects.create(
            school=self.school, category=activity_cat, grade=self.grade,
            amount=Decimal("2000"), term="Term 1 2026")
        activity_fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=activity_structure, amount_due=Decimal("2000"))
        Transaction.objects.create(
            school=self.school, student_fee=fee,
            amount=Decimal("2000"), method=Transaction.Method.MPESA,
            reference="REC123", recorded_by=self.admin)
        Transaction.objects.create(
            school=self.school, student_fee=fee,
            amount=Decimal("1000"), method=Transaction.Method.CASH,
            reference="REC124", recorded_by=self.admin)
        Transaction.objects.create(
            school=self.school, student_fee=activity_fee,
            amount=Decimal("500"), method=Transaction.Method.CASH,
            reference="REC125", recorded_by=self.admin)

    def test_pdf_downloads_branded_fee_records(self):
        from unittest import mock
        self.client.force_login(self.admin)
        with mock.patch('portal.pdf_brand.add_pdf_watermark_and_footer') as watermark:
            resp = self.client.get(reverse(
                "portal:download_stream_finance_pdf", args=[self.stream.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn("Fee_Records_Grade_7_EAST.pdf", resp["Content-Disposition"])
        self.assertTrue(watermark.called)

        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('OFFICIAL FEE RECORDS', text)
        self.assertIn('Grade 7 - EAST', text)
        self.assertIn('Amina Records', text)
        self.assertIn('7,000.00', text)
        self.assertIn('3,500.00', text)

    def test_signature_strip_is_bursar_and_head_not_generator(self):
        """FB-2026-00201 — the stream fee records PDF is authorised by the
        bursar and head of institution, not whoever clicked download."""
        bursar_user = User.objects.create_user(
            username="bursar@recpdf", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school)
        SupportStaffProfile.objects.create(
            school=self.school, user=bursar_user, full_name="Mary Bursar",
            role="Bursar", ops_role=OpsRole.BURSAR, phone_number="+254700000002")
        SchoolBranding.objects.create(
            school=self.school, head_name="Jane Principal")

        self.client.force_login(self.admin)
        resp = self.client.get(reverse(
            "portal:download_stream_finance_pdf", args=[self.stream.pk]))
        self.assertEqual(resp.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('Mary Bursar — Bursar', text)
        self.assertIn('Jane Principal — Head of Institution', text)
        self.assertNotIn('Generated By', text)

    def test_stream_page_links_pdf_and_parent_is_denied(self):
        self.client.force_login(self.admin)
        page = self.client.get(
            reverse("portal:stream_finance_view") + f"?stream={self.stream.pk}")
        self.assertContains(page, reverse(
            "portal:download_stream_finance_pdf", args=[self.stream.pk]))
        self.assertContains(page, "Download PDF")

        self.client.force_login(self.parent)
        resp = self.client.get(reverse(
            "portal:download_stream_finance_pdf", args=[self.stream.pk]))
        self.assertEqual(resp.status_code, 302)

    def test_class_teacher_limited_to_assigned_stream(self):
        teacher_user = User.objects.create_user(
            username="teacher@recpdf", password="password",
            role=User.Role.TEACHER, school=self.school)
        TeacherProfile.objects.create(
            school=self.school, user=teacher_user,
            first_name="Ted", last_name="Teacher",
            is_class_teacher=True, assigned_grade=self.grade,
            assigned_stream=self.stream)
        self.client.force_login(teacher_user)

        own = self.client.get(reverse(
            "portal:download_stream_finance_pdf", args=[self.stream.pk]))
        self.assertEqual(own.status_code, 200)
        other = self.client.get(reverse(
            "portal:download_stream_finance_pdf", args=[self.other_stream.pk]))
        self.assertEqual(other.status_code, 302)

    def test_other_school_stream_is_not_found(self):
        other_school = School.objects.create(
            name="Other Records", code="OTHREC",
            approval_status=School.ApprovalStatus.APPROVED)
        other_grade = GradeDefinition.objects.create(
            school=other_school, name="Grade 7", sequence=7)
        other_stream = StreamDefinition.objects.create(
            school=other_school, grade=other_grade, name="East")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse(
            "portal:download_stream_finance_pdf", args=[other_stream.pk]))
        self.assertEqual(resp.status_code, 404)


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

    def test_payment_form_renders_before_student_results(self):
        """FB-2026-00207: after picking a learner, the payment form is above
        the learner list instead of being buried underneath it."""
        resp = self.client.get(reverse("portal:record_payment"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertLess(html.index('id="payment-form"'), html.index('id="student-q"'))
        self.assertIn("form.scrollIntoView", html)


class CreditTransferTests(TestCase):
    """The transfer tab is finance-admin-only and the endpoint rejects
    malformed input instead of erroring (FB-2026-00097)."""

    def setUp(self):
        self.school = School.objects.create(
            name="Transfer School", code="TRF01",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@trf", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.teacher_user = User.objects.create_user(
            username="teach@trf", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        TeacherProfile.objects.create(
            school=self.school, user=self.teacher_user,
            first_name="Tess", last_name="Teacher")
        cat = GradeCategory.objects.create(name="Junior", code="J-TRF")
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=cat)
        self.src = Student.objects.create(
            school=self.school, first_name="Ali", last_name="Seed",
            admission_number="TR001", grade=grade)
        self.dst = Student.objects.create(
            school=self.school, first_name="Bea", last_name="Target",
            admission_number="TR002", grade=grade)

    def _transfer(self, **overrides):
        data = {
            'from_student': str(self.src.pk), 'to_student': str(self.dst.pk),
            'amount': '200', 'initiator_name': 'Guardian One',
            'initiator_id': '12345678', 'initiator_relationship': 'Mother',
        }
        data.update(overrides)
        return self.client.post(reverse('portal:transfer_credit'), data)

    def test_transfer_tab_hidden_from_class_teacher(self):
        self.client.force_login(self.teacher_user)
        resp = self.client.get(reverse('portal:record_payment'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'id="tab-transfer"')
        self.assertNotContains(resp, 'id="panel-transfer"')

    def test_transfer_tab_shown_for_admin(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('portal:record_payment'))
        self.assertContains(resp, 'id="tab-transfer"')

    def test_transfer_denied_for_teacher(self):
        self.client.force_login(self.teacher_user)
        resp = self._transfer()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CreditTransfer.objects.count(), 0)

    def test_transfer_rejects_missing_student_ids(self):
        self.client.force_login(self.admin)
        resp = self._transfer(from_student='', to_student='')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CreditTransfer.objects.count(), 0)

    def test_transfer_rejects_malformed_student_ids(self):
        self.client.force_login(self.admin)
        resp = self._transfer(from_student='abc', to_student='0')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CreditTransfer.objects.count(), 0)

    def test_transfer_moves_available_credit(self):
        LedgerEntry.post(
            school=self.school, student=self.src,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('500'),
            description='overpayment')
        self.client.force_login(self.admin)
        resp = self._transfer(amount='200')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CreditTransfer.objects.count(), 1)
        self.assertEqual(LedgerEntry.balance_for(self.src), Decimal('-300'))
        self.assertEqual(LedgerEntry.balance_for(self.dst), Decimal('-200'))

    def test_transfer_rejects_amount_above_available(self):
        LedgerEntry.post(
            school=self.school, student=self.src,
            kind=LedgerEntry.Kind.CREDIT, amount=Decimal('50'),
            description='overpayment')
        self.client.force_login(self.admin)
        resp = self._transfer(amount='200')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CreditTransfer.objects.count(), 0)


class RecordPaymentGuardsTests(TestCase):
    """Malformed picker submissions must not 500 (FB-2026-00096 class of bug)."""

    def setUp(self):
        self.school = School.objects.create(
            name="Guard School", code="GRD01",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@grd", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.client.force_login(self.admin)

    def test_blank_student_id_redirects(self):
        resp = self.client.post(reverse('portal:record_payment'),
                                {'student_id': '', 'amount': '10'})
        self.assertEqual(resp.status_code, 302)

    def test_malformed_student_id_redirects(self):
        resp = self.client.post(reverse('portal:record_payment'),
                                {'student_id': 'abc', 'amount': '10'})
        self.assertEqual(resp.status_code, 302)
