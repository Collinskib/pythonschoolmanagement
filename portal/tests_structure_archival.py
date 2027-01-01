import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student,
)

User = get_user_model()


class StructureArchivalTests(TestCase):
    """save_structure / delete endpoints archive instead of hard-deleting."""

    def setUp(self):
        self.school = School.objects.create(
            name='Archival School', code='ARCH1', approval_status='APPROVED',
            recovery_email='admin@example.com',
        )
        self.admin = User.objects.create_user(
            username='arch-admin', password='password', role=User.Role.ADMIN,
            school=self.school, has_completed_setup=True,
        )
        self.cat = GradeCategory.objects.create(code='JSS', name='Junior Secondary')
        self.grade7 = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.grade8 = GradeDefinition.objects.create(
            school=self.school, name='Grade 8', sequence=8, category=self.cat,
        )
        self.east = StreamDefinition.objects.create(school=self.school, grade=self.grade7, name='EAST')
        self.west = StreamDefinition.objects.create(school=self.school, grade=self.grade7, name='WEST')
        self.client.force_login(self.admin)

    def _post_structure(self, grades):
        return self.client.post(
            reverse('portal:save_structure'),
            data=json.dumps({'grades': grades}),
            content_type='application/json',
        )

    def test_save_structure_does_not_delete_omitted_grade(self):
        resp = self._post_structure([
            {'name': 'Grade 8', 'category_code': 'JSS', 'streams': []},
        ])
        self.assertEqual(resp.status_code, 200)
        # Grade 7 still exists, but archived
        g7 = GradeDefinition.objects.get(id=self.grade7.id)
        self.assertFalse(g7.is_active)
        self.assertIsNotNone(g7.archived_at)
        # Its streams archived too, not deleted
        east = StreamDefinition.objects.get(id=self.east.id)
        self.assertFalse(east.is_active)

    def test_resubmitting_restores_archived_grade_and_stream(self):
        self._post_structure([{'name': 'Grade 8', 'category_code': 'JSS', 'streams': []}])
        resp = self._post_structure([
            {'name': 'Grade 7', 'category_code': 'JSS', 'streams': [{'name': 'EAST'}]},
            {'name': 'Grade 8', 'category_code': 'JSS', 'streams': []},
        ])
        self.assertEqual(resp.status_code, 200)
        g7 = GradeDefinition.objects.get(id=self.grade7.id)
        self.assertTrue(g7.is_active)
        self.assertIsNone(g7.archived_at)
        east = StreamDefinition.objects.get(id=self.east.id)
        self.assertTrue(east.is_active)
        # WEST was not re-submitted — stays archived
        west = StreamDefinition.objects.get(id=self.west.id)
        self.assertFalse(west.is_active)

    def test_stream_dropped_from_active_grade_is_archived_not_deleted(self):
        resp = self._post_structure([
            {'name': 'Grade 7', 'category_code': 'JSS', 'streams': [{'name': 'EAST'}]},
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(StreamDefinition.objects.filter(id=self.west.id).exists())
        west = StreamDefinition.objects.get(id=self.west.id)
        self.assertFalse(west.is_active)
        east = StreamDefinition.objects.get(id=self.east.id)
        self.assertTrue(east.is_active)

    def test_students_keep_grade_links_when_grade_archived(self):
        student = Student.objects.create(
            school=self.school, first_name='Kee', last_name='Per',
            admission_number='K001', grade=self.grade7, stream=self.east,
        )
        self._post_structure([{'name': 'Grade 8', 'category_code': 'JSS', 'streams': []}])
        student.refresh_from_db()
        self.assertEqual(student.grade_id, self.grade7.id)
        self.assertEqual(student.stream_id, self.east.id)

    def test_delete_grade_endpoint_archives(self):
        resp = self.client.post(reverse('portal:delete_grade', args=[self.grade7.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(GradeDefinition.objects.filter(id=self.grade7.id).exists())
        self.assertFalse(GradeDefinition.objects.get(id=self.grade7.id).is_active)

    def test_restore_grade_endpoint_restores_grade_and_its_streams(self):
        self.client.post(reverse('portal:delete_grade', args=[self.grade7.id]))
        resp = self.client.post(reverse('portal:restore_grade', args=[self.grade7.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(GradeDefinition.objects.get(id=self.grade7.id).is_active)
        self.assertTrue(StreamDefinition.objects.get(id=self.east.id).is_active)
        self.assertTrue(StreamDefinition.objects.get(id=self.west.id).is_active)

    def test_delete_stream_endpoint_archives(self):
        resp = self.client.post(reverse('portal:delete_stream', args=[self.east.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(StreamDefinition.objects.filter(id=self.east.id).exists())
        self.assertFalse(StreamDefinition.objects.get(id=self.east.id).is_active)

    def test_restore_stream_endpoint(self):
        self.client.post(reverse('portal:delete_stream', args=[self.east.id]))
        resp = self.client.post(reverse('portal:restore_stream', args=[self.east.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(StreamDefinition.objects.get(id=self.east.id).is_active)

    def test_student_stream_grade_mismatch_validation(self):
        other_grade_stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade8, name='NORTH',
        )
        student = Student(
            school=self.school, first_name='Mis', last_name='Match',
            admission_number='M001', grade=self.grade7, stream=other_grade_stream,
        )
        with self.assertRaises(Exception):
            student.full_clean()

    def test_wizard_structure_includes_custom_active_grades(self):
        GradeDefinition.objects.create(
            school=self.school, name='Baby Class', sequence=0, category=None,
        )
        resp = self.client.get(reverse('portal:setup_wizard') + '?step=structure')
        self.assertEqual(resp.status_code, 200)
        names = [d['name'] for d in resp.context['structure_data']]
        self.assertIn('Baby Class', names)

    def test_wizard_structure_excludes_archived_grades(self):
        self.grade7.archive()
        resp = self.client.get(reverse('portal:setup_wizard') + '?step=structure')
        names = [d['name'] for d in resp.context['structure_data'] if d['selected']]
        self.assertNotIn('Grade 7', names)
