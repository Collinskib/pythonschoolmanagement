from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, LearningStage, School, Subject, User,
)


class LearnSubjectSelectionTests(TestCase):
    """FB-2026-00191 — Learn shows only learning areas configured for the
    school's grades in Subject Setup, not every active subject row."""

    def setUp(self):
        self.school = School.objects.create(
            name='Learning School', code='LRN191',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@lrn191', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.jss = GradeCategory.objects.create(name='Junior Secondary', code='JSS-T191')
        self.ss = GradeCategory.objects.create(name='Senior Secondary', code='SS-T191')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 8', sequence=8, category=self.jss)
        self.registered = Subject.objects.create(
            school=self.school, name='Integrated Science', system='CBC',
            learning_stage=LearningStage.JUNIOR_SCHOOL)
        self.registered.grade_categories.add(self.jss)
        self.unregistered = Subject.objects.create(
            school=self.school, name='Physics', system='CBC',
            learning_stage=LearningStage.SENIOR_SCHOOL)
        self.unregistered.grade_categories.add(self.ss)
        self.inactive = Subject.objects.create(
            school=self.school, name='Home Science', system='CBC',
            learning_stage=LearningStage.JUNIOR_SCHOOL, is_active=False)
        self.inactive.grade_categories.add(self.jss)
        self.client.force_login(self.admin)

    def test_learn_lists_only_subjects_registered_for_school_grades(self):
        resp = self.client.get(reverse('learning:learn'))
        self.assertEqual(resp.status_code, 200)
        subjects = list(resp.context['subjects'])
        self.assertIn(self.registered, subjects)
        self.assertNotIn(self.unregistered, subjects)
        self.assertNotIn(self.inactive, subjects)
        self.assertContains(resp, 'Integrated Science')
        self.assertNotContains(resp, 'Physics')

    def test_subject_setup_autosave_uncheck_removes_subject_from_learn(self):
        resp = self.client.post(
            reverse('portal:autosave_subject_selections'),
            data='{"category_id": %d, "selected_subjects": []}' % self.jss.id,
            content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        self.registered.refresh_from_db()
        self.assertFalse(self.registered.is_active)
        resp = self.client.get(reverse('learning:learn'))
        self.assertNotIn(self.registered, list(resp.context['subjects']))

        resp = self.client.post(
            reverse('portal:autosave_subject_selections'),
            data='{"category_id": %d, "selected_subjects": ["Integrated Science"]}' % self.jss.id,
            content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.registered.refresh_from_db()
        self.assertTrue(self.registered.is_active)
        resp = self.client.get(reverse('learning:learn'))
        self.assertIn(self.registered, list(resp.context['subjects']))

    def test_subject_setup_form_uncheck_removes_subject_from_learn(self):
        resp = self.client.post(reverse('portal:subject_setup'), {
            'action': 'add_predefined',
            'category_id': str(self.jss.id),
            'subjects': [],
        })
        self.assertEqual(resp.status_code, 302)
        self.registered.refresh_from_db()
        self.assertFalse(self.registered.is_active)
        resp = self.client.get(reverse('learning:learn'))
        self.assertNotIn(self.registered, list(resp.context['subjects']))
