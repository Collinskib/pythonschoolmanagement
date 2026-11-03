import json
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from portal.models import School, GradeDefinition, StreamDefinition, Student

User = get_user_model()


class BulkUploadNoStreamsTest(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="No Stream School", code="NSM001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@nsm001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7,
        )
        self.client.force_login(self.admin)

    def test_grade_only_preview_has_no_error_and_flags(self):
        records = [{
            "row_idx": 2, "first_name": "John", "last_name": "Doe",
            "gender": "M", "admission_number": "1001", "assessment_number": "",
            "grade_name": "Grade 7", "stream_name": "", "stream_id": "",
            "grade_id": self.grade.id, "pathway_name": "", "pathway_id": "",
            "error": None, "is_auto_adm": False, "grade_requires_pathway": False,
        }]
        r = self.client.post(reverse('portal:bulk_upload'), {
            'records': json.dumps(records),
        })
        self.assertEqual(r.status_code, 200)
        students = r.context['students']
        self.assertIsNone(students[0]['error'])
        self.assertEqual(students[0]['grade_id'], self.grade.id)
        self.assertEqual(students[0]['stream_id'], '')
        self.assertIn('grade_requires_pathway', students[0])
        self.assertFalse(r.context['has_errors'])

    def test_grade_only_save_creates_students(self):
        r = self.client.post(reverse('portal:bulk_upload'), {
            'confirm_save': '1',
            'first_name': ['John'], 'last_name': ['Doe'], 'gender': ['M'],
            'admission_number': ['1001'], 'assessment_number': [''],
            'stream_id': [''], 'grade_id': [str(self.grade.id)], 'pathway_id': [''],
        })
        self.assertEqual(r.status_code, 302)
        s = Student.objects.get(school=self.school, admission_number='1001')
        self.assertEqual(s.grade, self.grade)
        self.assertIsNone(s.stream)

    def test_stream_upload_still_works(self):
        stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )
        records = [{
            "row_idx": 2, "first_name": "Jane", "last_name": "Doe",
            "gender": "F", "admission_number": "2001", "assessment_number": "",
            "grade_name": "Grade 7", "stream_name": "East", "stream_id": stream.id,
            "grade_id": self.grade.id, "pathway_name": "", "pathway_id": "",
            "error": None, "is_auto_adm": False, "grade_requires_pathway": False,
        }]
        r = self.client.post(reverse('portal:bulk_upload'), {
            'records': json.dumps(records),
        })
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['students'][0]['error'])
        r2 = self.client.post(reverse('portal:bulk_upload'), {
            'confirm_save': '1',
            'first_name': ['Jane'], 'last_name': ['Doe'], 'gender': ['F'],
            'admission_number': ['2001'], 'assessment_number': [''],
            'stream_id': [str(stream.id)], 'grade_id': [''], 'pathway_id': [''],
        })
        s = Student.objects.get(school=self.school, admission_number='2001')
        self.assertEqual(s.stream, stream)
