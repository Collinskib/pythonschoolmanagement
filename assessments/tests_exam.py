from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student,
    Subject, User,
)
from assessments.models import (
    AssessmentPaper, ExamAttempt, ExamGrant, ExamResponse, PaperAssignment,
    PaperItem, Question,
)


class ExamTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Exam School', code='EXM01', approval_status='APPROVED',
            is_paid=True,
        )
        self.t_user = User.objects.create_user(
            username='teacher@exm', password='password',
            role=User.Role.TEACHER, school=self.school,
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
        self.student2 = Student.objects.create(
            school=self.school, first_name='Brian', last_name='M',
            admission_number='ADM002', grade=self.grade, stream=self.stream,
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
        self.tf = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='TRUE_FALSE', text='10 is even', correct_bool=True, marks=1,
        )
        self.essay = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='ESSAY', text='Explain fractions', expected_answer='rubric', marks=5,
        )
        self.item1 = PaperItem.objects.create(paper=self.paper, question=self.mcq, order=1, marks=2)
        self.item2 = PaperItem.objects.create(paper=self.paper, question=self.tf, order=2, marks=1)
        self.item3 = PaperItem.objects.create(paper=self.paper, question=self.essay, order=3, marks=5)
        now = timezone.now()
        self.assignment = PaperAssignment.objects.create(
            school=self.school, paper=self.paper, stream=self.stream,
            open_at=now - timedelta(hours=1), close_at=now + timedelta(hours=2),
            shuffle_questions=False, shuffle_options=False,
            created_by=self.t_user,
        )

    def login_learner(self, student=None, pin='12345'):
        student = student or self.student
        return self.client.post(reverse('assessments:learner_login'), {
            'school_code': 'EXM01', 'admission_number': student.admission_number,
            'pin': pin,
        })

    def start_attempt(self):
        return self.client.post(reverse('assessments:exam_start', args=[self.assignment.pk]))


class LearnerAuthTests(ExamTestBase):
    def test_login_success(self):
        resp = self.login_learner()
        self.assertRedirects(resp, reverse('assessments:learner_dashboard'))
        self.assertEqual(self.client.session['learner_student_id'], self.student.pk)

    def test_login_wrong_pin(self):
        self.login_learner(pin='00000')
        self.assertIsNone(self.client.session.get('learner_student_id'))

    def test_login_wrong_school_code(self):
        resp = self.client.post(reverse('assessments:learner_login'), {
            'school_code': 'NOPE', 'admission_number': 'ADM001', 'pin': '12345',
        })
        self.assertIsNone(self.client.session.get('learner_student_id'))

    def test_dashboard_requires_login(self):
        resp = self.client.get(reverse('assessments:learner_dashboard'))
        self.assertRedirects(resp, reverse('assessments:learner_login'))


