from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, Subject, Student, FinalExamSetup, ResultBatch,
    LearnerFinalResult,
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


class AnalysisBatchSubjectHeaderTest(TestCase):
    """FB-2026-00126 — result-entry column headers show the subject code as a
    prefix to the learning-area name (e.g. '901 Mathematics'), never the bare
    code on its own."""

    def setUp(self):
        self.school = School.objects.create(
            name="Header School", code="HDR001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@hdr001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 9", sequence=9,
        )
        self.math = Subject.objects.create(
            school=self.school, name="Mathematics", code="901",
        )
        self.arts = Subject.objects.create(
            school=self.school, name="Creative Arts", code="912",
        )
        self.setup = FinalExamSetup.objects.create(
            school=self.school, exam_type='KJSEA', year=2026,
            grade=self.grade, name="KJSEA 2026",
        )
        self.setup.subjects.set([self.math, self.arts])
        self.batch = ResultBatch.objects.create(
            school=self.school, setup=self.setup, label="KJSEA 2026 results",
        )
        Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM200", grade=self.grade,
        )
        self.client.force_login(self.admin)

    def test_headers_show_code_prefix_and_name(self):
        resp = self.client.get(reverse('portal:analysis_batch', args=[self.batch.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "901 Mathematics")
        self.assertContains(resp, "912 Creative Arts")

    def test_header_without_code_shows_name_only(self):
        self.math.code = ""
        self.math.save(update_fields=["code"])
        resp = self.client.get(reverse('portal:analysis_batch', args=[self.batch.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mathematics")
        self.assertNotContains(resp, "901")


class AnalysisSetupDeleteTests(TestCase):
    """FB-2026-00177 — admins can delete an exam setup only after the very
    explicit DELETE confirmation; results cascade with the setup."""

    def setUp(self):
        self.school = School.objects.create(
            name="Delete Analysis School", code="ANLDEL",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@anldel", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 9", sequence=9,
        )
        self.subject = Subject.objects.create(
            school=self.school, name="Mathematics", code="901",
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM900", grade=self.grade,
        )
        self.setup = FinalExamSetup.objects.create(
            school=self.school, exam_type='KJSEA', year=2026,
            grade=self.grade, name="KJSEA 2026",
        )
        self.setup.subjects.set([self.subject])
        self.batch = ResultBatch.objects.create(
            school=self.school, setup=self.setup, label="KJSEA 2026 results",
        )
        self.result = LearnerFinalResult.objects.create(
            school=self.school, batch=self.batch, student=self.student,
            subject=self.subject, level='EE1',
        )
        self.client.force_login(self.admin)
        self.url = reverse('portal:analysis_setup_delete', args=[self.setup.pk])

    def test_dashboard_shows_admin_delete_action_with_serious_prompt(self):
        resp = self.client.get(reverse('portal:analysis_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.url)
        self.assertContains(resp, 'js-serious-delete')
        self.assertContains(resp, 'FINAL WARNING')
        self.assertContains(resp, 'Type DELETE in capital letters')

    def test_delete_requires_exact_confirmation_text(self):
        resp = self.client.post(self.url, {'confirm_text': 'yes'})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(FinalExamSetup.objects.filter(pk=self.setup.pk).exists())
        self.assertTrue(ResultBatch.objects.filter(pk=self.batch.pk).exists())
        self.assertTrue(LearnerFinalResult.objects.filter(pk=self.result.pk).exists())

    def test_confirmed_delete_cascades_batches_and_results(self):
        resp = self.client.post(self.url, {'confirm_text': 'DELETE'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(FinalExamSetup.objects.filter(pk=self.setup.pk).exists())
        self.assertFalse(ResultBatch.objects.filter(pk=self.batch.pk).exists())
        self.assertFalse(LearnerFinalResult.objects.filter(pk=self.result.pk).exists())

    def test_non_admin_cannot_delete_exam_setup(self):
        teacher = User.objects.create_user(
            username="teacher@anldel", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.force_login(teacher)
        resp = self.client.post(self.url, {'confirm_text': 'DELETE'})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(FinalExamSetup.objects.filter(pk=self.setup.pk).exists())

    def test_cannot_delete_other_schools_exam_setup(self):
        other_school = School.objects.create(
            name="Other Analysis School", code="OTHANL",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        other_grade = GradeDefinition.objects.create(
            school=other_school, name="Grade 9", sequence=9,
        )
        other = FinalExamSetup.objects.create(
            school=other_school, exam_type='KJSEA', year=2026, grade=other_grade,
        )
        resp = self.client.post(
            reverse('portal:analysis_setup_delete', args=[other.pk]),
            {'confirm_text': 'DELETE'})
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(FinalExamSetup.objects.filter(pk=other.pk).exists())
