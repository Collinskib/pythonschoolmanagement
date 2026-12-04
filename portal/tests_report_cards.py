from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, StreamDefinition, Student, Subject, Assessment, Mark,
)
from portal.views import get_grade_points

User = get_user_model()


class ReportCardPointsTest(TestCase):
    """Report cards award points from the grading scale (EE1=8 … BE2=1) and
    the per-subject Deviation column must show the difference in points."""

    def setUp(self):
        self.school = School.objects.create(
            name="Points School", code="PTS001",
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,)
        self.admin = User.objects.create_user(
            username="admin@pts001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )
        self.student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name="Ann", last_name="Chebet", admission_number="101",
        )
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")

        self.prev_assessment = Assessment.objects.create(
            school=self.school, name="Opener", is_active=True,
        )
        self.assessment = Assessment.objects.create(
            school=self.school, name="End Term", is_active=True,
        )

        # Previous term: Mathematics 80 (EE2 = 7 pts)
        Mark.objects.create(
            school=self.school, student=self.student, subject=self.math,
            assessment=self.prev_assessment, score=80, max_score=100,
        )
        # Current: Mathematics 60 (ME1 = 6 pts), English 25 (AE2 = 3 pts)
        Mark.objects.create(
            school=self.school, student=self.student, subject=self.math,
            assessment=self.assessment, score=60, max_score=100,
        )
        Mark.objects.create(
            school=self.school, student=self.student, subject=self.english,
            assessment=self.assessment, score=25, max_score=100,
        )

        self.client.force_login(self.admin)

    def _generate(self):
        return self.client.get(
            reverse('portal:generate_reports_html'),
            {
                'assessment_id': [self.assessment.id],
                'student_id': self.student.id,
                'system': 'CBC',
            },
        )

    def test_get_grade_points_boundaries(self):
        cases = [
            (100, 8), (90, 8), (89.9, 7), (75, 7), (58, 6), (57.9, 5),
            (41, 5), (40.9, 4), (31, 4), (30.9, 3), (21, 3), (20.9, 2),
            (11, 2), (10.9, 1), (0, 1),
        ]
        for score, expected in cases:
            self.assertEqual(get_grade_points(score, 'CBC'), expected, score)

    def test_total_points_sums_grade_points(self):
        response = self._generate()
        self.assertEqual(response.status_code, 200)
        report = response.context['reports'][0]
        # ME1 (60) = 6 pts + AE2 (25) = 3 pts
        self.assertEqual(report['total_points'], 9)
        # Average points per subject: 9 / 2 = 4.5
        self.assertEqual(report['avg_points'], 4.5)

    def test_deviation_column_is_in_points(self):
        response = self._generate()
        self.assertEqual(response.status_code, 200)
        marks = {m['subject'].name: m for m in response.context['reports'][0]['marks']}
        # Mathematics: EE2 (7) -> ME1 (6) = -1 point
        self.assertEqual(marks['Mathematics']['deviation'], '-1')
        # English has no previous assessment -> no deviation
        self.assertEqual(marks['English']['deviation'], '-')

    def test_trend_and_compact_remarks_footer_render(self):
        """FB-2026-00127 — the performance-trend box and the squeezed
        remarks/signature footer both render on the report card."""
        response = self._generate()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('trend-box', content)
        self.assertIn('Performance Trend', content)
        self.assertIn('remarks-footer', content)
        self.assertIn("Class Teacher", content)
        # compact footer metrics requested by the school
        self.assertIn('min-h-[13px]', content)
        self.assertIn('border-b border-slate-200 relative h-4', content)
