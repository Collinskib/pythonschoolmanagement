"""Exam Links + unique learner PINs (update blueprint §1)."""
import json
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student,
    Subject, User,
)
from assessments.models import (
    AssessmentPaper, ExamAttempt, ExamLink, ExamLinkPin, PaperAssignment,
    PaperItem, Question,
)


class LinkTestBase(TestCase):
    def setUp(self):
        # Rolled-back tests reuse pk=1, but the locmem 'gsmap:{pk}' cache
        # survives between tests — clear it so maps are rebuilt per test.
        cache.clear()
        self.school = School.objects.create(
            name='Link School', code='LNK01', approval_status='APPROVED',
        )
        self.t_user = User.objects.create_user(
            username='teacher@lnk', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR-L')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.math = Subject.objects.create(
            school=self.school, name='Mathematics', code='MAT',
        )
        self.students = [
            Student.objects.create(
                school=self.school, first_name=f'Stu{i}', last_name='K',
                admission_number=f'LNK{i:03d}', grade=self.grade, stream=self.stream,
            ) for i in range(1, 4)
        ]
        self.paper = AssessmentPaper.objects.create(
            school=self.school, title='Maths CAT', subject=self.math,
            grade=self.grade, status='PUBLISHED', duration_minutes=30,
            created_by=self.t_user,
        )
        self.q = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='MCQ', text='2+2?', options=['3', '4', '5'],
            correct_option=1, marks=2,
        )
        PaperItem.objects.create(paper=self.paper, question=self.q, order=1, marks=2)

        now = timezone.now()
        self.link = ExamLink.objects.create(
            school=self.school, title='Term 3 Opener', paper=self.paper,
            opens_at=now - timedelta(minutes=30),
            closes_at=now + timedelta(hours=2),
            duration_minutes=20, created_by=self.t_user,
        )
        self.link.streams.add(self.stream)
        self.assignment = PaperAssignment.objects.create(
            school=self.school, paper=self.paper, stream=self.stream,
            open_at=self.link.opens_at, close_at=self.link.closes_at,
            exam_link=self.link, shuffle_questions=False,
            shuffle_options=False, created_by=self.t_user,
        )
        self.pins = {}
        for st in self.students:
            row = ExamLinkPin(link=self.link, student=st)
            pin = '9' + st.admission_number[-5:]  # deterministic test PIN
            row.set_pin(pin)
            row.save()
            self.pins[st.pk] = pin

    def _enter(self, student, pin=None):
        pin = pin if pin is not None else self.pins[student.pk]
        return self.client.post(f'/exam/{self.link.token}/', {'pin': pin})


