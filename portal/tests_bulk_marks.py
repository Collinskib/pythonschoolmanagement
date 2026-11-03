import json

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, StreamDefinition, Subject, Assessment, Student, Mark,
)

User = get_user_model()


class BulkUploadMarksSubjectsTest(TestCase):
    """The AI bulk marks uploader must only offer subjects configured for the
    selected grade in school setup (grade.available_subjects), not every
    subject in the school."""

    def setUp(self):
        self.school = School.objects.create(
            name="Bulk School", code="BLK001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@blk001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )
        self.assessment = Assessment.objects.create(
            school=self.school, name="Term 1 CAT 1", is_active=True,
        )

        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        self.kiswahili = Subject.objects.create(school=self.school, name="Kiswahili")
        # Configured for the grade in school setup:
        self.grade.available_subjects.set([self.math, self.english])

        self.client.force_login(self.admin)

    def test_lookup_returns_only_grade_subjects(self):
        response = self.client.get(
            reverse('portal:bulk_upload_marks_lookup'),
            {'stream_id': self.stream.id, 'assessment_id': self.assessment.id},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        subject_ids = {s['id'] for s in data['subjects']}
        self.assertEqual(subject_ids, {self.math.id, self.english.id})
        # subject_configs covers the grade subjects plus the wider
        # matching-fallback pool (all_subjects).
        self.assertTrue(
            {str(self.math.id), str(self.english.id)}.issubset(
                set(data['subject_configs'].keys())
            )
        )
        self.assertIn(
            str(self.kiswahili.id),
            {str(s['id']) for s in data['all_subjects']},
        )

    def test_form_subject_map_scoped_to_grade(self):
        response = self.client.get(reverse('portal:bulk_upload_marks'))
        self.assertEqual(response.status_code, 200)
        grade_subjects = response.context['grade_subjects']
        names = {s['name'] for s in grade_subjects[str(self.grade.id)]}
        self.assertEqual(names, {"Mathematics", "English"})
        self.assertNotIn("Kiswahili", names)

    def test_lookup_falls_back_to_all_subjects_when_unconfigured(self):
        # A grade with no available_subjects configured falls back to the
        # school's subject list rather than offering nothing.
        grade2 = GradeDefinition.objects.create(
            school=self.school, name="Grade 8", sequence=8,
        )
        stream2 = StreamDefinition.objects.create(
            school=self.school, grade=grade2, name="West",
        )
        response = self.client.get(
            reverse('portal:bulk_upload_marks_lookup'),
            {'stream_id': stream2.id, 'assessment_id': self.assessment.id},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(len(data['subjects']) >= 3)


class BulkUploadMarksNoStreamsTest(TestCase):
    """Schools whose grades have no streams must be able to bulk-upload marks
    at grade level — the lookup and preview accept grade_id instead of
    stream_id."""

    def setUp(self):
        self.school = School.objects.create(
            name="NoStream Marks School", code="NSM002",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@nsm002", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7,
        )
        self.student = Student.objects.create(
            school=self.school, first_name="Noa", last_name="W",
            admission_number="N1", grade=self.grade, stream=None,
        )
        self.assessment = Assessment.objects.create(
            school=self.school, name="Opener", academic_year=2026,
            term='TERM_1', is_active=True,
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        self.grade.available_subjects.set([self.subject])
        self.client.force_login(self.admin)

    def test_lookup_by_grade(self):
        resp = self.client.get(reverse('portal:bulk_upload_marks_lookup'), {
            'grade_id': self.grade.id, 'assessment_id': self.assessment.id,
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data['stream_id'])
        self.assertEqual(data['grade_id'], self.grade.id)
        self.assertEqual([s['id'] for s in data['students']], [self.student.id])
        self.assertIn(str(self.subject.id), data['subject_configs'])

    def test_lookup_by_grade_rejects_grade_with_streams(self):
        StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East")
        resp = self.client.get(reverse('portal:bulk_upload_marks_lookup'), {
            'grade_id': self.grade.id, 'assessment_id': self.assessment.id,
        })
        self.assertEqual(resp.status_code, 400)

    def test_preview_by_grade(self):
        payload = {
            'assessment_id': self.assessment.id,
            'stream_id': '',
            'grade_id': self.grade.id,
            'subject_mode': 'single',
            'single_subject_id': self.subject.id,
            'records': [{
                'adm': 'N1', 'name': 'Noa W', 'student_id': self.student.id,
                'subject_id': self.subject.id, 'subject_name': 'Mathematics',
                'score': '77', 'status': 'success',
            }],
        }
        resp = self.client.post(reverse('portal:bulk_upload_marks'), {
            'records': json.dumps(payload),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['grade'], self.grade)
        self.assertIsNone(resp.context['stream'])
        self.assertEqual(len(resp.context['stream_students']), 1)

    def test_save_grade_level_marks(self):
        resp = self.client.post(reverse('portal:bulk_upload_marks'), {
            'confirm_save': '1',
            'assessment_id': str(self.assessment.id),
            'student_id': [str(self.student.id)],
            'subject_id': [str(self.subject.id)],
            'score': ['77'],
            'max_score': ['100'],
            'paper_scores': ['{}'],
        })
        self.assertEqual(resp.status_code, 302)
        mark = Mark.objects.get(student=self.student, assessment=self.assessment)
        self.assertEqual(float(mark.score), 77.0)
