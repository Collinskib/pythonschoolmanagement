from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student,
    Subject, TeacherProfile, User,
)
from assessments.models import (
    AssessmentPaper, PaperAssignment, PaperItem, PaperSection, Question,
)


class AssessmentTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Test School', code='TST01', approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username='admin@tst', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.t_user = User.objects.create_user(
            username='teacher@tst', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.t_user,
            first_name='T', last_name='Eacher',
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
        self.other_school = School.objects.create(
            name='Other School', code='OTH01', approval_status='APPROVED',
        )

    def make_mcq(self, **kw):
        defaults = dict(
            school=self.school, subject=self.math, grade=self.grade,
            qtype=Question.Type.MCQ, text='Which is renewable?',
            options=['Coal', 'Solar power', 'Diesel'], correct_option=1,
            marks=1, created_by=self.t_user,
        )
        defaults.update(kw)
        return Question.objects.create(**defaults)

    def make_paper(self, **kw):
        defaults = dict(
            school=self.school, title='Grade 7 Maths End Term 1',
            subject=self.math, grade=self.grade, term='TERM_1',
            type='END_TERM', created_by=self.t_user,
        )
        defaults.update(kw)
        return AssessmentPaper.objects.create(**defaults)


class QuestionBankTests(AssessmentTestBase):
    def test_create_mcq_question(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:question_create'), {
            'qtype': 'MCQ', 'text': 'What is 2+2?', 'subject': self.math.pk,
            'grade': self.grade.pk, 'marks': 1, 'difficulty': 'EASY',
            'option': ['3', '4', '5'], 'correct_option': '1',
        })
        self.assertEqual(resp.status_code, 302)
        q = Question.objects.get(school=self.school)
        self.assertEqual(q.options, ['3', '4', '5'])
        self.assertEqual(q.correct_option, 1)
        self.assertTrue(q.is_objective)
        self.assertEqual(q.correct_answer_text, '4')

    def test_create_mcq_rich_options(self):
        """FB-2026-00010: options accept word-style formatting (bold,
        sub/superscript); markup is sanitized and empty formatted cells
        are dropped."""
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:question_create'), {
            'qtype': 'MCQ', 'text': 'Formula for water?', 'subject': self.math.pk,
            'grade': self.grade.pk, 'marks': 1, 'difficulty': 'EASY',
            'option': ['H<sub>2</sub>O', '<b>CO</b><sub>2</sub>', '<p>&nbsp;</p>'],
            'correct_option': '0',
        })
        self.assertEqual(resp.status_code, 302)
        q = Question.objects.get(school=self.school)
        self.assertEqual(q.options, ['H<sub>2</sub>O', '<b>CO</b><sub>2</sub>'])
        self.assertEqual(q.correct_option, 0)
        self.assertEqual(q.correct_answer_text, 'H<sub>2</sub>O')

    def test_create_mcq_option_markup_sanitized(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:question_create'), {
            'qtype': 'MCQ', 'text': 'Pick one', 'subject': self.math.pk,
            'grade': self.grade.pk, 'marks': 1, 'difficulty': 'EASY',
            'option': ['Safe', 'O<sub>2</sub><script>alert(1)</script>'],
            'correct_option': '1',
        })
        self.assertEqual(resp.status_code, 302)
        q = Question.objects.get(school=self.school)
        self.assertNotIn('script', q.options[1])
        self.assertIn('<sub>2</sub>', q.options[1])

    def test_create_matching_question(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:question_create'), {
            'qtype': 'MATCHING', 'text': 'Match country to capital',
            'subject': self.math.pk, 'grade': self.grade.pk, 'marks': 3,
            'pair_left': ['Kenya', 'Uganda'], 'pair_right': ['Nairobi', 'Kampala'],
        })
        self.assertEqual(resp.status_code, 302)
        q = Question.objects.get(school=self.school)
        self.assertEqual(len(q.pairs), 2)
        self.assertIn('Nairobi', q.correct_answer_text)

    def test_create_structured_requires_scheme(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:question_create'), {
            'qtype': 'STRUCTURED', 'text': 'Show working',
            'subject': self.math.pk, 'grade': self.grade.pk, 'marks': 4,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Question.objects.count(), 0)

    def test_central_questions_visible_but_readonly(self):
        central = self.make_mcq(school=None, text='Central item')
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:library_tab', args=['questions']))
        self.assertContains(resp, 'Central item')
        resp = self.client.get(reverse('assessments:question_edit', args=[central.pk]))
        self.assertEqual(resp.status_code, 302)  # bounced to library

    def test_other_school_questions_hidden(self):
        other_grade = GradeDefinition.objects.create(
            school=self.other_school, name='Grade 7', sequence=7, category=self.cat,
        )
        other_sub = Subject.objects.create(school=self.other_school, name='Mathematics')
        self.make_mcq(school=self.other_school, grade=other_grade,
                      subject=other_sub, text='Secret question')
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:library_tab', args=['questions']))
        self.assertNotContains(resp, 'Secret question')

    def test_bank_filter_by_subject(self):
        self.make_mcq(text='Maths q')
        eng = Subject.objects.create(school=self.school, name='English')
        self.make_mcq(subject=eng, text='English q')
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:library_tab', args=['questions']),
                               {'subject': self.math.pk})
        self.assertContains(resp, 'Maths q')
        self.assertNotContains(resp, 'English q')