class AttemptFlowTests(ExamTestBase):
    def setUp(self):
        super().setUp()
        self.login_learner()

    def test_dashboard_shows_assignment(self):
        resp = self.client.get(reverse('assessments:learner_dashboard'))
        self.assertContains(resp, 'Maths CAT')

    def test_start_creates_attempt_with_deadline(self):
        resp = self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.assertRedirects(resp, reverse('assessments:exam_take', args=[attempt.pk]))
        self.assertEqual(attempt.attempt_no, 1)
        self.assertAlmostEqual(
            (attempt.deadline - attempt.started_at).total_seconds(),
            30 * 60, delta=5,
        )

    def test_second_start_resumes_same_attempt(self):
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        resp = self.start_attempt()
        self.assertRedirects(resp, reverse('assessments:exam_take', args=[attempt.pk]))
        self.assertEqual(ExamAttempt.objects.count(), 1)

    def test_take_page_renders_questions(self):
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        resp = self.client.get(reverse('assessments:exam_take', args=[attempt.pk]))
        self.assertContains(resp, '2+2?')
        self.assertContains(resp, 'Explain fractions')

    def test_autosave_then_submit_automarks(self):
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        # MCQ display index 1 ('4') — correct
        resp = self.client.post(
            reverse('assessments:exam_save', args=[attempt.pk]),
            data='{"answers": {"%d": {"option": 1}, "%d": {"bool": true}, "%d": {"text": "halves of a whole"}}, "flags": {"%d": true}, "tab_switches": 2}'
                 % (self.item1.pk, self.item2.pk, self.item3.pk, self.item3.pk),
            content_type='application/json',
        )
        self.assertJSONEqual(resp.content, {'ok': True, 'seconds_left': resp.json()['seconds_left'],
                                            'saved_at': resp.json()['saved_at']})
        self.assertEqual(ExamResponse.objects.count(), 3)
        r = ExamResponse.objects.get(item=self.item3)
        self.assertTrue(r.is_flagged)
        attempt.refresh_from_db()
        self.assertEqual(attempt.tab_switches, 2)

        resp = self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'SUBMITTED')
        # objective: 2 (MCQ) + 1 (TF) = 3; essay pending
        self.assertEqual(attempt.score, Decimal('3'))
        self.assertEqual(attempt.pending_marks_count, 1)
        self.assertRedirects(resp, reverse('assessments:exam_result', args=[attempt.pk]))

    def test_submit_with_wrong_answers(self):
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.client.post(
            reverse('assessments:exam_save', args=[attempt.pk]),
            data='{"answers": {"%d": {"option": 0}, "%d": {"bool": false}}}' % (self.item1.pk, self.item2.pk),
            content_type='application/json',
        )
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, Decimal('0'))

    def test_save_after_deadline_finalizes(self):
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        ExamAttempt.objects.filter(pk=attempt.pk).update(deadline=timezone.now() - timedelta(minutes=1))
        resp = self.client.post(
            reverse('assessments:exam_save', args=[attempt.pk]),
            data='{"answers": {}}', content_type='application/json',
        )
        self.assertTrue(resp.json()['finalized'])
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'SUBMITTED')
        self.assertTrue(attempt.auto_submitted)

    def test_attempts_exhausted(self):
        self.login_learner()
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        resp = self.start_attempt()
        # max_attempts=1 → bounced back to briefing, no second attempt
        self.assertEqual(ExamAttempt.objects.count(), 1)

    def test_grant_extra_attempt(self):
        ExamGrant.objects.create(
            school=self.school, assignment=self.assignment, student=self.student,
            extra_attempts=1, reason='Power cut', created_by=self.t_user,
        )
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        self.start_attempt()
        self.assertEqual(ExamAttempt.objects.count(), 2)

    def test_other_learners_attempt_forbidden(self):
        self.login_learner()
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        # second learner logs in after the first logs out
        self.client.get(reverse('assessments:learner_logout'))
        self.student2.set_exam_pin('99999')
        self.student2.save()
        self.login_learner(student=self.student2, pin='99999')
        self.assertEqual(self.client.session['learner_student_id'], self.student2.pk)
        resp = self.client.get(reverse('assessments:exam_take', args=[attempt.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_closed_window_no_start(self):
        self.assignment.close_at = timezone.now() - timedelta(minutes=1)
        self.assignment.save()
        self.login_learner()
        self.start_attempt()
        self.assertEqual(ExamAttempt.objects.count(), 0)


class MarkingFlowTests(ExamTestBase):
    def _submitted_attempt(self):
        self.login_learner()
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.client.post(
            reverse('assessments:exam_save', args=[attempt.pk]),
            data='{"answers": {"%d": {"option": 1}, "%d": {"text": "parts of a whole"}}}'
                 % (self.item1.pk, self.item3.pk),
            content_type='application/json',
        )
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.client.session.flush()
        return attempt

    def test_marking_queue_lists_assignment(self):
        self._submitted_attempt()
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:marking_queue'))
        self.assertContains(resp, 'Maths CAT')
        self.assertContains(resp, '1 to mark')

    def test_teacher_marks_subjective(self):
        attempt = self._submitted_attempt()
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:attempt_mark', args=[attempt.pk]), {
            f'marks_{self.item3.pk}': '4', f'comment_{self.item3.pk}': 'Good work',
        })
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'MARKED')
        self.assertEqual(attempt.score, Decimal('6'))  # 2 MCQ + 4 essay
        r = ExamResponse.objects.get(attempt=attempt, item=self.item3)
        self.assertEqual(r.marker_comment, 'Good work')

    def test_marks_capped_at_item_marks(self):
        attempt = self._submitted_attempt()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:attempt_mark', args=[attempt.pk]), {
            f'marks_{self.item3.pk}': '99',
        })
        r = ExamResponse.objects.get(attempt=attempt, item=self.item3)
        self.assertIsNone(r.marks_awarded)  # rejected, still pending

    def test_release_flow(self):
        attempt = self._submitted_attempt()
        self.client.force_login(self.t_user)
        # can't release while pending marks
        self.client.post(reverse('assessments:attempt_release', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertNotEqual(attempt.status, 'RELEASED')

        self.client.post(reverse('assessments:attempt_mark', args=[attempt.pk]), {
            f'marks_{self.item3.pk}': '4',
        })
        self.client.post(reverse('assessments:attempt_release', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'RELEASED')

        # learner can now see the result with feedback
        self.client.session.flush()
        self.login_learner()
        resp = self.client.get(reverse('assessments:exam_result', args=[attempt.pk]))
        self.assertContains(resp, '6')
        self.assertContains(resp, '4')  # correct MCQ answer '4'

    def test_unreleased_result_hidden(self):
        attempt = self._submitted_attempt()
        self.login_learner()
        resp = self.client.get(reverse('assessments:exam_result', args=[attempt.pk]))
        self.assertContains(resp, 'awaiting')  # generic awaiting text, not score

    def test_release_all(self):
        # paper with only objective items → submitted fully marked
        paper2 = AssessmentPaper.objects.create(
            school=self.school, title='Obj paper', subject=self.math,
            grade=self.grade, status='PUBLISHED',
        )
        PaperItem.objects.create(paper=paper2, question=self.mcq, order=1, marks=2)
        now = timezone.now()
        a2 = PaperAssignment.objects.create(
            school=self.school, paper=paper2, stream=self.stream,
            open_at=now - timedelta(hours=1), close_at=now + timedelta(hours=2),
            created_by=self.t_user,
        )
        self.login_learner()
        self.client.post(reverse('assessments:exam_start', args=[a2.pk]))
        attempt = ExamAttempt.objects.get(assignment=a2)
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        self.client.session.flush()

        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:assignment_release_all', args=[a2.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'RELEASED')


class StaffPagesRenderTests(ExamTestBase):
    def test_staff_pages_render(self):
        self.login_learner()
        self.start_attempt()
        attempt = ExamAttempt.objects.get()
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        self.client.session.flush()
        self.client.force_login(self.t_user)
        for url in [
            reverse('assessments:marking_queue'),
            reverse('assessments:assignment_results', args=[self.assignment.pk]),
            reverse('assessments:attempt_mark', args=[attempt.pk]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'{url} -> {resp.status_code}')

    def test_learner_pages_render(self):
        self.login_learner()
        for url in [
            reverse('assessments:learner_dashboard'),
            reverse('assessments:exam_briefing', args=[self.assignment.pk]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'{url} -> {resp.status_code}')
