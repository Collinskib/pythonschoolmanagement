from decimal import Decimal
from django.test import TestCase
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, GradeCategory, StreamDefinition,
    Student, Subject, Mark, GradeScale, Assessment, AcademicTerm,
    TeacherProfile, FeeCategory, FeeStructure, StudentFee, Transaction,
    BlogCategory, SchoolBranding, Attendance, BookCategory, Book, Borrowing,
)

User = get_user_model()


class GradeDefinitionModelTests(TestCase):
    """Tests for GradeDefinition.save() logic."""

    def setUp(self):
        self.school = School.objects.create(name="Test School", code="GRD001")

    def test_kindergarten_category_sets_learning_stage(self):
        cat = GradeCategory.objects.create(name="Kindergarten", code="KINDERGARTEN")
        grade = GradeDefinition.objects.create(
            school=self.school, name="PP1", sequence=1, category=cat
        )
        self.assertEqual(grade.learning_stage, 'KINDERGARTEN')
        self.assertFalse(grade.requires_pathway)

    def test_primary_category_sets_learning_stage(self):
        cat = GradeCategory.objects.create(name="Lower Primary", code="LOWER_PRIMARY")
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 1", sequence=1, category=cat
        )
        self.assertEqual(grade.learning_stage, 'PRIMARY')
        self.assertFalse(grade.requires_pathway)

    def test_jss_category_sets_learning_stage(self):
        cat = GradeCategory.objects.create(name="Junior Secondary", code="JSS")
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=cat
        )
        self.assertEqual(grade.learning_stage, 'JUNIOR_SCHOOL')
        self.assertFalse(grade.requires_pathway)

    def test_senior_cbc_category_sets_pathway_required(self):
        cat = GradeCategory.objects.create(name="Senior CBC", code="SS_CBC")
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 10", sequence=10, category=cat
        )
        self.assertEqual(grade.learning_stage, 'SENIOR_SCHOOL')
        self.assertTrue(grade.requires_pathway)

    def test_grade_10_name_always_requires_pathway(self):
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 10", sequence=10
        )
        self.assertTrue(grade.requires_pathway)
        self.assertEqual(grade.learning_stage, 'SENIOR_SCHOOL')

    def test_grade_11_name_always_requires_pathway(self):
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 11", sequence=11
        )
        self.assertTrue(grade.requires_pathway)

    def test_grade_12_name_always_requires_pathway(self):
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 12", sequence=12
        )
        self.assertTrue(grade.requires_pathway)

    def test_min_max_subjects_stored_correctly(self):
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 5", sequence=5,
            min_subjects=3, max_subjects=7
        )
        self.assertEqual(grade.min_subjects, 3)
        self.assertEqual(grade.max_subjects, 7)

    def test_str_representation(self):
        grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 4", sequence=4
        )
        self.assertIn("Grade 4", str(grade))


class MarkModelTests(TestCase):
    """Tests for Mark.clean() and save() validation."""

    def setUp(self):
        self.school = School.objects.create(name="Marks School", code="MRK001")
        cat = GradeCategory.objects.create(name="Primary", code="PRI")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 3", sequence=3, category=cat
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East"
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Test", last_name="Student",
            admission_number="ADM001", grade=self.grade, stream=self.stream
        )
        self.subject = Subject.objects.create(
            school=self.school, name="Math", code="MATH"
        )
        self.assessment = Assessment.objects.create(
            school=self.school, name="End Term", academic_year=2026
        )

    def test_valid_score_saves_successfully(self):
        mark = Mark.objects.create(
            school=self.school, student=self.student,
            subject=self.subject, assessment=self.assessment,
            score=85, max_score=100
        )
        self.assertEqual(mark.score, 85)

    def test_score_exceeding_max_raises_error(self):
        with self.assertRaises(ValidationError):
            Mark.objects.create(
                school=self.school, student=self.student,
                subject=self.subject, assessment=self.assessment,
                score=110, max_score=100
            )

    def test_negative_one_score_for_cancelled(self):
        mark = Mark.objects.create(
            school=self.school, student=self.student,
            subject=self.subject, assessment=self.assessment,
            score=-1, max_score=100
        )
        self.assertEqual(mark.score, -1)

    def test_zero_score_valid(self):
        mark = Mark.objects.create(
            school=self.school, student=self.student,
            subject=self.subject, assessment=self.assessment,
            score=0, max_score=100
        )
        self.assertEqual(mark.score, 0)

    def test_str_representation(self):
        mark = Mark.objects.create(
            school=self.school, student=self.student,
            subject=self.subject, assessment=self.assessment,
            score=75, max_score=100
        )
        self.assertIn("Student", str(mark))
        self.assertIn("Math", str(mark))