class PaperBuilderTests(AssessmentTestBase):
    def test_paper_code_format(self):
        paper = self.make_paper()
        self.assertEqual(paper.paper_code, 'ME-MAT-G7-T1-A')
        self.assertEqual(paper.scheme_code, 'ME-MAT-G7-T1-A-MS')

    def test_paper_code_unique_per_school(self):
        p1 = self.make_paper()
        p2 = self.make_paper()
        self.assertNotEqual(p1.paper_code, p2.paper_code)

    def test_create_paper_and_add_questions(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:paper_create'), {
            'title': 'CAT 1', 'subject': self.math.pk, 'grade': self.grade.pk,
            'term': 'TERM_1', 'type': 'CAT', 'duration_minutes': 40,
        })
        paper = AssessmentPaper.objects.get(school=self.school)
        self.assertRedirects(resp, reverse('assessments:paper_detail', args=[paper.pk]))

        q1, q2 = self.make_mcq(text='Q1'), self.make_mcq(text='Q2')
        resp = self.client.post(reverse('assessments:paper_add_questions', args=[paper.pk]), {
            'question_ids': [q1.pk, q2.pk],
        })
        self.assertEqual(paper.items.count(), 2)
        self.assertEqual(paper.total_marks, 2)

        # Same question can't be added twice
        self.client.post(reverse('assessments:paper_add_questions', args=[paper.pk]), {
            'question_ids': [q1.pk],
        })
        self.assertEqual(paper.items.count(), 2)

    def test_sections_and_ordering(self):
        paper = self.make_paper()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:section_add', args=[paper.pk]), {
            'title': 'Section A', 'instructions': 'Answer all',
        })
        section = paper.sections.get()
        self.assertEqual(section.title, 'Section A')

        q1, q2 = self.make_mcq(text='Q1'), self.make_mcq(text='Q2')
        self.client.post(reverse('assessments:paper_add_questions', args=[paper.pk]), {
            'question_ids': [q1.pk, q2.pk], 'section': section.pk,
        })
        items = list(paper.items.order_by('order'))
        self.assertEqual(items[0].question_id, q1.pk)

        # Move second up
        self.client.post(reverse('assessments:item_move', args=[paper.pk, items[1].pk]),
                         {'direction': 'up'})
        items = list(paper.items.order_by('order'))
        self.assertEqual(items[0].question_id, q2.pk)

        # Move item out of section
        self.client.post(reverse('assessments:item_update', args=[paper.pk, items[0].pk]),
                         {'marks': 3, 'section': ''})
        it = paper.items.get(question=q2)
        self.assertIsNone(it.section_id)
        self.assertEqual(float(it.marks), 3)

    def test_lifecycle(self):
        paper = self.make_paper()
        self.make_mcq()
        q = Question.objects.get()
        PaperItem.objects.create(paper=paper, question=q, order=1, marks=1)

        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:paper_status', args=[paper.pk]),
                         {'action': 'submit_review'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'IN_REVIEW')

        # Teachers need moderator rights (or admin) to publish
        self.client.post(reverse('assessments:paper_status', args=[paper.pk]),
                         {'action': 'publish'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'IN_REVIEW')
        from .models import AssessmentModerator
        AssessmentModerator.objects.create(school=self.school, user=self.t_user)

        self.client.post(reverse('assessments:paper_status', args=[paper.pk]),
                         {'action': 'publish'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'PUBLISHED')

        # Locked while published
        q2 = self.make_mcq(text='late add')
        self.client.post(reverse('assessments:paper_add_questions', args=[paper.pk]),
                         {'question_ids': [q2.pk]})
        self.assertEqual(paper.items.count(), 1)

        self.client.post(reverse('assessments:paper_status', args=[paper.pk]),
                         {'action': 'close'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'CLOSED')

    def test_empty_paper_cannot_publish(self):
        paper = self.make_paper()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:paper_status', args=[paper.pk]),
                         {'action': 'publish'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'DRAFT')

    def test_duplicate_makes_version_b(self):
        paper = self.make_paper()
        q = self.make_mcq()
        PaperItem.objects.create(paper=paper, question=q, order=1, marks=1)
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:paper_duplicate', args=[paper.pk]))
        clone = AssessmentPaper.objects.exclude(pk=paper.pk).get()
        self.assertEqual(clone.version, 'B')
        self.assertEqual(clone.paper_code, 'ME-MAT-G7-T1-B')
        self.assertEqual(clone.items.count(), 1)
        self.assertRedirects(resp, reverse('assessments:paper_detail', args=[clone.pk]))

    def test_assign_published_paper(self):
        paper = self.make_paper(status='PUBLISHED')
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:paper_assign', args=[paper.pk]), {
            'streams': [self.stream.pk],
            'open_at': '2026-10-05T08:00', 'close_at': '2026-10-05T10:00',
            'max_attempts': 1, 'shuffle_questions': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        a = PaperAssignment.objects.get()
        self.assertEqual(a.stream_id, self.stream.pk)
        self.assertFalse(a.shuffle_options)

    def test_draft_cannot_be_assigned(self):
        paper = self.make_paper()
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:paper_assign', args=[paper.pk]), {
            'streams': [self.stream.pk],
            'open_at': '2026-10-05T08:00', 'close_at': '2026-10-05T10:00',
        })
        self.assertEqual(PaperAssignment.objects.count(), 0)

    def test_pages_render(self):
        """Smoke: every page renders without template errors."""
        paper = self.make_paper()
        PaperSection.objects.create(school=self.school, paper=paper, title='Section A', order=1)
        q = self.make_mcq(text='Render me')
        PaperItem.objects.create(paper=paper, section=paper.sections.get(), question=q, order=1, marks=1)
        self.client.force_login(self.t_user)
        for url in [
            reverse('assessments:library'),
            reverse('assessments:library_tab', args=['questions']),
            reverse('assessments:question_create'),
            reverse('assessments:question_edit', args=[q.pk]),
            reverse('assessments:paper_create'),
            reverse('assessments:paper_edit', args=[paper.pk]),
            reverse('assessments:paper_detail', args=[paper.pk]),
            reverse('assessments:paper_assign', args=[paper.pk]),
            reverse('assessments:learner_pins'),
            reverse('assessments:scratch_question_add', args=[paper.pk]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'{url} returned {resp.status_code}')

    def test_preview_renders_brand_and_code(self):
        paper = self.make_paper()
        self.make_mcq(text='Energy?')
        PaperItem.objects.create(paper=paper, question=Question.objects.get(), order=1, marks=1)
        self.client.force_login(self.t_user)
        resp = self.client.get(reverse('assessments:paper_preview', args=[paper.pk]))
        self.assertContains(resp, 'Mwalimu')
        self.assertContains(resp, 'Build for Kenyan Excellence')
        self.assertContains(resp, 'ME-MAT-G7-T1-A')
        resp = self.client.get(reverse('assessments:paper_preview', args=[paper.pk]) + '?scheme=1')
        self.assertContains(resp, 'MARKING SCHEME')
        self.assertContains(resp, 'Solar power')


class LearnerPinTests(AssessmentTestBase):
    def setUp(self):
        super().setUp()
        self.student = Student.objects.create(
            school=self.school, first_name='Amina', last_name='K',
            admission_number='ADM001', grade=self.grade, stream=self.stream,
        )

    def test_pin_set_and_check(self):
        self.student.set_exam_pin('12345')
        self.student.save()
        self.assertTrue(self.student.check_exam_pin('12345'))
        self.assertFalse(self.student.check_exam_pin('99999'))
        self.assertNotEqual(self.student.exam_pin_hash, '12345')

    def test_generate_pins_for_stream(self):
        self.client.force_login(self.t_user)
        resp = self.client.post(reverse('assessments:learner_pins'), {
            'action': 'generate', 'stream': self.stream.pk,
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertTrue(self.student.exam_pin_hash)

        # Batch is shown once via session
        resp = self.client.get(reverse('assessments:learner_pins'),
                               {'stream': self.stream.pk, 'show': '1'})
        self.assertContains(resp, 'Newly generated PINs')

        # Second run: no new PINs (already issued)
        resp = self.client.post(reverse('assessments:learner_pins'), {
            'action': 'generate', 'stream': self.stream.pk,
        })
        self.assertEqual(resp.status_code, 302)

    def test_reset_pin(self):
        self.student.set_exam_pin('11111')
        self.student.save()
        old = self.student.exam_pin_hash
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:learner_pins'), {
            'action': 'reset', 'student': self.student.pk,
        })
        self.student.refresh_from_db()
        self.assertNotEqual(self.student.exam_pin_hash, old)

    def test_print_uses_session_batch(self):
        self.client.force_login(self.t_user)
        self.client.post(reverse('assessments:learner_pins'), {
            'action': 'generate', 'stream': self.stream.pk,
        })
        # The redirect target consumed... session still holds batch until ?show=1
        # pins_print pops it — hit it directly
        resp = self.client.get(reverse('assessments:pins_print'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'ADM001')


class AccessTests(AssessmentTestBase):
    def test_unauthenticated_redirected(self):
        resp = self.client.get(reverse('assessments:library'))
        self.assertEqual(resp.status_code, 302)

    def test_support_staff_denied(self):
        staff = User.objects.create_user(
            username='ss@tst', password='password',
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        self.client.force_login(staff)
        resp = self.client.get(reverse('assessments:library'))
        self.assertEqual(resp.status_code, 302)  # redirected by staff_required

    def test_cross_school_paper_404(self):
        other_grade = GradeDefinition.objects.create(
            school=self.other_school, name='Grade 7', sequence=7, category=self.cat,
        )
        other_sub = Subject.objects.create(school=self.other_school, name='Mathematics')
        paper = AssessmentPaper.objects.create(
            school=self.other_school, title='Other', subject=other_sub, grade=other_grade,
        )
        self.client.force_login(self.t_user)
        self.assertEqual(self.client.get(
            reverse('assessments:paper_detail', args=[paper.pk])).status_code, 404)