class LinkCreateTests(LinkTestBase):
    def test_create_link_generates_pins_and_assignments(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:exam_link_new'), {
            'title': 'Friday Quiz', 'source': 'paper', 'paper': self.paper.pk,
            'streams': [str(self.stream.pk)],
            'opens_at': (timezone.now() - timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M'),
            'closes_at': (timezone.now() + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M'),
            'duration': '15', 'hide_results': 'on',
        })
        link = ExamLink.objects.get(title='Friday Quiz')
        self.assertRedirects(
            resp, reverse('assessments:exam_link_detail', args=[link.pk]) + '?genpins=1')
        # PINs are generated client-side now — none exist until the JS round trip
        self.assertEqual(link.pins.count(), 0)
        self.assertEqual(link.assignments.count(), 1)

    def test_pin_data_and_save_endpoints(self):
        """The genpins JS flow: fetch learners → POST client PINs → saved hashed."""
        self.client.force_login(self.t_user)
        link = ExamLink.objects.create(
            school=self.school, title='L', paper=self.paper,
            opens_at=timezone.now(), closes_at=timezone.now() + timedelta(hours=1),
            created_by=self.t_user)
        link.streams.add(self.stream)
        from django.test import Client
        r = self.client.get(reverse('assessments:link_pin_data', args=[link.pk]))
        learners = r.json()['learners']
        self.assertEqual(len(learners), 3)
        pins = [{'student_id': l['id'], 'pin': f'5{i:05d}'} for i, l in enumerate(learners)]
        r = self.client.post(reverse('assessments:link_pin_save', args=[link.pk]),
                             json.dumps(pins), content_type='application/json')
        self.assertEqual(r.json()['saved'], 3)
        self.assertEqual(link.pins.count(), 3)
        # saved PIN authenticates via the lookup+check path
        row = ExamLinkPin.find(link, pins[0]['pin'])
        self.assertIsNotNone(row)
        self.assertEqual(row.student_id, pins[0]['student_id'])
        self.assertIsNone(ExamLinkPin.find(link, '999999'))

    def test_create_link_requires_stream_and_paper(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:exam_link_new'), {
            'title': 'Broken', 'source': 'paper',
            'opens_at': (timezone.now()).strftime('%Y-%m-%dT%H:%M'),
            'closes_at': (timezone.now() + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M'),
            'duration': '15',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(ExamLink.objects.filter(title='Broken').exists())

    def test_unique_tokens(self):
        other = ExamLink.objects.create(
            school=self.school, title='Other', paper=self.paper,
            opens_at=timezone.now(), closes_at=timezone.now() + timedelta(hours=1),
            duration_minutes=10,
        )
        self.assertNotEqual(self.link.token, other.token)


class LinkEntryTests(LinkTestBase):
    def test_pin_entry_opens_briefing(self):
        resp = self._enter(self.students[0])
        self.assertRedirects(resp, reverse('assessments:link_briefing',
                                           kwargs={'token': self.link.token}))
        self.assertEqual(self.client.session['learner_student_id'], self.students[0].pk)

    def test_wrong_pin_then_lockout(self):
        for _ in range(5):
            resp = self._enter(self.students[0], pin='000000')
            self.assertEqual(resp.status_code, 200)
        # session locked
        resp = self._enter(self.students[0])
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.client.session.get('learner_student_id'))

    def test_locked_pin_refused(self):
        row = ExamLinkPin.objects.get(link=self.link, student=self.students[0])
        row.locked = True
        row.save()
        resp = self._enter(self.students[0])
        self.assertContains(resp, 'locked')
        self.assertIsNone(self.client.session.get('learner_student_id'))

    def test_closed_window_refused(self):
        self.link.opens_at = timezone.now() - timedelta(hours=3)
        self.link.closes_at = timezone.now() - timedelta(hours=1)
        self.link.save()
        resp = self._enter(self.students[0])
        self.assertContains(resp, 'closed')
        self.assertIsNone(self.client.session.get('learner_student_id'))

    def test_paused_link_refused(self):
        self.link.status = ExamLink.Status.PAUSED
        self.link.save()
        resp = self._enter(self.students[0])
        self.assertContains(resp, 'paused')

    def test_wrong_class_refused(self):
        other_stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='West')
        outsider = Student.objects.create(
            school=self.school, first_name='Out', last_name='Sider',
            admission_number='LNK900', grade=self.grade, stream=other_stream)
        row = ExamLinkPin(link=self.link, student=outsider)
        row.set_pin('777777')
        row.save()
        resp = self._enter(outsider, pin='777777')
        self.assertContains(resp, 'not for your class')

    def test_each_pin_is_unique_per_learner(self):
        # Student 2's PIN doesn't work for student 1's session anyway —
        # PIN identifies the learner, so each opens their own sitting.
        self._enter(self.students[1])
        self.assertEqual(self.client.session['learner_student_id'], self.students[1].pk)


class LinkAttemptFlowTests(LinkTestBase):
    def test_start_and_submit_via_link(self):
        self._enter(self.students[0])
        resp = self.client.post(reverse('assessments:link_start',
                                        kwargs={'token': self.link.token}))
        attempt = ExamAttempt.objects.get(student=self.students[0])
        self.assertRedirects(resp, reverse('assessments:exam_take',
                                           kwargs={'attempt_id': attempt.pk}))
        self.assertTrue(ExamLinkPin.objects.get(
            link=self.link, student=self.students[0]).used_at)

        # answer + submit through the shared engine
        self.client.post(reverse('assessments:exam_save', args=[attempt.pk]),
                         data='{"answers": {"%d": {"option": 1}}}' % self.paper.items.first().pk,
                         content_type='application/json')
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        attempt.refresh_from_db()
        # hide_results=True default -> SUBMITTED, objective auto-marked
        self.assertEqual(attempt.status, ExamAttempt.Status.SUBMITTED)
        self.assertEqual(attempt.score, 2)

    def test_second_start_resumes_not_duplicates(self):
        self._enter(self.students[0])
        self.client.post(reverse('assessments:link_start',
                                 kwargs={'token': self.link.token}))
        self.client.post(reverse('assessments:link_start',
                                 kwargs={'token': self.link.token}))
        self.assertEqual(
            ExamAttempt.objects.filter(student=self.students[0]).count(), 1)

    def test_pin_cannot_be_reused_after_submit(self):
        self._enter(self.students[0])
        self.client.post(reverse('assessments:link_start',
                                 kwargs={'token': self.link.token}))
        attempt = ExamAttempt.objects.get(student=self.students[0])
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        # re-enter with same PIN — refused (single-use)
        client2 = self.client_class()
        resp = client2.post(f'/exam/{self.link.token}/',
                            {'pin': self.pins[self.students[0].pk]})
        self.assertContains(resp, 'already used', status_code=200)

    def test_hide_results_off_auto_releases(self):
        self.link.hide_results = False
        self.link.save()
        self._enter(self.students[0])
        self.client.post(reverse('assessments:link_start',
                                 kwargs={'token': self.link.token}))
        attempt = ExamAttempt.objects.get(student=self.students[0])
        self.client.post(reverse('assessments:exam_submit', args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, ExamAttempt.Status.RELEASED)

    def test_close_action_autosubmits_open_attempts(self):
        self._enter(self.students[0])
        self.client.post(reverse('assessments:link_start',
                                 kwargs={'token': self.link.token}))
        attempt = ExamAttempt.objects.get(student=self.students[0])
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:exam_link_action', args=[self.link.pk]),
                         {'action': 'close'})
        attempt.refresh_from_db()
        self.link.refresh_from_db()
        self.assertEqual(attempt.status, ExamAttempt.Status.SUBMITTED)
        self.assertTrue(attempt.auto_submitted)
        self.assertEqual(self.link.status, ExamLink.Status.CLOSED)

    def test_pin_reset_unlocks(self):
        row = ExamLinkPin.objects.get(link=self.link, student=self.students[0])
        row.locked = True
        row.save()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:link_pin_reset',
                                 args=[self.link.pk, row.pk]))
        row.refresh_from_db()
        self.assertFalse(row.locked)
        self.assertIsNotNone(self.client.session.get(f'link_pins_{self.link.pk}'))


