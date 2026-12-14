from datetime import time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    AcademicTerm,
    GradeDefinition,
    Period,
    School,
    StreamDefinition,
    Subject,
    SubjectAssignment,
    TeacherProfile,
    TimetableBatch,
    TimetableEntry,
)

User = get_user_model()


class TimetablePdfStyleTests(TestCase):
    """Coverage for the colour / black-and-white timetable PDF choice."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(
            name='PDF Style School',
            code='PDFSTY',
            is_paid=True,
            approval_status=School.ApprovalStatus.APPROVED,
        )
        cls.term = AcademicTerm.objects.create(
            school=cls.school, name='Term 1', year=2026, is_active=True
        )
        cls.grade = GradeDefinition.objects.create(
            school=cls.school,
            name='Grade 7',
            learning_stage='JUNIOR_SCHOOL',
            sequence=1,
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school, grade=cls.grade, name='East'
        )
        cls.admin = User.objects.create_user(
            username='pdf-admin', password='pass', school=cls.school, role=User.Role.ADMIN
        )
        teacher_user = User.objects.create_user(
            username='pdf-teacher', password='pass', school=cls.school, role=User.Role.TEACHER
        )
        cls.teacher = TeacherProfile.objects.create(
            school=cls.school, user=teacher_user, first_name='Jane', last_name='Doe'
        )
        cls.subject = Subject.objects.create(school=cls.school, name='Biology', system='CBC')
        cls.assignment = SubjectAssignment.objects.create(
            school=cls.school,
            teacher=cls.teacher,
            subject=cls.subject,
            stream=cls.stream,
            lessons_per_week=2,
        )
        cls.period = Period.objects.create(
            school=cls.school,
            learning_stage='JUNIOR_SCHOOL',
            name='P1',
            period_no=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
            sequence=1,
        )
        cls.batch = TimetableBatch.objects.create(
            school=cls.school,
            academic_term=cls.term,
            learning_stage='JUNIOR_SCHOOL',
        )
        cls.entry = TimetableEntry.objects.create(
            school=cls.school,
            batch=cls.batch,
            day='MON',
            period=cls.period,
            stream=cls.stream,
            assignment=cls.assignment,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_review_page_offers_style_choice_for_every_timetable_pdf_download(self):
        response = self.client.get(reverse('portal:timetable_review', args=[self.batch.id]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()

        # Stream, all-classes, master-grid and all-teachers links all interrupt
        # navigation with the shared colour/B&W chooser.
        self.assertEqual(content.count('onclick="return showDownloadModal(this.href)"'), 4)
        # The grade and subject pickers cannot use onclick on a link, so their
        # selected URL is routed through the same chooser instead.
        self.assertEqual(content.count('showDownloadModal(this.value)'), 2)

    def test_subject_page_pdf_download_uses_style_choice(self):
        response = self.client.get(reverse('portal:timetable_subject', args=[self.subject.id]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('onclick="return showDownloadModal(this.href)"', content)
        self.assertIn('id="pdf-download-modal"', content)

    def test_all_timetable_pdf_endpoints_accept_black_and_white_mode(self):
        endpoints = [
            reverse('portal:download_timetable_pdf', args=[self.batch.id]) + f'?stream_id={self.stream.id}&mode=bw',
            reverse('portal:download_all_streams_timetable_pdf', args=[self.batch.id]) + '?mode=bw',
            reverse('portal:download_grade_timetable_pdf', args=[self.batch.id, self.grade.id]) + '?mode=bw',
            reverse('portal:download_master_timetable_pdf') + '?learning_stage=JUNIOR_SCHOOL&mode=bw',
            reverse('portal:download_teacher_timetable_pdf', args=[self.teacher.id]) + '?mode=bw',
            reverse('portal:download_all_teachers_timetable_pdf') + '?mode=bw',
            reverse('portal:download_subject_timetable_pdf', args=[self.subject.id]) + '?mode=bw',
        ]
        for url in endpoints:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/pdf')
                self.assertTrue(response.content.startswith(b'%PDF'))
