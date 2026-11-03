from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, Notification, School, Subject, User,
)
from assessments.models import (
    AssessmentModerator, AssessmentPaper, PaperItem, Question,
)


class ModerationTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Mod School', code='MOD01', approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username='admin@mod', password='x', role=User.Role.ADMIN,
            school=self.school, first_name='Ad', last_name='Min',
        )
        self.teacher = User.objects.create_user(
            username='teacher@mod', password='x', role=User.Role.TEACHER,
            school=self.school, first_name='Teach', last_name='Er',
        )
        self.hod = User.objects.create_user(
            username='hod@mod', password='x', role=User.Role.TEACHER,
            school=self.school, first_name='Ho', last_name='Dee',
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.math = Subject.objects.create(
            school=self.school, name='Mathematics', code='MAT',
        )
        self.paper = AssessmentPaper.objects.create(
            school=self.school, title='Maths CAT', subject=self.math,
            grade=self.grade, created_by=self.teacher,
        )
        q = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='MCQ', text='2+2?', options=['3', '4'], correct_option=1, marks=2,
        )
        PaperItem.objects.create(paper=self.paper, question=q, order=1, marks=2)

    def status(self, action, **extra):
        return self.client.post(
            reverse('assessments:paper_status', args=[self.paper.pk]),
            {'action': action, **extra},
        )


class ModerationFlowTests(ModerationTestBase):
    def test_teacher_cannot_publish(self):
        self.client.force_login(self.teacher)
        self.status('publish')
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.status, 'DRAFT')

    def test_admin_can_publish(self):
        self.client.force_login(self.admin)
        self.status('publish')
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.status, 'PUBLISHED')

    def test_designated_moderator_can_publish(self):
        AssessmentModerator.objects.create(school=self.school, user=self.hod)
        self.client.force_login(self.hod)
        self.paper.status = 'IN_REVIEW'
        self.paper.save()
        self.status('publish')
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.status, 'PUBLISHED')
        self.assertEqual(self.paper.reviewed_by, self.hod)

    def test_submit_review_notifies_admins_and_moderators(self):
        AssessmentModerator.objects.create(school=self.school, user=self.hod)
        self.client.force_login(self.teacher)
        self.status('submit_review')
        self.assertTrue(Notification.objects.filter(
            recipient=self.admin, dedupe_key=f'moderate-{self.paper.pk}',
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.hod, dedupe_key=f'moderate-{self.paper.pk}',
        ).exists())
        self.assertFalse(Notification.objects.filter(
            recipient=self.teacher, dedupe_key=f'moderate-{self.paper.pk}',
        ).exists())

    def test_return_for_revision(self):
        self.client.force_login(self.admin)
        self.paper.status = 'IN_REVIEW'
        self.paper.save()
        self.status('return_draft', review_note='Fix question 3 wording')
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.status, 'DRAFT')
        self.assertEqual(self.paper.review_note, 'Fix question 3 wording')
        self.assertTrue(Notification.objects.filter(
            recipient=self.teacher, title__contains='returned',
        ).exists())

    def test_teacher_cannot_return(self):
        self.client.force_login(self.teacher)
        self.paper.status = 'IN_REVIEW'
        self.paper.save()
        self.status('return_draft', review_note='nope')
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.status, 'IN_REVIEW')

    def test_teacher_sees_no_publish_button(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('assessments:paper_detail', args=[self.paper.pk]))
        self.assertNotContains(resp, 'value="publish"')

    def test_admin_sees_publish_button(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('assessments:paper_detail', args=[self.paper.pk]))
        self.assertContains(resp, 'value="publish"')


class ModeratorAdminTests(ModerationTestBase):
    def test_admin_toggles_moderator(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('assessments:moderator_toggle', args=[self.hod.pk]))
        self.assertTrue(AssessmentModerator.objects.filter(user=self.hod).exists())
        self.client.post(reverse('assessments:moderator_toggle', args=[self.hod.pk]))
        self.assertFalse(AssessmentModerator.objects.filter(user=self.hod).exists())

    def test_teacher_cannot_manage_moderators(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('assessments:moderators'))
        self.assertNotEqual(resp.status_code, 200)
        resp = self.client.post(reverse('assessments:moderator_toggle', args=[self.hod.pk]))
        self.assertFalse(AssessmentModerator.objects.filter(user=self.hod).exists())

    def test_cannot_moderate_other_school(self):
        other = School.objects.create(name='Ot', code='OT001', approval_status='APPROVED')
        other_teacher = User.objects.create_user(
            username='t@ot', password='x', role=User.Role.TEACHER, school=other,
        )
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('assessments:moderator_toggle', args=[other_teacher.pk]))
        self.assertEqual(resp.status_code, 404)


class QuotaTests(ModerationTestBase):
    def test_unpaid_school_download_blocked(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('assessments:paper_download', args=[self.paper.pk]))
        self.assertContains(resp, 'Pro feature')
        resp = self.client.post(
            reverse('assessments:paper_download_go', args=[self.paper.pk]),
            {'kind': 'PAPER', 'format': 'PDF'},
        )
        # redirected, no file produced
        self.assertEqual(resp.status_code, 302)

    def test_paid_school_downloads(self):
        self.school.is_paid = True
        self.school.save()
        self.client.force_login(self.teacher)
        resp = self.client.post(
            reverse('assessments:paper_download_go', args=[self.paper.pk]),
            {'kind': 'PAPER', 'format': 'PDF'},
        )
        self.assertTrue(b''.join(resp.streaming_content).startswith(b'%PDF'))


class UsageReportTests(ModerationTestBase):
    def test_superuser_sees_report(self):
        su = User.objects.create_user(
            username='root', password='x', role=User.Role.ADMIN,
            school=self.school, is_superuser=True,
        )
        self.client.force_login(su)
        resp = self.client.get(reverse('assessments:usage_report'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Mod School')
        self.assertContains(resp, 'usage by school')

    def test_teacher_denied(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('assessments:usage_report'))
        self.assertNotEqual(resp.status_code, 200)
