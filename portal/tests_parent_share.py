from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, StreamDefinition, Student, Subject, Assessment, Mark,
    ParentStudentLink,
)

User = get_user_model()


class ParentShareTest(TestCase):
    """FB-2026-00128/00129 — optional guardian phone on the student record and
    the /reports/share-results/ page that builds per-parent SMS/WhatsApp links."""

    def setUp(self):
        self.school = School.objects.create(
            name="Share School", code="SHR001",
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,
        )
        self.admin = User.objects.create_user(
            username="admin@shr001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        self.assessment = Assessment.objects.create(
            school=self.school, name="End Term", is_active=True,
        )
        self.student = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name="Ann", last_name="Chebet", admission_number="101",
            guardian_phone="0712 345 678",
        )
        for subject, score in ((self.math, 80), (self.english, 60)):
            Mark.objects.create(
                school=self.school, student=self.student, subject=subject,
                assessment=self.assessment, score=score, max_score=100,
            )
        self.client.force_login(self.admin)

    def _share_url(self, **extra):
        params = {
            'grade': self.grade.id,
            'assessments': self.assessment.id,
            'grading_system': 'CBC',
        }
        params.update(extra)
        return reverse('portal:share_results') + '?' + '&'.join(
            f'{k}={v}' for k, v in params.items()
        )

    def test_guardian_phone_saved_on_enrolment(self):
        resp = self.client.post(reverse('portal:add_student'), {
            'first_name': 'Jane',
            'last_name': 'Wanjiru',
            'gender': 'F',
            'admission_number': '102',
            'guardian_phone': '0722000111',
            'stream': self.stream.id,
        })
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(admission_number='102', school=self.school)
        self.assertEqual(student.guardian_phone, '0722000111')

    def test_guardian_phone_saved_on_edit(self):
        self.student.guardian_phone = ''
        self.student.save()
        resp = self.client.post(reverse('portal:edit_student', args=[self.student.id]), {
            'first_name': 'Ann',
            'last_name': 'Chebet',
            'gender': 'F',
            'admission_number': '101',
            'guardian_phone': '0799888777',
            'stream': self.stream.id,
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.guardian_phone, '0799888777')

    def test_share_results_builds_sms_and_whatsapp_links(self):
        resp = self.client.get(self._share_url())
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('sms:254712345678', body)
        self.assertIn('https://wa.me/254712345678', body)
        self.assertIn('Ann Chebet', body)

    def test_share_results_sms_lists_subjects_with_scores(self):
        # FB-2026-00131 — the message should list every learning area with
        # its score and level, e.g. "Mathematics 80 EE2".
        resp = self.client.get(self._share_url())
        body = resp.content.decode()
        self.assertIn('Subjects%3A', body)
        self.assertIn('Mathematics%2080%20EE2', body)
        self.assertIn('English%2060%20ME1', body)

    def test_share_results_message_names_the_assessment(self):
        # FB-2026-00156 — the SMS/WhatsApp text should say which assessment
        # the result is for (e.g. "End Term: average ...").
        resp = self.client.get(self._share_url())
        body = resp.content.decode()
        self.assertIn('End%20Term%3A%20average', body)

    def test_share_results_single_student(self):
        other = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name="Bob", last_name="Otieno", admission_number="102",
            guardian_phone="0700111222",
        )
        resp = self.client.get(self._share_url(student=self.student.id))
        body = resp.content.decode()
        self.assertIn('sms:254712345678', body)
        self.assertNotIn('sms:2547000111222', body)
        self.assertIn('Single learner', body)

    def test_share_results_falls_back_to_parent_account_phone(self):
        self.student.guardian_phone = ''
        self.student.save()
        parent = User.objects.create_user(
            username='0722000111', password='password',
            role=User.Role.PARENT, school=self.school,
        )
        ParentStudentLink.objects.create(
            school=self.school, parent=parent, student=self.student,
            relationship=ParentStudentLink.Relationship.MOTHER,
        )
        resp = self.client.get(self._share_url())
        body = resp.content.decode()
        self.assertIn('sms:254722000111', body)
        self.assertIn('parent account', body)

    def test_share_results_flags_missing_phone(self):
        self.student.guardian_phone = ''
        self.student.save()
        resp = self.client.get(self._share_url())
        body = resp.content.decode()
        self.assertIn('missing a phone', body)
        self.assertIn('No parent phone on file', body)


    def test_share_results_bulk_sms_prefills_all_reachable_parents(self):
        Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name="Brian", last_name="Kiprop", admission_number="103",
            guardian_phone="0733444555",
        )
        resp = self.client.get(self._share_url())
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('SMS All Parents', body)
        self.assertIn('sms:254712345678,254733444555?body=', body)
        self.assertIn('results%20are%20ready', body)
        self.assertIn('Send one generic announcement instead', body)

    def test_share_results_detailed_bulk_run_uses_each_learners_message(self):
        # FB-2026-00164 — “SMS All Parents” starts a guided personalised run:
        # each parent's composer carries only their own learner's full result.
        brian = Student.objects.create(
            school=self.school, grade=self.grade, stream=self.stream,
            first_name="Brian", last_name="Kiprop", admission_number="103",
            guardian_phone="0733444555",
        )
        for subject, score in ((self.math, 70), (self.english, 50)):
            Mark.objects.create(
                school=self.school, student=brian, subject=subject,
                assessment=self.assessment, score=score, max_score=100,
            )
        resp = self.client.get(self._share_url())
        self.assertEqual(resp.status_code, 200)
        messages = {
            row['phone']: row['message']
            for row in resp.context['detailed_sms_messages']
        }
        self.assertIn('254712345678', messages)
        self.assertIn('254733444555', messages)
        self.assertIn('Ann Chebet', messages['254712345678'])
        self.assertIn('Mathematics 80 EE2', messages['254712345678'])
        self.assertIn('Brian Kiprop', messages['254733444555'])
        self.assertIn('Mathematics 70 ME1', messages['254733444555'])
        self.assertNotIn('Ann Chebet', messages['254733444555'])
        body = resp.content.decode()
        self.assertIn('id="detailed-sms-data"', body)
        self.assertIn('Start the guided run instead', body)

    def test_share_results_bulk_sms_hidden_for_single_learner(self):
        resp = self.client.get(self._share_url(student=self.student.id))
        self.assertNotIn('SMS All Parents', resp.content.decode())

    def test_share_results_requires_params(self):
        resp = self.client.get(reverse('portal:share_results'))
        self.assertEqual(resp.status_code, 302)

    def test_share_results_admin_only(self):
        teacher = User.objects.create_user(
            username='teacher@shr001', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        self.client.force_login(teacher)
        resp = self.client.get(self._share_url())
        self.assertEqual(resp.status_code, 302)