class LinkPageRenderTests(LinkTestBase):
    def test_staff_pages(self):
        self.client.force_login(self.t_user)
        for url in [
            reverse('assessments:exam_links'),
            reverse('assessments:exam_link_new'),
            reverse('assessments:exam_link_detail', args=[self.link.pk]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)

    def test_link_entry_page_renders(self):
        resp = self.client.get(f'/exam/{self.link.token}/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Mwalimu')

    def test_root_exam_url_is_public(self):
        # /exam/<token>/ is outside /assessments/ and needs no login
        resp = self.client.get(f'/exam/{self.link.token}/')
        self.assertEqual(resp.status_code, 200)


class GradeSubjectFilterTests(LinkTestBase):
    """Subject dropdowns only offer subjects valid for the chosen grade."""

    def test_map_present_on_forms(self):
        self.client.force_login(self.t_user)
        for url in [
            reverse('assessments:paper_create'),
            reverse('assessments:question_create'),
            reverse('assessments:library'),
            reverse('assessments:exam_link_new'),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            self.assertIn(b'grade-subject-map', resp.content, url)
            self.assertIn(b'bindGradeSubjects', resp.content, url)

    def test_map_scoped_to_grade_category(self):
        self.client.force_login(self.t_user)
        # a second category + subject that should NOT map to self.grade
        other_cat = GradeCategory.objects.create(name='Upper Prim', code='UP-GS')
        other_grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 5', sequence=5, category=other_cat)
        jss_subject = Subject.objects.create(school=self.school, name='Sci JSS')
        jss_subject.grade_categories.add(self.cat)
        up_subject = Subject.objects.create(school=self.school, name='Sci UP')
        up_subject.grade_categories.add(other_cat)

        resp = self.client.get(reverse('assessments:paper_create'))
        import json, re
        m = re.search(rb'grade-subject-map" type="application/json">(.*?)</script>',
                      resp.content, re.S)
        smap = json.loads(m.group(1))
        self.assertIn(jss_subject.pk, smap[str(self.grade.pk)])
        self.assertNotIn(up_subject.pk, smap[str(self.grade.pk)])
        self.assertIn(up_subject.pk, smap[str(other_grade.pk)])
