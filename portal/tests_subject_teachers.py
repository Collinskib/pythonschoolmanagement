"""Regression tests for the /reports/subject-teachers/ grid.

Subjects are shared across grade categories by name (the setup wizard reuses
one Subject row and adds category links), so e.g. "English" can be tagged both
UPPER_PRIMARY and JSS. The JSS grid must keep such shared subjects while still
excluding subjects that belong only to kindergarten/primary levels.
"""
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Subject,
    SubjectAssignment, TeacherProfile,
)
from portal.views import _get_grade_valid_subject_ids

User = get_user_model()


class JSSSubjectGridTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="JSS School", code="JSS01",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@jss01", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.client.force_login(self.admin)

        self.jss = GradeCategory.objects.create(name="Junior Secondary", code="JSS")
        self.upper = GradeCategory.objects.create(name="Upper Primary", code="UPPER_PRIMARY")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=self.jss,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, name="East", grade=self.grade,
        )

        # Shared subject — linked to both JSS and Upper Primary, the way the
        # setup wizard links one row when the same name is picked in both levels
        self.english = Subject.objects.create(name="English", school=self.school)
        self.english.grade_categories.add(self.jss, self.upper)

        # JSS-only subject
        self.pre_tech = Subject.objects.create(name="Pre-Technical Studies", school=self.school)
        self.pre_tech.grade_categories.add(self.jss)

        # Primary-only subject — must not appear on the JSS grid
        self.literacy = Subject.objects.create(name="Literacy", school=self.school)
        self.literacy.grade_categories.add(self.upper)

    def _grid_subjects(self):
        response = self.client.get(reverse('portal:subject_teachers_setup'))
        self.assertEqual(response.status_code, 200)
        grouped = response.context['grouped_data']
        return {s.id for s in grouped[self.grade]['subjects']}

    def test_valid_ids_keep_shared_subjects(self):
        valid = _get_grade_valid_subject_ids(self.grade)
        self.assertIn(self.english.id, valid)
        self.assertIn(self.pre_tech.id, valid)
        self.assertNotIn(self.literacy.id, valid)

    def test_grid_shows_shared_subjects(self):
        subject_ids = self._grid_subjects()
        self.assertIn(self.english.id, subject_ids)
        self.assertIn(self.pre_tech.id, subject_ids)
        self.assertNotIn(self.literacy.id, subject_ids)

    def test_grid_keeps_shared_subjects_selected_in_available_subjects(self):
        self.grade.available_subjects.add(self.english, self.pre_tech)
        subject_ids = self._grid_subjects()
        self.assertIn(self.english.id, subject_ids)
        self.assertIn(self.pre_tech.id, subject_ids)

    def test_page_load_does_not_delete_shared_subject_assignments(self):
        teacher = TeacherProfile.objects.create(
            school=self.school, first_name="Mary", last_name="Wanjiku",
        )
        assignment = SubjectAssignment.objects.create(
            school=self.school, teacher=teacher, subject=self.english,
            grade=self.grade, stream=self.stream,
        )
        self.client.get(reverse('portal:subject_teachers_setup'))
        self.assertTrue(SubjectAssignment.objects.filter(id=assignment.id).exists())