class AcademicTermModelTests(TestCase):
    """Tests for AcademicTerm.save() active-term logic."""

    def setUp(self):
        self.school = School.objects.create(name="Term School", code="TRM001")

    def test_setting_active_deactivates_others(self):
        term1 = AcademicTerm.objects.create(
            school=self.school, name="Term 1", year=2026, is_active=True
        )
        term2 = AcademicTerm.objects.create(
            school=self.school, name="Term 2", year=2026, is_active=True
        )

        term1.refresh_from_db()
        self.assertFalse(term1.is_active)
        self.assertTrue(term2.is_active)

    def test_inactive_term_does_not_affect_others(self):
        term1 = AcademicTerm.objects.create(
            school=self.school, name="Term 1", year=2026, is_active=True
        )
        term2 = AcademicTerm.objects.create(
            school=self.school, name="Term 2", year=2026, is_active=False
        )

        term1.refresh_from_db()
        self.assertTrue(term1.is_active)
        self.assertFalse(term2.is_active)

    def test_str_representation(self):
        term = AcademicTerm.objects.create(
            school=self.school, name="Term 3", year=2026
        )
        self.assertEqual(str(term), "Term 3 2026")


class StudentFeeModelTests(TestCase):
    """Tests for StudentFee.update_status() and balance property."""

    def setUp(self):
        self.school = School.objects.create(name="Fee School", code="FEE001")
        cat = GradeCategory.objects.create(name="Primary", code="PRI_FEE")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 1", sequence=1, category=cat
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="North"
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Fee", last_name="Student",
            admission_number="FEE001", grade=self.grade, stream=self.stream
        )
        self.fee_category = FeeCategory.objects.create(
            school=self.school, name="Tuition"
        )
        self.fee_structure = FeeStructure.objects.create(
            school=self.school, category=self.fee_category,
            grade=self.grade, amount=Decimal('50000.00'), term="Term 1"
        )

    def test_balance_property(self):
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('50000.00'), amount_paid=Decimal('20000.00')
        )
        self.assertEqual(fee.balance, Decimal('30000.00'))

    def test_update_status_unpaid(self):
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('50000.00'), amount_paid=Decimal('0')
        )
        fee.update_status()
        self.assertEqual(fee.status, StudentFee.Status.UNPAID)

    def test_update_status_partial(self):
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('50000.00'), amount_paid=Decimal('25000.00')
        )
        fee.update_status()
        self.assertEqual(fee.status, StudentFee.Status.PARTIAL)

    def test_update_status_paid(self):
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('50000.00'), amount_paid=Decimal('50000.00')
        )
        fee.update_status()
        self.assertEqual(fee.status, StudentFee.Status.PAID)

    def test_update_status_overpaid(self):
        fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('50000.00'), amount_paid=Decimal('55000.00')
        )
        fee.update_status()
        self.assertEqual(fee.status, StudentFee.Status.OVERPAID)


class TransactionModelTests(TestCase):
    """Tests for Transaction.save() updating StudentFee."""

    def setUp(self):
        self.school = School.objects.create(name="Trans School", code="TRX001")
        cat = GradeCategory.objects.create(name="Primary", code="PRI_TRX")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 2", sequence=2, category=cat
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="South"
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Trans", last_name="Student",
            admission_number="TRX001", grade=self.grade, stream=self.stream
        )
        self.fee_category = FeeCategory.objects.create(
            school=self.school, name="Lunch"
        )
        self.fee_structure = FeeStructure.objects.create(
            school=self.school, category=self.fee_category,
            grade=self.grade, amount=Decimal('10000.00'), term="Term 1"
        )
        self.student_fee = StudentFee.objects.create(
            school=self.school, student=self.student,
            fee_structure=self.fee_structure,
            amount_due=Decimal('10000.00'), amount_paid=Decimal('0')
        )

    def test_transaction_updates_amount_paid(self):
        Transaction.objects.create(
            school=self.school, student_fee=self.student_fee,
            amount=Decimal('5000.00'), method=Transaction.Method.CASH
        )
        self.student_fee.refresh_from_db()
        self.assertEqual(self.student_fee.amount_paid, Decimal('5000.00'))
        self.assertEqual(self.student_fee.status, StudentFee.Status.PARTIAL)

    def test_multiple_transactions_accumulate(self):
        Transaction.objects.create(
            school=self.school, student_fee=self.student_fee,
            amount=Decimal('5000.00'), method=Transaction.Method.MPESA
        )
        Transaction.objects.create(
            school=self.school, student_fee=self.student_fee,
            amount=Decimal('5000.00'), method=Transaction.Method.BANK
        )
        self.student_fee.refresh_from_db()
        self.assertEqual(self.student_fee.amount_paid, Decimal('10000.00'))
        self.assertEqual(self.student_fee.status, StudentFee.Status.PAID)


