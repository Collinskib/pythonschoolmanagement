from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, Student, Subject, Assessment, Mark,
)

User = get_user_model()


class TranscriptAssessmentFilterTest(TestCase):
    """Transcripts must not show assessments scoped to other grades."""

    def setUp(self):
        self.school = School.objects.create(
            name="Transcript School", code="TRS001",
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,)
        self.admin = User.objects.create_user(
            username="admin@trs001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.g7 = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7)
        self.g9 = GradeDefinition.objects.create(
            school=self.school, name="Grade 9", sequence=9)
        self.student = Student.objects.create(
            school=self.school, first_name="Lena", last_name="K",
            admission_number="T1", grade=self.g7,
        )
        self.math = Subject.objects.create(school=self.school, name="Mathematics")

        self.all_school = Assessment.objects.create(
            school=self.school, name="Whole School Opener",
            academic_year=2026, term='TERM_1', type=Assessment.Type.ALL_CLASSES,
        )
        self.g7_only = Assessment.objects.create(
            school=self.school, name="G7 Mid Term",
            academic_year=2026, term='TERM_1', type=Assessment.Type.SPECIFIC_CLASSES,
        )
        self.g7_only.applicable_grades.set([self.g7])
        self.g9_only = Assessment.objects.create(
            school=self.school, name="G9 CAT",
            academic_year=2026, term='TERM_1', type=Assessment.Type.SPECIFIC_CLASSES,
        )
        self.g9_only.applicable_grades.set([self.g9])

        # Marks so the transcript renders at all.
        for a in (self.all_school, self.g7_only):
            Mark.objects.create(
                school=self.school, student=self.student,
                assessment=a, subject=self.math, score=70, max_score=100,
            )
        self.client.force_login(self.admin)

    def test_excludes_other_grades_assessments(self):
        resp = self.client.get(
            reverse('portal:transcripts_html'),
            {'year': 2026, 'grade_id': self.g7.id},
        )
        self.assertEqual(resp.status_code, 200)
        ctx = resp.context['term_assessments']
        shown_names = {a.name for term in ctx.values() for a in term}
        self.assertIn('Whole School Opener', shown_names)
        self.assertIn('G7 Mid Term', shown_names)
        self.assertNotIn('G9 CAT', shown_names)

    def test_grade9_transcript_includes_its_own(self):
        s9 = Student.objects.create(
            school=self.school, first_name="Dan", last_name="O",
            admission_number="T9", grade=self.g9,
        )
        Mark.objects.create(
            school=self.school, student=s9, assessment=self.g9_only,
            subject=self.math, score=60, max_score=100,
        )
        resp = self.client.get(
            reverse('portal:transcripts_html'),
            {'year': 2026, 'grade_id': self.g9.id},
        )
        self.assertEqual(resp.status_code, 200)
        shown_names = {a.name for t in resp.context['term_assessments'].values() for a in t}
        self.assertIn('G9 CAT', shown_names)
        self.assertIn('Whole School Opener', shown_names)
        self.assertNotIn('G7 Mid Term', shown_names)

    def test_rows_have_report_card_fields(self):
        """Each subject row carries mean/grade/comment/teacher like the report card."""
        resp = self.client.get(
            reverse('portal:transcripts_html'),
            {'year': 2026, 'grade_id': self.g7.id},
        )
        row = resp.context['reports'][0]['subject_rows'][0]
        self.assertEqual(row['subject'].name, 'Mathematics')
        self.assertEqual(row['mean'], 70.0)
        self.assertEqual(row['grade'], 'ME1')  # 58-74 CBC
        self.assertTrue(row['comment'])
        # term summary carries points display like the report card
        t1 = resp.context['reports'][0]['term_summaries']['TERM_1']
        self.assertEqual(t1['mean'], 70.0)
        self.assertEqual(t1['points_display'], '6 ME1')
        # cancelled marks render as Y, excluded from the mean
        eng = Subject.objects.create(school=self.school, name="English")
        Mark.objects.create(
            school=self.school, student=self.student,
            assessment=self.all_school, subject=eng,
            score=-1, max_score=100,
        )
        resp = self.client.get(
            reverse('portal:transcripts_html'),
            {'year': 2026, 'grade_id': self.g7.id},
        )
        eng_row = next(r for r in resp.context['reports'][0]['subject_rows']
                       if r['subject'].name == 'English')
        cells = eng_row['assessment_scores']
        self.assertTrue(any(v['cancelled'] for v in cells.values()))
        self.assertEqual(eng_row['grade'], 'Y')

    def test_subject_code_column(self):
        """FB-2026-00135 — transcripts show the subject Code column (same
        field as the report card) only when a subject has a code set."""
        url = reverse('portal:transcripts_html')
        params = {'year': 2026, 'grade_id': self.g7.id}

        resp = self.client.get(url, params)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['has_subject_codes'])
        self.assertNotContains(resp, '>Code<')

        self.math.code = '903'
        self.math.save(update_fields=['code'])
        resp = self.client.get(url, params)
        self.assertTrue(resp.context['has_subject_codes'])
        self.assertContains(resp, '>Code<')
        self.assertContains(resp, '>903<')

    def test_same_knec_code_variants_fold_into_catalog_name(self):
        """FB-2026-00148 — 'Agriculture' and 'Agriculture & Nutrition' share
        KNEC code 910; the transcript prints one row under the catalog name
        with marks from both subjects counted."""
        agr = Subject.objects.create(
            school=self.school, name="Agriculture", code="910")
        agr_nut = Subject.objects.create(
            school=self.school, name="Agriculture & Nutrition", code="910")
        t2 = Assessment.objects.create(
            school=self.school, name="Term 2 Check",
            academic_year=2026, term='TERM_2', type=Assessment.Type.ALL_CLASSES,
        )
        for assessment, sub, score in (
            (self.all_school, agr, 60), (t2, agr_nut, 80),
        ):
            Mark.objects.create(
                school=self.school, student=self.student,
                assessment=assessment, subject=sub,
                score=score, max_score=100,
            )
        resp = self.client.get(
            reverse('portal:transcripts_html'),
            {'year': 2026, 'grade_id': self.g7.id},
        )
        self.assertEqual(resp.status_code, 200)
        rows = resp.context['reports'][0]['subject_rows']
        agri_rows = [r for r in rows if 'agriculture' in r['subject'].name.lower()]
        self.assertEqual(len(agri_rows), 1)
        self.assertEqual(agri_rows[0]['subject'].name, 'Agriculture & Nutrition')
        self.assertEqual(agri_rows[0]['mean'], 70.0)
