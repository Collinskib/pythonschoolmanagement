# portal/tests_timetable_frontend.py
import json
from datetime import time
from unittest.mock import Mock, patch

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import (
    School, AcademicTerm, GradeDefinition, StreamDefinition,
    Subject, TeacherProfile, Room, Period, SubjectAssignment,
    DoubleLessonRoom, TimetableBatch, TimetableEntry,
    TeacherAvailability,
)

User = get_user_model()


class TimetableFrontendTests(TestCase):
    """Tests for the browser-based timetable generation endpoints."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name='Frontend School', code='FRNSCH', approval_status='APPROVED')
        cls.term = AcademicTerm.objects.create(
            school=cls.school, name='Term 1', year=2026, is_active=True
        )

        cls.grade = GradeDefinition.objects.create(
            school=cls.school, name='Grade 7', learning_stage='JUNIOR_SCHOOL', sequence=1
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school, grade=cls.grade, name='East'
        )

        cls.periods = []
        for i in range(8):
            cls.periods.append(
                Period.objects.create(
                    school=cls.school,
                    learning_stage='JUNIOR_SCHOOL',
                    name=f'P{i + 1}',
                    start_time=time(8 + i, 0),
                    end_time=time(8 + i + 1, 0),
                    sequence=i,
                    is_break=False,
                )
            )

        cls.stream_room = Room.objects.create(
            school=cls.school, name='EAST', capacity=40
        )
        cls.other_room = Room.objects.create(
            school=cls.school, name='Lab', capacity=40, is_lab=True
        )

        cls.admin = User.objects.create_user(
            username='admin', password='pass', school=cls.school, role=User.Role.ADMIN
        )
        cls.teacher_user = User.objects.create_user(
            username='teacher', password='pass', school=cls.school, role=User.Role.TEACHER
        )
        cls.teacher = TeacherProfile.objects.create(
            school=cls.school, user=cls.teacher_user, first_name='Jane', last_name='Doe'
        )

        cls.subject = Subject.objects.create(
            school=cls.school, name='Biology', system='CBC'
        )

        cls.assignment = SubjectAssignment.objects.create(
            school=cls.school,
            teacher=cls.teacher,
            subject=cls.subject,
            stream=cls.stream,
            lessons_per_week=8,
            double_lessons_per_week=1,
        )

        DoubleLessonRoom.objects.create(
            school=cls.school,
            subject_assignment=cls.assignment,
            instance=1,
            room=cls.other_room,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_timetable_data_returns_json_with_rooms(self):
        url = reverse('portal:timetable_data')
        response = self.client.get(url, {'term_id': self.term.id})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['term_id'], self.term.id)
        self.assertIn('JUNIOR_SCHOOL', data['stages'])
        stage = data['stages']['JUNIOR_SCHOOL']
        self.assertEqual(len(stage['periods']), 8)
        self.assertEqual(len(stage['rooms']), 2)

        assignment = stage['assignments'][0]
        self.assertEqual(assignment['lessons_per_week'], 8)
        self.assertEqual(assignment['double_lessons_per_week'], 1)
        self.assertEqual(assignment['default_room_id'], self.stream_room.id)
        self.assertEqual(assignment['double_rooms']['1'], self.other_room.id)

    def test_save_generated_timetable_creates_batch_and_entries(self):
        events = [
            {
                'assignment_id': self.assignment.id,
                'stream_id': self.stream.id,
                'day': 'MON',
                'period_ids': [self.periods[0].id, self.periods[1].id],
                'room_id': self.stream_room.id,
            },
            {
                'assignment_id': self.assignment.id,
                'stream_id': self.stream.id,
                'day': 'TUE',
                'period_ids': [self.periods[2].id],
                'room_id': self.other_room.id,
            },
        ]
        url = reverse('portal:save_generated_timetable')
        response = self.client.post(
            url,
            data=json.dumps({'term_id': self.term.id, 'learning_stage': 'JUNIOR_SCHOOL', 'events': events}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result['success'])
        self.assertEqual(result['created'], 3)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        self.assertEqual(batch.learning_stage, 'JUNIOR_SCHOOL')
        self.assertEqual(TimetableEntry.objects.filter(batch=batch).count(), 3)

    def test_save_generated_timetable_links_double_partners(self):
        events = [
            {
                'assignment_id': self.assignment.id,
                'stream_id': self.stream.id,
                'day': 'MON',
                'period_ids': [self.periods[0].id, self.periods[1].id],
                'room_id': self.stream_room.id,
            },
        ]
        url = reverse('portal:save_generated_timetable')
        self.client.post(
            url,
            data=json.dumps({'term_id': self.term.id, 'learning_stage': 'JUNIOR_SCHOOL', 'events': events}),
            content_type='application/json'
        )

        first = TimetableEntry.objects.get(period=self.periods[0])
        second = TimetableEntry.objects.get(period=self.periods[1])
        self.assertEqual(second.is_double_partner_of_id, first.id)
        self.assertIsNone(first.is_double_partner_of_id)

    def test_delete_timetable_batch(self):
        batch = TimetableBatch.objects.create(
            school=self.school,
            academic_term=self.term,
            learning_stage='JUNIOR_SCHOOL',
        )
        TimetableEntry.objects.create(
            school=self.school,
            batch=batch,
            day='MON',
            period=self.periods[0],
            stream=self.stream,
            assignment=self.assignment,
        )

        url = reverse('portal:delete_timetable_batch', args=[batch.id])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('portal:timetable_generate'))
        self.assertEqual(TimetableBatch.objects.filter(id=batch.id).count(), 0)
        self.assertEqual(TimetableEntry.objects.filter(batch=batch).count(), 0)

    def test_timetable_data_respects_teacher_availability(self):
        TeacherAvailability.objects.create(
            school=self.school,
            teacher=self.teacher,
            day='MON',
            period=self.periods[0],
        )
        url = reverse('portal:timetable_data')
        response = self.client.get(url, {'term_id': self.term.id})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        availability = data['stages']['JUNIOR_SCHOOL']['teacher_availability']
        self.assertEqual(len(availability), 1)
        self.assertEqual(availability[0]['day'], 'MON')
        self.assertEqual(availability[0]['period_id'], self.periods[0].id)

    @patch('portal.views.requests.post')
    def test_api_proxy_maps_html_bad_gateway_to_retryable_service_unavailable(self, mock_post):
        upstream = Mock()
        upstream.status_code = 502
        upstream.json.side_effect = ValueError('HTML error page')
        mock_post.return_value = upstream

        with patch('portal.views.TIMETABLE_API_URL', 'https://timetable.example'), \
                patch('portal.views.TIMETABLE_API_KEY', 'secret'):
            response = self.client.post(
                reverse('portal:timetable_api_proxy', args=['generate']),
                data='{}',
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 503)
        data = response.json()
        self.assertEqual(data['error'], 'service_unavailable')
        self.assertEqual(data['upstream_status'], 502)
        self.assertIn('waking up or temporarily unavailable', data['message'])

    @patch('portal.views.requests.post')
    def test_api_proxy_keeps_non_transient_html_upstream_error_as_bad_gateway(self, mock_post):
        upstream = Mock()
        upstream.status_code = 500
        upstream.json.side_effect = ValueError('HTML error page')
        mock_post.return_value = upstream

        with patch('portal.views.TIMETABLE_API_URL', 'https://timetable.example'), \
                patch('portal.views.TIMETABLE_API_KEY', 'secret'):
            response = self.client.post(
                reverse('portal:timetable_api_proxy', args=['generate']),
                data='{}',
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 502)
        data = response.json()
        self.assertEqual(data['error'], 'bad_gateway')
        self.assertEqual(data['message'], 'Timetable service returned HTTP 500.')

    def test_generate_page_retries_transient_service_statuses(self):
        response = self.client.get(reverse('portal:timetable_generate'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('const RETRYABLE_SERVICE_STATUSES = [502, 503, 504];', html)
        self.assertIn('RETRYABLE_SERVICE_STATUSES.includes(status)', html)