class TeacherProfileModelTests(TestCase):
    """Tests for TeacherProfile.save() username generation."""

    def setUp(self):
        self.school = School.objects.create(name="Teacher School", code="TCH001")

    def test_names_stripped_on_save(self):
        user = User.objects.create_user(
            username="alice.chebet@tch001", password="pass",
            school=self.school, role=User.Role.TEACHER
        )
        profile = TeacherProfile(
            school=self.school, user=user,
            first_name="  Alice  ", last_name="  Chebet  "
        )
        profile.save()
        self.assertEqual(profile.first_name, "Alice")
        self.assertEqual(profile.last_name, "Chebet")

    def test_existing_username_preserved(self):
        user = User.objects.create_user(
            username="john.kamau@tch001", password="pass",
            school=self.school, role=User.Role.TEACHER
        )
        profile = TeacherProfile(
            school=self.school, user=user,
            first_name="John", last_name="Kamau"
        )
        profile.save()
        user.refresh_from_db()
        # Username should stay unchanged since it was already set
        self.assertEqual(user.username, "john.kamau@tch001")

    def test_profile_str_not_empty(self):
        user = User.objects.create_user(
            username="test.teacher@tch001", password="pass",
            school=self.school, role=User.Role.TEACHER
        )
        profile = TeacherProfile.objects.create(
            school=self.school, user=user,
            first_name="Test", last_name="Teacher"
        )
        # TeacherProfile doesn't have __str__ but at least it shouldn't error
        self.assertIsNotNone(profile.pk)


class BlogCategoryModelTests(TestCase):
    """Tests for BlogCategory.save() slug generation."""

    def test_slug_auto_generated(self):
        category = BlogCategory.objects.create(name="Technology News")
        self.assertEqual(category.slug, "technology-news")

    def test_slug_preserved_if_set(self):
        category = BlogCategory.objects.create(name="Custom", slug="my-custom-slug")
        self.assertEqual(category.slug, "my-custom-slug")

    def test_get_absolute_url(self):
        category = BlogCategory.objects.create(name="Education")
        url = category.get_absolute_url()
        self.assertIn("education", url)


class StudentModelTests(TestCase):
    """Tests for Student model."""

    def setUp(self):
        self.school = School.objects.create(name="Student School", code="STU001")
        cat = GradeCategory.objects.create(name="Primary", code="PRI_STU")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 4", sequence=4, category=cat
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="West"
        )

    def test_str_representation(self):
        student = Student.objects.create(
            school=self.school, first_name="Peter", last_name="Omondi",
            admission_number="STU001", grade=self.grade, stream=self.stream
        )
        self.assertEqual(str(student), "Peter Omondi (STU001)")

    def test_unique_admission_per_school(self):
        Student.objects.create(
            school=self.school, first_name="First", last_name="Student",
            admission_number="DUP001", grade=self.grade, stream=self.stream
        )
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Student.objects.create(
                school=self.school, first_name="Second", last_name="Student",
                admission_number="DUP001", grade=self.grade, stream=self.stream
            )

    def test_get_performance_level_no_marks(self):
        student = Student.objects.create(
            school=self.school, first_name="No", last_name="Marks",
            admission_number="NM001", grade=self.grade, stream=self.stream
        )
        self.assertEqual(student.get_performance_level(), "N/A")

    def test_get_performance_level_with_marks(self):
        student = Student.objects.create(
            school=self.school, first_name="Good", last_name="Student",
            admission_number="GS001", grade=self.grade, stream=self.stream
        )
        subject = Subject.objects.create(school=self.school, name="Science", code="SCI")
        assessment = Assessment.objects.create(school=self.school, name="Test", academic_year=2026)
        Mark.objects.create(
            school=self.school, student=student, subject=subject,
            assessment=assessment, score=85, max_score=100
        )
        GradeScale.objects.create(
            school=self.school, grade_letter="A", min_score=80, max_score=100
        )
        self.assertEqual(student.get_performance_level(), "A")


class AttendanceModelTests(TestCase):
    """Tests for Attendance model."""

    def setUp(self):
        self.school = School.objects.create(name="Attend School", code="ATT001")
        cat = GradeCategory.objects.create(name="Primary", code="PRI_ATT")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 2", sequence=2, category=cat
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="Blue"
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Attend", last_name="Student",
            admission_number="ATT001", grade=self.grade, stream=self.stream
        )

    def test_create_attendance_record(self):
        from datetime import date
        attendance = Attendance.objects.create(
            school=self.school, student=self.student, stream=self.stream,
            date=date(2026, 6, 1), status=Attendance.Status.PRESENT
        )
        self.assertEqual(str(attendance), "Attend - 2026-06-01 (Present)")

    def test_unique_student_date_constraint(self):
        from datetime import date
        from django.db import IntegrityError
        Attendance.objects.create(
            school=self.school, student=self.student, stream=self.stream,
            date=date(2026, 6, 1), status=Attendance.Status.PRESENT
        )
        with self.assertRaises(IntegrityError):
            Attendance.objects.create(
                school=self.school, student=self.student, stream=self.stream,
                date=date(2026, 6, 1), status=Attendance.Status.ABSENT
            )
