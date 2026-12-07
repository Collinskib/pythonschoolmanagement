from django.test import TestCase
from django.urls import reverse

from portal.models import (
    Assessment, GradeCategory, GradeDefinition, LearningStage, Mark, School,
    StreamDefinition, Student, Subject, User,
)
from portal.progress_pdf import _student_marks, valid_progress_subject_ids


class ProgressRegisteredSubjectsTests(TestCase):
    """FB-2026-00159 — student progress uses only learning areas registered
    for the learner's grade in Subject Setup."""

    def setUp(self):
        self.school = School.objects.create(
            name='Progress School', code='PRG159',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@prg159', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.category = GradeCategory.objects.create(name='Junior Secondary', code='JSS-T159')
        self.other_category = GradeCategory.objects.create(name='Senior Secondary', code='SS-T159')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 9', sequence=9, category=self.category)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name='Amina', last_name='Njeri', admission_number='159001')
        self.valid = Subject.objects.create(
            school=self.school, name='Mathematics', system='CBC',
            learning_stage=LearningStage.JUNIOR_SCHOOL)
        self.valid.grade_categories.add(self.category)
        self.invalid = Subject.objects.create(
            school=self.school, name='Home Science', system='CBC',
            learning_stage=LearningStage.JUNIOR_SCHOOL)
        self.invalid.grade_categories.add(self.other_category)
        self.assessment = Assessment.objects.create(
            school=self.school, name='Term 1 CAT', academic_year=2026)
        Mark.objects.create(
            school=self.school, student=self.student, assessment=self.assessment,
            subject=self.valid, score=80, max_score=100)
        Mark.objects.create(
            school=self.school, student=self.student, assessment=self.assessment,
            subject=self.invalid, score=90, max_score=100)
        self.client.force_login(self.admin)

    def test_student_marks_exclude_unregistered_learning_area(self):
        ids = valid_progress_subject_ids(self.student)
        self.assertIn(self.valid.id, ids)
        self.assertNotIn(self.invalid.id, ids)
        self.assertEqual(
            {m.subject_id for m in _student_marks(self.student)}, {self.valid.id})

    def test_progress_web_count_uses_registered_learning_areas(self):
        resp = self.client.get(reverse('portal:progress_report'), {
            'type': 'student', 'student_query': '159001',
        })
        self.assertEqual(resp.status_code, 200)
        rows = resp.context['table_data']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['count'], 1)
        self.assertEqual(rows[0]['avg'], 80.0)

    def test_same_named_legacy_mark_row_still_counts(self):
        legacy = Subject.objects.create(
            school=self.school, name='Mathematics', system='CBC',
            learning_stage=LearningStage.JUNIOR_SCHOOL, is_active=False)
        Mark.objects.create(
            school=self.school, student=self.student, assessment=self.assessment,
            subject=legacy, score=70, max_score=100)
        self.assertIn(legacy.id, valid_progress_subject_ids(self.student))
        self.assertEqual(
            {m.subject_id for m in _student_marks(self.student)},
            {self.valid.id, legacy.id})
