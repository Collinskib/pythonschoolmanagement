from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    Assessment as ReportCardAssessment, GradeCategory, GradeDefinition, Mark,
    Notification, ParentStudentLink, School, StreamDefinition, Student,
    Subject, User,
)
from assessments.analytics_views import cbc_level
from assessments.models import (
    AssessmentPaper, ExamAttempt, ExamResponse, PaperAssignment, PaperItem,
    Question,
)


class AnalyticsTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='AN School', code='AN001', approval_status='APPROVED',
            is_paid=True,
        )
        self.t_user = User.objects.create_user(
            username='teacher@an', password='password',
            role=User.Role.TEACHER, school=self.school,
            first_name='Teach', last_name='Er',
        )
        self.parent = User.objects.create_user(
            username='parent@an', password='password',
            role=User.Role.PARENT, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.math = Subject.objects.create(
            school=self.school, name='Mathematics', code='MAT',
        )
        self.student = Student.objects.create(
            school=self.school, first_name='Amina', last_name='K',
            admission_number='ADM001', grade=self.grade, stream=self.stream,
        )
        self.student.set_exam_pin('12345')
        self.student.save()
        ParentStudentLink.objects.create(
            school=self.school, parent=self.parent, student=self.student,
        )

        self.paper = AssessmentPaper.objects.create(
            school=self.school, title='Maths CAT', subject=self.math,
            grade=self.grade, status='PUBLISHED', duration_minutes=30,
            created_by=self.t_user,
        )
        self.mcq = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='MCQ', text='2+2?', options=['3', '4', '5'], correct_option=1, marks=2,
        )
        self.essay = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='ESSAY', text='Explain', expected_answer='rubric', marks=8,
        )
        self.item1 = PaperItem.objects.create(paper=self.paper, question=self.mcq, order=1, marks=2)
        self.item2 = PaperItem.objects.create(paper=self.paper, question=self.essay, order=2, marks=8)
        now = timezone.now()
        self.assignment = PaperAssignment.objects.create(
            school=self.school, paper=self.paper, stream=self.stream,
            open_at=now - timedelta(hours=1), close_at=now + timedelta(hours=2),
            shuffle_questions=False, shuffle_options=False,
            created_by=self.t_user,
        )

    def login_learner(self):
        return self.client.post(reverse('assessments:learner_login'), {
            'school_code': 'AN001', 'admission_number': 'ADM001', 'pin': '12345',
        })

    def submitted_attempt(self, mcq_correct=True):
        self.login_learner()
        self.client.post(reverse('assessments:exam_start', args=[self.assignment.pk]))
        attempt = ExamAttempt.objects.get(student=self.student)
        self.client.post(
            reverse('assessments:exam_save', args=[attempt.pk]),
            data='{"answers": {"%d": {"option": %d}, "%d": {"text": "my essay"}}}'
                 % (self.item1.pk, 1 if mcq_correct else 0, self.item2.pk),
            content_type='application/json',
        )
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        self.client.session.flush()
        return ExamAttempt.objects.get(student=self.student)


class CbcLevelTests(TestCase):
    def test_bands(self):
        self.assertEqual(cbc_level(95)[0], 'EE')
        self.assertEqual(cbc_level(80)[0], 'EE')
        self.assertEqual(cbc_level(79.9)[0], 'ME')
        self.assertEqual(cbc_level(60)[0], 'ME')
        self.assertEqual(cbc_level(59.9)[0], 'AE')
        self.assertEqual(cbc_level(40)[0], 'AE')
        self.assertEqual(cbc_level(39.9)[0], 'BE')
        self.assertEqual(cbc_level(0)[0], 'BE')


class AnalyticsTests(AnalyticsTestBase):
    def test_analytics_page_renders(self):
        attempt = self.submitted_attempt()
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:assignment_analytics',
                                       args=[self.assignment.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Class ranking')
        self.assertContains(resp, 'Item analysis')
        self.assertContains(resp, 'Amina K')

    def test_staff_scoping(self):
        other = School.objects.create(name='Other', code='OT001', approval_status='APPROVED')
        other_user = User.objects.create_user(
            username='t2@ot', password='x', role=User.Role.TEACHER, school=other,
        )
        self.client.force_login(other_user)
        resp = self.client.get(reverse('assessments:assignment_analytics',
                                       args=[self.assignment.pk]))
        self.assertEqual(resp.status_code, 404)


class ExportMarksTests(AnalyticsTestBase):
    def setUp(self):
        super().setUp()
        self.report_card = ReportCardAssessment.objects.create(
            school=self.school, name='Term 1 Exam', academic_year=2026,
        )

    def _mark_essay(self, attempt, marks='8'):
        self.client.post(reverse('assessments:attempt_mark', args=[attempt.pk]), {
            f'marks_{self.item2.pk}': marks,
        })

    def test_export_creates_marks(self):
        attempt = self.submitted_attempt()
        self.client.force_login(self.t_user)
        self._mark_essay(attempt, '8')  # fully marked → 10/10
        resp = self.client.post(
            reverse('assessments:export_to_marks', args=[self.assignment.pk]),
            {'report_assessment': self.report_card.pk},
        )
        mark = Mark.objects.get(student=self.student, assessment=self.report_card)
        self.assertEqual(mark.score, Decimal('10'))
        self.assertEqual(mark.max_score, 10)
        self.assertEqual(mark.subject, self.math)

    def test_export_updates_existing(self):
        Mark.objects.create(
            school=self.school, student=self.student, assessment=self.report_card,
            subject=self.math, max_score=10, score=5,
        )
        attempt = self.submitted_attempt()
        self.client.force_login(self.t_user)
        self._mark_essay(attempt, '8')
        self.client.post(
            reverse('assessments:export_to_marks', args=[self.assignment.pk]),
            {'report_assessment': self.report_card.pk},
        )
        mark = Mark.objects.get(student=self.student, assessment=self.report_card)
        self.assertEqual(mark.score, Decimal('10'))

    def test_pending_attempts_not_exported(self):
        attempt = self.submitted_attempt()
        # essay still unmarked → attempt stays pending → skipped
        self.client.force_login(self.t_user)
        self.client.post(
            reverse('assessments:export_to_marks', args=[self.assignment.pk]),
            {'report_assessment': self.report_card.pk},
        )
        self.assertEqual(Mark.objects.filter(student=self.student).count(), 0)


class ParentNotificationTests(AnalyticsTestBase):
    def test_assignment_creation_notifies_parents(self):
        paper2 = AssessmentPaper.objects.create(
            school=self.school, title='English CAT', subject=self.math,
            grade=self.grade, status='PUBLISHED', created_by=self.t_user,
        )
        self.client.force_login(self.t_user)
        now = timezone.now()
        self.client.post(reverse('assessments:paper_assign', args=[paper2.pk]), {
            'streams': [str(self.stream.pk)],
            'open_at': (now + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M'),
            'close_at': (now + timedelta(hours=5)).strftime('%Y-%m-%dT%H:%M'),
            'max_attempts': '1',
        })
        self.assertTrue(Notification.objects.filter(
            recipient=self.parent, title__contains='English CAT',
        ).exists())

    def test_release_notifies_parent(self):
        attempt = self.submitted_attempt()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:attempt_mark', args=[attempt.pk]), {
            f'marks_{self.item2.pk}': '8',
        })
        self.client.post(reverse('assessments:attempt_release', args=[attempt.pk]))
        notif = Notification.objects.filter(
            recipient=self.parent, dedupe_key=f'exam-result-{attempt.pk}',
        )
        self.assertTrue(notif.exists())
        self.assertIn('10/10', notif.first().body)
