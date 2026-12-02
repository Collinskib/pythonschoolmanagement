from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, Subject, FinalExamSetup, ResultBatch,
)

User = get_user_model()


class AnalysisDashboardSubjectsTest(TestCase):
    """FB-2026-00125 — the 'New exam setup' form no longer asks the user to
    pick learning areas; the setup snapshots the grade's configured subjects
    (grade.available_subjects via _get_grade_valid_subject_ids)."""

    def setUp(self):
        self.school = School.objects.create(
            name="Analysis School", code="ANL001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@anl001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 9", sequence=9,
        )
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        self.kiswahili = Subject.objects.create(school=self.school, name="Kiswahili")
        self.grade.available_subjects.set([self.math, self.english])
        self.client.force_login(self.admin)

    def _post(self, **extra):
        data = {
            'exam_type': 'KJSEA',
            'year': '2026',
            'grade': str(self.grade.id),
            'name': 'KJSEA 2026',
        }
        data.update(extra)
        return self.client.post(reverse('portal:analysis_dashboard'), data)

    def test_setup_uses_grade_subjects_without_manual_selection(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 302)
        setup = FinalExamSetup.objects.get(school=self.school)
        self.assertEqual(setup.grade, self.grade)
        self.assertEqual(
            set(setup.subjects.values_list('id', flat=True)),
            {self.math.id, self.english.id},
        )
        self.assertTrue(ResultBatch.objects.filter(school=self.school, setup=setup).exists())

    def test_unconfigured_grade_falls_back_to_school_subjects(self):
        grade2 = GradeDefinition.objects.create(
            school=self.school, name="Grade 8", sequence=8,
        )
        resp = self.client.post(reverse('portal:analysis_dashboard'), {
            'exam_type': 'KJSEA', 'year': '2026',
            'grade': str(grade2.id), 'name': 'KJSEA 2026 g8',
        })
        self.assertEqual(resp.status_code, 302)
        setup = FinalExamSetup.objects.get(school=self.school, grade=grade2)
        # Grade 8 has the same default learning stage, so all school
        # subjects are valid — never an empty learning-areas list.
        self.assertGreaterEqual(setup.subjects.count(), 3)

    def test_posted_subject_ids_are_ignored(self):
        resp = self._post(subjects=[str(self.kiswahili.id)])
        self.assertEqual(resp.status_code, 302)
        setup = FinalExamSetup.objects.get(school=self.school)
        self.assertNotIn(self.kiswahili, setup.subjects.all())

    def test_missing_grade_does_not_create_setup(self):
        resp = self.client.post(reverse('portal:analysis_dashboard'), {
            'exam_type': 'KJSEA', 'year': '2026', 'name': 'No grade',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(FinalExamSetup.objects.filter(school=self.school).exists())

    def test_form_has_no_subject_checkboxes(self):
        resp = self.client.get(reverse('portal:analysis_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'name="subjects"')
