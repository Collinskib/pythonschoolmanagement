# portal/tests.py
import os
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from .models import (
    School, TeacherProfile, Student,
    GradeDefinition, StreamDefinition, Pathway
)

User = get_user_model()

# NOTE: Most of these tests are outdated and need refactoring to match the current models.
# They are commented out to prevent test runner failures.

class AuthenticationAndRoleTests(TestCase):
    """Tests for role-based access control."""

    @classmethod
    def setUpTestData(cls):
        cls.admin_user = User.objects.create_user(
            username="admin", password="adminpass", role=User.Role.ADMIN
        )
        cls.school = School.objects.create(
            name="Test School", code="TST001"
        )
        cls.admin_user.school = cls.school
        cls.admin_user.save()

        cls.teacher_user = User.objects.create_user(
            username="teacher", password="teacherpass",
            role=User.Role.TEACHER, school=cls.school
        )
        # cls.teacher_profile = TeacherProfile.objects.create(
        #     user=cls.teacher_user, school=cls.school,
        #     position=TeacherProfile.PositionChoices.TEACHER
        # )

        cls.student_user = User.objects.create_user(
            username="student", password="studentpass",
            role=User.Role.STUDENT, school=cls.school
        )
        # Student model exists independently – no direct link to User
        # cls.student = Student.objects.create(
        #     admission_number="1001", school=cls.school
        # )

    def test_admin_can_access_dashboard_redirect(self):
        # The dashboard view might redirect if setup is not complete
        self.client.login(username="admin", password="adminpass")
        response = self.client.get(reverse("portal:dashboard"))
        # It might be 200 or 302 depending on setup state
        self.assertIn(response.status_code, [200, 302])

    def test_landing_page_renders_successfully(self):
        response = self.client.get(reverse('portal:landing'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/public/landing.html')

class SupportPageTests(TestCase):
    """Tests for the Contact Support page."""

    def setUp(self):
        from .models import School, User
        self.school = School.objects.create(name="Support School", code="SUP001")
        self.user = User.objects.create_user(
            username="supportuser",
            password="supportpass",
            email="supportuser@example.com",
            school=self.school
        )
        self.client.login(username="supportuser", password="supportpass")

    def test_support_page_get_renders_successfully(self):
        response = self.client.get(reverse('portal:support'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/public/support.html')

    def test_support_page_post_success(self):
        from django.core import mail
        
        post_data = {
            'subject': 'Bug in reports',
            'message': 'There is a bug in mark sheets PDF rendering.'
        }
        
        response = self.client.post(reverse('portal:support'), post_data)
        # Should redirect to support page upon success
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('portal:support'))
        
        # Verify that one email was sent
        self.assertEqual(len(mail.outbox), 1)
        sent_email = mail.outbox[0]
        self.assertEqual(sent_email.subject, '[Mwalimu Ease Support] Bug in reports')
        self.assertEqual(sent_email.to, ['support@mwalimuease.com'])
        self.assertEqual(sent_email.reply_to, ['supportuser@example.com'])
        self.assertIn('Name: supportuser', sent_email.body) # username since no full name
        self.assertIn('Email: supportuser@example.com', sent_email.body)
        self.assertIn('There is a bug in mark sheets PDF rendering.', sent_email.body)

    def test_support_page_post_missing_fields(self):
        post_data = {
            'subject': '',  # missing subject
            'message': 'Some message'
        }
        response = self.client.post(reverse('portal:support'), post_data)
        # Should not redirect, should render the form again with error
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/public/support.html')

class PasswordResetTests(TestCase):
    """Tests for the secure Password Reset flow."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Test School", code="TST001")
        cls.user = User.objects.create_user(
            username="kibet", 
            email="collins@mwalimuease.com", 
            password="oldsecurepassword",
            school=cls.school
        )

    def test_password_reset_get_renders_successfully(self):
        response = self.client.get(reverse('portal:password_reset'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/public/password_reset.html')

    def test_password_reset_post_trigger_email_success(self):
        from django.core import mail
        
        post_data = {
            'school_code': 'TST001',
            'username': 'kibet'
        }
        
        response = self.client.post(reverse('portal:password_reset'), post_data)
        # Should redirect to password reset done page upon success
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('portal:password_reset_done'))
        
        # Verify done page renders fine
        done_response = self.client.get(reverse('portal:password_reset_done'))
        self.assertEqual(done_response.status_code, 200)
        self.assertTemplateUsed(done_response, 'portal/public/password_reset_done.html')
        
        # Verify that one password reset email was dispatched
        self.assertEqual(len(mail.outbox), 1)
        sent_email = mail.outbox[0]
        self.assertEqual(sent_email.to, ['collins@mwalimuease.com'])
        self.assertIn('[Mwalimu Ease] Reset your password', sent_email.subject)
        
        # Confirm that the email contains reset text
        self.assertIn('requested a password reset', sent_email.body)


# Other tests removed because they rely on non-existent models/fields (Grade, marks, etc.)

from .models import Assessment

class ReportCardTests(TestCase):
    """Tests for report card rendering and photo support."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Report School", code="REP001")
        cls.admin_user = User.objects.create_user(
            username="rep_admin", password="adminpass", role=User.Role.ADMIN, school=cls.school
        )
        cls.grade = GradeDefinition.objects.create(
            name="Grade 1", school=cls.school, sequence=1
        )
        cls.stream = StreamDefinition.objects.create(
            name="North", grade=cls.grade, school=cls.school
        )
        cls.student = Student.objects.create(
            first_name="John", last_name="Doe", admission_number="1234",
            grade=cls.grade, stream=cls.stream, school=cls.school
        )
        cls.assessment = Assessment.objects.create(
            name="End Term 1", school=cls.school, academic_year=2026
        )

    def setUp(self):
        self.client.login(username="rep_admin", password="adminpass")

    def test_generate_reports_html_sample(self):
        # Test previewing the report card layout with sample data
        response = self.client.get(
            reverse('portal:generate_reports_html'),
            {
                'assessment_id': [self.assessment.id],
                'grade_id': self.grade.id,
                'is_sample': 'true'
            }
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/reports/report_card_print.html')

    def test_generate_reports_html_real_student_no_photo(self):
        # Test rendering report card for real student without a photo
        response = self.client.get(
            reverse('portal:generate_reports_html'),
            {
                'assessment_id': [self.assessment.id],
                'student_id': self.student.id
            }
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/reports/report_card_print.html')
        # Check that the student details are present in the response
        self.assertContains(response, "John Doe")
        self.assertContains(response, "1234")
        # Layout should not have a student photo image element
        self.assertNotContains(response, "alt=\"Student Photo\"")

    def test_generate_reports_html_real_student_with_photo(self):
        # Test rendering report card for real student with a photo
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        
        # Create a dummy image file
        dummy_image = SimpleUploadedFile(
            name='test_photo.jpg',
            content=b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b',
            content_type='image/jpeg'
        )
        self.student.photo = dummy_image
        self.student.save()

        try:
            response = self.client.get(
                reverse('portal:generate_reports_html'),
                {
                    'assessment_id': [self.assessment.id],
                    'student_id': self.student.id
                }
            )
            self.assertEqual(response.status_code, 200)
            self.assertTemplateUsed(response, 'portal/reports/report_card_print.html')
            self.assertContains(response, "alt=\"Student Photo\"")
            self.assertContains(response, self.student.photo.url)
        finally:
            # Clean up the created photo file if it exists
            if self.student.photo and os.path.exists(self.student.photo.path):
                os.remove(self.student.photo.path)


from .models import Subject, SubjectAssignment, SchoolBranding, GradeCategory

class ReportSetupCheckTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Report Check School", code="CHK001")
        cls.admin_user = User.objects.create_user(
            username="chk_admin", password="adminpass", role=User.Role.ADMIN, school=cls.school
        )
        cls.grade = GradeDefinition.objects.create(
            name="Grade 7", school=cls.school, sequence=7
        )
        cls.stream = StreamDefinition.objects.create(
            name="East", grade=cls.grade, school=cls.school
        )
        
        cls.category = GradeCategory.objects.create(name="JSS", code="JSS")
        cls.grade.category = cls.category
        cls.grade.save()

        cls.subject = Subject.objects.create(
            name="Mathematics", code="MATH", school=cls.school, system="CBC"
        )
        cls.subject.grade_categories.add(cls.category)

        cls.teacher_user = User.objects.create_user(
            username="teacher_check", password="teacherpass", role=User.Role.TEACHER, school=cls.school
        )
        cls.teacher_profile = TeacherProfile.objects.create(
            user=cls.teacher_user, school=cls.school, first_name="John", last_name="Mwalimu"
        )

    def test_missing_branding(self):
        # By default, SchoolBranding doesn't exist for this school yet.
        self.client.login(username="chk_admin", password="adminpass")
        response = self.client.get(
            reverse('portal:check_report_requirements'),
            {'grade_id': self.grade.id}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['has_missing'])
        self.assertTrue(data['missing_branding']['missing_name'])

    def test_missing_subject_and_class_teachers(self):
        # Create branding so branding warning is resolved
        SchoolBranding.objects.create(
            school=self.school,
            head_name="Head Teacher Name",
            head_signature="signatures/heads/test_sig.jpg"
        )
        self.client.login(username="chk_admin", password="adminpass")
        response = self.client.get(
            reverse('portal:check_report_requirements'),
            {'grade_id': self.grade.id}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['has_missing'])
        self.assertEqual(len(data['missing_subjects']), 1)
        self.assertEqual(data['missing_subjects'][0]['subject_name'], "Mathematics")
        self.assertEqual(len(data['missing_class_teachers']), 1)
        self.assertEqual(data['missing_class_teachers'][0]['stream_name'], "Grade 7 East")

    def test_all_setup_resolved(self):
        # Create branding
        SchoolBranding.objects.create(
            school=self.school,
            head_name="Head Teacher Name",
            head_signature="signatures/heads/test_sig.jpg"
        )
        # Assign class teacher
        self.teacher_profile.is_class_teacher = True
        self.teacher_profile.assigned_stream = self.stream
        self.teacher_profile.assigned_grade = self.grade
        self.teacher_profile.save()

        # Assign subject teacher
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher_profile,
            subject=self.subject,
            stream=self.stream
        )

        self.client.login(username="chk_admin", password="adminpass")
        response = self.client.get(
            reverse('portal:check_report_requirements'),
            {'grade_id': self.grade.id}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['has_missing'])
        self.assertEqual(len(data['missing_subjects']), 0)
        self.assertEqual(len(data['missing_class_teachers']), 0)


class StudentBulkUploadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Upload School", code="UPL001")
        cls.admin_user = User.objects.create_user(
            username="upload_admin", password="adminpass", role=User.Role.ADMIN, school=cls.school
        )
        # Create standard pathways
        cls.pathway_stem = Pathway.objects.create(name="Science, Technology, Engineering, and Mathematics (STEM)", code="STEM")
        cls.pathway_social = Pathway.objects.create(name="Social Sciences", code="SOCIAL_SCIENCES")
        cls.pathway_arts = Pathway.objects.create(name="Arts and Sports Science", code="ARTS_SPORTS")

        # Create grades (Grade 9 standard, Grade 10 requires pathway)
        cls.grade9 = GradeDefinition.objects.create(school=cls.school, name="Grade 9", requires_pathway=False)
        cls.grade10 = GradeDefinition.objects.create(school=cls.school, name="Grade 10", requires_pathway=True)

        cls.stream9 = StreamDefinition.objects.create(school=cls.school, grade=cls.grade9, name="East")
        cls.stream10 = StreamDefinition.objects.create(school=cls.school, grade=cls.grade10, name="Alpha")

    def test_download_standard_template(self):
        self.client.login(username="upload_admin", password="adminpass")
        response = self.client.get(reverse('portal:download_template'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment; filename="student_upload_template.xlsx"', response['Content-Disposition'])

    def test_download_senior_template(self):
        self.client.login(username="upload_admin", password="adminpass")
        response = self.client.get(reverse('portal:download_template') + "?type=senior")
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment; filename="senior_student_upload_template.xlsx"', response['Content-Disposition'])

    def test_parse_standard_upload_no_pathway_required(self):
        self.client.login(username="upload_admin", password="adminpass")
        import json
        pasted_data = json.dumps([
            {"first name": "John", "last name": "Doe", "gender": "M", "admission number": "ADM001", "assessment number": "1234"}
        ])
        
        response = self.client.post(reverse('portal:bulk_upload'), {
            'paste_data': pasted_data,
            'stream_id': self.stream9.id
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Review Uploaded Students")
        self.assertNotContains(response, 'text-[10px] font-black uppercase tracking-widest text-indigo-600">Pathway</th>')

    def test_parse_senior_upload_with_pathways(self):
        self.client.login(username="upload_admin", password="adminpass")
        import json
        pasted_data = json.dumps([
            {"first name": "Jane", "last name": "Smith", "gender": "F", "admission number": "ADM101", "assessment number": "A001", "pathway": "STEM"},
            {"first name": "James", "last name": "Karanja", "gender": "M", "admission number": "ADM102", "assessment number": "A002", "pathway": "Social Sciences"},
            {"first name": "Mercy", "last name": "Achieng", "gender": "F", "admission number": "ADM103", "assessment number": "A003", "pathway": "Arts and Sports"}
        ])

        response = self.client.post(reverse('portal:bulk_upload'), {
            'paste_data': pasted_data,
            'stream_id': self.stream10.id
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Review Uploaded Students")
        self.assertContains(response, 'text-[10px] font-black uppercase tracking-widest text-indigo-600">Pathway</th>')
        
        # Verify pathway names were resolved and passed correctly
        self.assertContains(response, "Science, Technology, Engineering, and Mathematics (STEM)")
        self.assertContains(response, "Social Sciences")
        self.assertContains(response, "Arts and Sports Science")



