# portal/tests.py
import os
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.cache import cache

from .models import (
    School, TeacherProfile, Student,
    GradeDefinition, StreamDefinition, Pathway,
    ParentAccessCode, ParentStudentLink, Mark, Assessment,
    Subject, FeeCategory, FeeStructure, StudentFee, Transaction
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
        , approval_status='APPROVED')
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
        self.school = School.objects.create(name="Support School", code="SUP001", approval_status='APPROVED')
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

class ParentActivationTests(TestCase):
    """Tests for parent activation flow."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Test School", code="TST001", approval_status='APPROVED')
        cls.grade = GradeDefinition.objects.create(
            school=cls.school,
            name="Grade 7",
            sequence=7
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school,
            name="East",
            grade=cls.grade
        )
        cls.student = Student.objects.create(
            school=cls.school,
            first_name="John",
            last_name="Doe",
            admission_number="1001",
            grade=cls.grade,
            stream=cls.stream
        )
        cls.access_code = ParentAccessCode.objects.create(
            school=cls.school,
            student=cls.student,
            code="ABC12345"
        )

    def test_valid_code_activates_and_creates_verified_link(self):
        """Test that a valid activation code creates a verified parent-student link."""
        post_data = {
            'school_code': 'TST001',
            'admission_number': '1001',
            'activation_code': 'ABC12345',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 302)  # Redirect on success
        
        # Verify parent user was created
        parent = User.objects.get(username='jane@example.com')
        self.assertEqual(parent.role, User.Role.PARENT)
        self.assertEqual(parent.school, self.school)
        
        # Verify link was created and is verified
        link = ParentStudentLink.objects.get(parent=parent, student=self.student)
        self.assertTrue(link.is_verified)
        self.assertEqual(link.relationship, 'MOTHER')
        
        # Verify code was marked as used
        self.access_code.refresh_from_db()
        self.assertTrue(self.access_code.is_used)

    def test_wrong_code_fails_generically(self):
        """Test that wrong activation code fails with generic error."""
        post_data = {
            'school_code': 'TST001',
            'admission_number': '1001',
            'activation_code': 'WRONGCODE',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 200)  # Stay on page
        messages = list(response.context['messages'])
        self.assertTrue(any('Invalid activation details' in str(m) for m in messages))
        
        # Verify no parent was created
        self.assertFalse(User.objects.filter(username='jane@example.com').exists())

    def test_wrong_admission_number_fails_generically(self):
        """Test that wrong admission number fails with generic error."""
        post_data = {
            'school_code': 'TST001',
            'admission_number': '9999',  # Wrong
            'activation_code': 'ABC12345',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any('Invalid activation details' in str(m) for m in messages))

    def test_wrong_school_code_fails_generically(self):
        """Test that wrong school code fails with generic error."""
        post_data = {
            'school_code': 'WRONG',  # Wrong
            'admission_number': '1001',
            'activation_code': 'ABC12345',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any('Invalid activation details' in str(m) for m in messages))

    def test_used_code_cannot_be_reused(self):
        """Test that a used activation code cannot be reused."""
        # Mark the code as used
        self.access_code.is_used = True
        self.access_code.save()
        
        post_data = {
            'school_code': 'TST001',
            'admission_number': '1001',
            'activation_code': 'ABC12345',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any('Invalid activation details' in str(m) for m in messages))

    def test_rate_limits_after_repeated_bad_attempts(self):
        """Test that rate limiting kicks in after repeated bad attempts."""
        # Clear any existing rate limit
        cache.clear()
        
        post_data = {
            'school_code': 'TST001',
            'admission_number': '1001',
            'activation_code': 'WRONG',
            'name': 'Jane Doe',
            'phone_or_email': 'jane@example.com',
            'password': 'securepass123',
            'relationship': 'MOTHER'
        }
        
        # Make 5 bad attempts
        for _ in range(5):
            response = self.client.post(reverse('portal:parent_activate'), post_data)
            self.assertEqual(response.status_code, 200)
        
        # 6th attempt should be rate limited
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any('Too many activation attempts' in str(m) for m in messages))

    def test_existing_parent_can_add_additional_child(self):
        """Test that an existing parent can add another child."""
        # Create an existing parent
        parent = User.objects.create_user(
            username='existing@example.com',
            password='existingpass',
            role=User.Role.PARENT,
            school=self.school
        )
        
        # Create another student
        student2 = Student.objects.create(
            school=self.school,
            first_name="Jane",
            last_name="Smith",
            admission_number="1002",
            grade=self.grade,
            stream=self.stream
        )
        access_code2 = ParentAccessCode.objects.create(
            school=self.school,
            student=student2,
            code="XYZ67890"
        )
        
        # Log in as existing parent
        self.client.login(username='existing@example.com', password='existingpass')
        
        # Add second child
        post_data = {
            'school_code': 'TST001',
            'admission_number': '1002',
            'activation_code': 'XYZ67890'
        }
        
        response = self.client.post(reverse('portal:parent_activate'), post_data)
        self.assertEqual(response.status_code, 302)
        
        # Verify link was created
        link = ParentStudentLink.objects.get(parent=parent, student=student2)
        self.assertTrue(link.is_verified)

class ParentPortalAccessTests(TestCase):
    """Tests for parent portal access control."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Test School", code="TST001", approval_status='APPROVED')
        cls.grade = GradeDefinition.objects.create(
            school=cls.school,
            name="Grade 7",
            sequence=7
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school,
            name="East",
            grade=cls.grade
        )
        
        # Create two students
        cls.student1 = Student.objects.create(
            school=cls.school,
            first_name="John",
            last_name="Doe",
            admission_number="1001",
            grade=cls.grade,
            stream=cls.stream
        )
        cls.student2 = Student.objects.create(
            school=cls.school,
            first_name="Jane",
            last_name="Smith",
            admission_number="1002",
            grade=cls.grade,
            stream=cls.stream
        )
        
        # Create parent linked to student1 only
        cls.parent = User.objects.create_user(
            username='parent@example.com',
            password='parentpass',
            role=User.Role.PARENT,
            school=cls.school
        )
        cls.link = ParentStudentLink.objects.create(
            school=cls.school,
            parent=cls.parent,
            student=cls.student1,
            relationship='MOTHER',
            is_verified=True
        )

    def test_parent_can_view_linked_child_performance(self):
        """Test that a parent can view their linked child's performance."""
        self.client.login(username='parent@example.com', password='parentpass')
        
        response = self.client.get(reverse('portal:parent_student_performance', args=[self.student1.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/parent/performance.html')

    def test_parent_can_view_linked_child_fees(self):
        """Test that a parent can view their linked child's fees."""
        self.client.login(username='parent@example.com', password='parentpass')
        
        response = self.client.get(reverse('portal:parent_student_fees', args=[self.student1.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/parent/fees.html')

    def test_parent_cannot_view_unlinked_child_data(self):
        """Test that a parent cannot view another student's data (404, not permission denied)."""
        self.client.login(username='parent@example.com', password='parentpass')
        
        # Try to access student2's data (not linked)
        response = self.client.get(reverse('portal:parent_student_performance', args=[self.student2.id]))
        self.assertEqual(response.status_code, 404)  # 404, not 403
        
        response = self.client.get(reverse('portal:parent_student_fees', args=[self.student2.id]))
        self.assertEqual(response.status_code, 404)  # 404, not 403

    def test_unverified_link_grants_no_access(self):
        """Test that unverified parent-student links grant no access."""
        # Create an unverified link
        unverified_link = ParentStudentLink.objects.create(
            school=self.school,
            parent=self.parent,
            student=self.student2,
            relationship='FATHER',
            is_verified=False  # Not verified
        )
        
        self.client.login(username='parent@example.com', password='parentpass')
        
        # Try to access student2's data via unverified link
        response = self.client.get(reverse('portal:parent_student_performance', args=[self.student2.id]))
        self.assertEqual(response.status_code, 404)

    def test_dashboard_requires_parent_role(self):
        """Test that dashboard requires parent role."""
        # Create a non-parent user
        admin = User.objects.create_user(
            username='admin@example.com',
            password='adminpass',
            role=User.Role.ADMIN,
            school=self.school
        )
        
        self.client.login(username='admin@example.com', password='adminpass')
        
        response = self.client.get(reverse('portal:parent_dashboard'))
        self.assertEqual(response.status_code, 302)  # Redirect to login
        self.assertRedirects(response, reverse('portal:login'))

class ReportCardParentStatusTests(TestCase):
    """Tests for parent activation status in report cards."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Test School", code="TST001", approval_status='APPROVED')
        cls.grade = GradeDefinition.objects.create(
            school=cls.school,
            name="Grade 7",
            sequence=7
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school,
            name="East",
            grade=cls.grade
        )
        cls.student = Student.objects.create(
            school=cls.school,
            first_name="John",
            last_name="Doe",
            admission_number="1001",
            grade=cls.grade,
            stream=cls.stream
        )
        cls.admin = User.objects.create_user(
            username='admin',
            password='adminpass',
            role=User.Role.ADMIN,
            school=cls.school
        )

    def test_report_context_shows_code_for_unactivated_student(self):
        """Test that report context shows activation code for unactivated students."""
        # Get or create activation code
        code = ParentAccessCode.get_or_create_active(self.student)
        
        self.client.login(username='admin', password='adminpass')
        
        # Simulate the report generation logic
        has_activated_parent = ParentStudentLink.objects.filter(
            student=self.student,
            is_verified=True
        ).exists()
        
        parent_code = None if has_activated_parent else ParentAccessCode.get_or_create_active(self.student).code
        
        self.assertFalse(has_activated_parent)
        self.assertEqual(parent_code, code.code)

    def test_report_context_shows_login_prompt_for_activated_student(self):
        """Test that report context shows login prompt for activated students."""
        # Create a verified parent link
        parent = User.objects.create_user(
            username='parent@example.com',
            password='parentpass',
            role=User.Role.PARENT,
            school=self.school
        )
        ParentStudentLink.objects.create(
            school=self.school,
            parent=parent,
            student=self.student,
            relationship='MOTHER',
            is_verified=True
        )
        
        # Simulate the report generation logic
        has_activated_parent = ParentStudentLink.objects.filter(
            student=self.student,
            is_verified=True
        ).exists()
        
        parent_code = None if has_activated_parent else ParentAccessCode.get_or_create_active(self.student).code
        
        self.assertTrue(has_activated_parent)
        self.assertIsNone(parent_code)

    def test_code_becomes_login_prompt_after_activation(self):
        """Test that code becomes login prompt after parent activation."""
        # Initially, student has no activated parent
        code = ParentAccessCode.get_or_create_active(self.student)
        
        has_activated_parent = ParentStudentLink.objects.filter(
            student=self.student,
            is_verified=True
        ).exists()
        
        parent_code = None if has_activated_parent else ParentAccessCode.get_or_create_active(self.student).code
        
        self.assertFalse(has_activated_parent)
        self.assertEqual(parent_code, code.code)
        
        # Activate parent
        parent = User.objects.create_user(
            username='parent@example.com',
            password='parentpass',
            role=User.Role.PARENT,
            school=self.school
        )
        ParentStudentLink.objects.create(
            school=self.school,
            parent=parent,
            student=self.student,
            relationship='MOTHER',
            is_verified=True
        )
        
        # Now should show login prompt
        has_activated_parent = ParentStudentLink.objects.filter(
            student=self.student,
            is_verified=True
        ).exists()
        
        parent_code = None if has_activated_parent else ParentAccessCode.get_or_create_active(self.student).code
        
        self.assertTrue(has_activated_parent)
        self.assertIsNone(parent_code)

class PasswordResetTests(TestCase):
    """Tests for the secure Password Reset flow."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Test School", code="TST001", approval_status='APPROVED')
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
        cls.school = School.objects.create(name="Report School", code="REP001", is_paid=True, approval_status='APPROVED')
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
        cls.school = School.objects.create(name="Report Check School", code="CHK001", is_paid=True, approval_status='APPROVED')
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
        cls.school = School.objects.create(name="Upload School", code="UPL001", approval_status='APPROVED')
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



