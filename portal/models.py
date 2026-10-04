import random
import re
import string
import os
from decimal import Decimal
from django.db import models
from django.urls import reverse
from django.db.models.functions import Lower
from django.contrib.auth.models import AbstractUser
from django.utils.text import slugify
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.utils import timezone
from datetime import timedelta
from .image_utils import optimize_image_upload

# ----------------------------------------------------------------------
# 1. Tenant Base Model
# ----------------------------------------------------------------------
class SchoolOwnedModel(models.Model):
    """Abstract base to ensure multi-tenancy data isolation."""
    school = models.ForeignKey('School', on_delete=models.CASCADE)

    class Meta:
        abstract = True

# ----------------------------------------------------------------------
# 2. Authentication & School
# ----------------------------------------------------------------------
class School(models.Model):
    class ApprovalStatus(models.TextChoices):
        PENDING = 'PENDING', 'Pending approval'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    name = models.CharField(max_length=255)
    code = models.CharField(max_length=20, unique=True)
    address = models.TextField(blank=True)
    motto = models.CharField(max_length=255, blank=True, default="")
    recovery_email = models.EmailField(null=True, blank=True, help_text="Used for password reset recovery and administrative alerts")
    phone = models.CharField(
        max_length=20,
        blank=True,
        default='',
        validators=[RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")],
        help_text="Primary school contact phone number"
    )
    
    # Temporary storage for setup credentials (cleared after first successful dashboard entry)
    temp_admin_username = models.CharField(max_length=100, null=True, blank=True)
    temp_admin_password = models.CharField(max_length=100, null=True, blank=True)
    is_paid = models.BooleanField(default=False)
    approval_status = models.CharField(
        max_length=10,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        help_text="New schools stay pending until approved by a site admin."
    )
    pro_expiry_date = models.DateField(null=True, blank=True, help_text="Deadline for Pro account subscription")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        TEACHER = "TEACHER", "Teacher"
        STUDENT = "STUDENT", "Student"
        SUPPORT_STAFF = "SUPPORT_STAFF", "Support Staff"
        PARENT = "PARENT", "Parent"

    role = models.CharField(max_length=15, choices=Role.choices, default=Role.ADMIN)
    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True, blank=True)
    has_completed_setup = models.BooleanField(default=True)
    accepted_affiliate_terms = models.BooleanField(default=False, help_text="User has accepted the affiliate terms and conditions")
    referral_code = models.CharField(max_length=20, blank=True, null=True, unique=True, db_index=True)
    affiliate_balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), help_text="Total affiliate commission earned")
    payout_phone = models.CharField(
        max_length=20,
        blank=True,
        default='',
        validators=[RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")],
        help_text="Mobile money number for affiliate payouts. Added once and cannot be changed."
    )

class LearningStage(models.TextChoices):
    KINDERGARTEN = 'KINDERGARTEN', 'Kindergarten'
    PRIMARY = 'PRIMARY', 'Primary'
    JUNIOR_SCHOOL = 'JUNIOR_SCHOOL', 'Junior School'
    SENIOR_SCHOOL = 'SENIOR_SCHOOL', 'Senior School'

class SeniorPathway(models.TextChoices):
    NONE = 'NONE', 'None'
    STEM = 'STEM', 'STEM'
    SOCIAL_SCIENCES = 'SOCIAL_SCIENCES', 'Social Sciences'
    ARTS_SPORTS = 'ARTS_SPORTS', 'Arts and Sports'

# ----------------------------------------------------------------------
# 3. Academic Structure
# ----------------------------------------------------------------------
class GradeCategory(models.Model):
    name = models.CharField(max_length=50) # e.g. "Junior Secondary"
    code = models.CharField(max_length=20, unique=True) # e.g. "JSS"

    def __str__(self):
        return self.name


# AFTER
class Pathway(models.Model):
    name = models.CharField(max_length=150, unique=True)
    code = models.CharField(max_length=20, unique=True)
    description = models.TextField(blank=True, null=True)

    # Subjects that belong to this pathway (configured by admin in subject setup)
    subjects = models.ManyToManyField('Subject', blank=True, related_name='pathways')

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']


class Track(models.Model):
    """Track/Specialization within a Pathway (e.g., 'Pure Sciences' within STEM)"""
    pathway = models.ForeignKey(Pathway, on_delete=models.CASCADE, related_name='tracks')
    name = models.CharField(max_length=100)  # e.g. "Pure Sciences", "Humanities and Business Studies"
    code = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True, null=True)
    # JSON list of suggested subjects for this track
    suggested_subjects = models.JSONField(default=list, blank=True)
    # School-specific subject configuration: JSON list of subject IDs (compulsory in this track)
    compulsory_subjects = models.JSONField(default=list, blank=True, help_text="IDs of subjects that must be taken in this track")
    # School-specific subject configuration: JSON list of subject IDs (available/elective in this track)
    available_subjects = models.JSONField(default=list, blank=True, help_text="IDs of all subjects available (compulsory + elective) in this track")

    def __str__(self):
        return f"{self.pathway.name} - {self.name}"

    class Meta:
        unique_together = ('pathway', 'name')
        ordering = ['pathway', 'name']


class SchoolEnabledPathway(models.Model):
    """Track which pathways are enabled for each school"""
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='enabled_pathways')
    pathway = models.ForeignKey(Pathway, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('school', 'pathway')
        verbose_name_plural = "School Enabled Pathways"

    def __str__(self):
        return f"{self.school.name} - {self.pathway.name} ({'Enabled' if self.enabled else 'Disabled'})"


class GradeDefinition(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g., "Grade 7"
    sequence = models.IntegerField(default=0) # For ordering PP1 -> Grade 12
    category = models.ForeignKey(GradeCategory, on_delete=models.SET_NULL, null=True, blank=True)
    learning_stage = models.CharField(max_length=20, choices=LearningStage.choices, default=LearningStage.PRIMARY)
    pathway = models.CharField(max_length=20, choices=SeniorPathway.choices, default=SeniorPathway.NONE)
    min_subjects = models.PositiveSmallIntegerField(default=0)
    max_subjects = models.PositiveSmallIntegerField(default=0)
    available_subjects = models.ManyToManyField('Subject', blank=True, related_name='grade_definitions')
    requires_pathway = models.BooleanField(default=False) # Set to True for Grade 10, 11, 12

    def clean(self):
        super().clean()
        if self.max_subjects < self.min_subjects:
            raise models.ValidationError({'max_subjects': 'Maximum subjects must be greater than or equal to minimum subjects.'})

    def save(self, *args, **kwargs):
        name = (self.name or '').strip().lower()

        stage = None
        requires_pathway = False

        # Hard-coded mapping by grade/form name
        pp_match = re.match(r'^(pp|pre-primary)\s*(1|2)$', name, re.IGNORECASE)
        grade_match = re.match(r'^grade\s*(\d+)', name, re.IGNORECASE)
        form_match = re.match(r'^form\s*(\d+)', name, re.IGNORECASE)

        if pp_match:
            stage = LearningStage.KINDERGARTEN
        elif grade_match:
            number = int(grade_match.group(1))
            if 1 <= number <= 6:
                stage = LearningStage.PRIMARY
            elif 7 <= number <= 9:
                stage = LearningStage.JUNIOR_SCHOOL
            elif 10 <= number <= 12:
                stage = LearningStage.SENIOR_SCHOOL
                requires_pathway = True
        elif form_match:
            number = int(form_match.group(1))
            if 1 <= number <= 4:
                stage = LearningStage.SENIOR_SCHOOL

        # Only rely on the category when the name itself didn't determine the stage
        if stage is None and self.category:
            if self.category.code == 'KINDERGARTEN':
                stage = LearningStage.KINDERGARTEN
            elif self.category.code in ['LOWER_PRIMARY', 'UPPER_PRIMARY']:
                stage = LearningStage.PRIMARY
            elif self.category.code == 'JSS':
                stage = LearningStage.JUNIOR_SCHOOL
            elif self.category.code in ['SS_CBC', 'SS_844']:
                stage = LearningStage.SENIOR_SCHOOL

            if self.category.code == 'SS_CBC':
                requires_pathway = True
            else:
                requires_pathway = False

        if stage is None:
            stage = LearningStage.PRIMARY

        self.learning_stage = stage
        self.requires_pathway = requires_pathway

        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            update_fields = set(update_fields)
            update_fields.add('learning_stage')
            update_fields.add('requires_pathway')
            kwargs['update_fields'] = list(update_fields)

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_learning_stage_display()})"

class StreamDefinition(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g., "East" or "Blue"
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, related_name='streams')
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.grade.name} - {self.name}"
# ----------------------------------------------------------------------
# 4. Students
# ----------------------------------------------------------------------
class Student(SchoolOwnedModel):
    GENDER_CHOICES = [
        ('M', 'Male'),
        ('F', 'Female'),
    ]
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True, null=True)
    admission_number = models.CharField(max_length=50)
    assessment_number = models.CharField(max_length=50, blank=True, null=True)
    date_of_birth = models.DateField(null=True, blank=True)
    
    grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    pathway = models.ForeignKey(Pathway, on_delete=models.SET_NULL, null=True, blank=True) # Required for Grade 10, 11, 12
    track = models.ForeignKey('Track', on_delete=models.SET_NULL, null=True, blank=True, related_name='students')
    subject_combination = models.CharField(max_length=50, blank=True, null=True) # e.g. "AS1021" — determines the track
    
    # Life-cycle and Safeguards
    is_alumni = models.BooleanField(default=False)
    graduation_year = models.IntegerField(null=True, blank=True)
    
    previous_grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='promoted_from')
    previous_stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='promoted_from')
    previous_is_alumni = models.BooleanField(default=False)

    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'admission_number'], name='unique_adm_per_school')
        ]
    photo = models.ImageField(upload_to='student_photos/', null=True, blank=True)

    def save(self, *args, **kwargs):
        optimized = optimize_image_upload(self.photo)
        if optimized:
            self.photo = optimized
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"

    def get_performance_level(self):
        from django.db.models import Avg
        avg = Mark.objects.filter(student=self, school=self.school).aggregate(Avg('score'))['score__avg']
        if avg is None: return "N/A"
        
        scale = GradeScale.objects.filter(
            school=self.school,
            min_score__lte=avg,
            max_score__gte=avg
        ).first()
        return scale.grade_letter if scale else "Unknown"

# ----------------------------------------------------------------------
# 4.5 Parent Portal Models
# ----------------------------------------------------------------------
class ParentAccessCode(SchoolOwnedModel):
    """One-time activation codes for parents to link to their children."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='parent_access_codes')
    code = models.CharField(max_length=8, unique=True, db_index=True)
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Parent Access Code"
        verbose_name_plural = "Parent Access Codes"
        indexes = [
            models.Index(fields=['student', 'is_used']),
        ]

    @classmethod
    def get_or_create_active(cls, student):
        """Get or create an unused activation code for a student."""
        code = cls.objects.filter(student=student, is_used=False).first()
        if code is None:
            # Generate an 8-character code using unambiguous characters
            import secrets
            import string
            # Exclude 0, O, 1, I to avoid confusion
            alphabet = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
            code_str = ''.join(secrets.choice(alphabet) for _ in range(8))
            code = cls.objects.create(
                school=student.school,
                student=student,
                code=code_str
            )
        return code

    def __str__(self):
        return f"{self.student.admission_number} - {self.code}"

class ParentStudentLink(SchoolOwnedModel):
    """Links a parent user to their child(ren)."""
    class Relationship(models.TextChoices):
        MOTHER = "MOTHER", "Mother"
        FATHER = "FATHER", "Father"
        GUARDIAN = "GUARDIAN", "Guardian"
        OTHER = "OTHER", "Other"

    parent = models.ForeignKey(User, on_delete=models.CASCADE, related_name='children_links')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='parent_links')
    relationship = models.CharField(max_length=10, choices=Relationship.choices)
    is_verified = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Parent-Student Link"
        verbose_name_plural = "Parent-Student Links"
        unique_together = ('parent', 'student')
        indexes = [
            models.Index(fields=['parent', 'is_verified']),
            models.Index(fields=['student', 'is_verified']),
        ]

    def __str__(self):
        return f"{self.parent.get_full_name()} - {self.student.first_name} {self.student.last_name}"

# ----------------------------------------------------------------------
# 5. Subjects
# ----------------------------------------------------------------------
class Subject(SchoolOwnedModel):
    SYSTEM_CHOICES = [
        ('CBC', 'CBE'),
        ('844', '8-4-4'),
    ]
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, blank=True)
    system = models.CharField(max_length=10, choices=SYSTEM_CHOICES, default='CBC')
    learning_stage = models.CharField(max_length=20, choices=LearningStage.choices, default=LearningStage.PRIMARY)
    pathway = models.CharField(max_length=20, choices=SeniorPathway.choices, default=SeniorPathway.NONE)
    is_compulsory = models.BooleanField(default=False)
    requires_lab = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, help_text="Inactive subjects stay in the database (marks preserved) but are unchecked in Subject Setup and hidden from teaching tools.")
    description = models.TextField(blank=True)
    grade_categories = models.ManyToManyField(GradeCategory, related_name='subjects')
    track = models.ForeignKey('Track', on_delete=models.SET_NULL, null=True, blank=True, related_name='subjects')

    def __str__(self):
        return f"{self.name} ({self.get_learning_stage_display()})"

# ----------------------------------------------------------------------
# 6. Teachers
# ----------------------------------------------------------------------
class TeacherProfile(SchoolOwnedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='teacher_profile')
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    must_change_password = models.BooleanField(default=True)
    
    is_class_teacher = models.BooleanField(default=False)
    assigned_grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    assigned_stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='class_teacher_profile')
    assigned_level = models.CharField(max_length=20, choices=LearningStage.choices, blank=True, null=True,
                                      help_text='Learning level this teacher primarily teaches (kindergarten, primary, junior or senior)')

    signature = models.ImageField(upload_to='signatures/', null=True, blank=True)

    def save(self, *args, **kwargs):
        self.first_name = self.first_name.strip()
        self.last_name = self.last_name.strip()
        optimized_sig = optimize_image_upload(self.signature)
        if optimized_sig:
            self.signature = optimized_sig

        if not self.user_id or not self.user.username:
            # 1. Create a clean username: firstname.lastname@schoolcode
            # Use replace(' ', '') just in case there are internal spaces, though strip() handles ends
            clean_f = self.first_name.lower().replace(' ', '')
            clean_l = self.last_name.lower().replace(' ', '')
            clean_name = f"{clean_f}.{clean_l}"
            base_username = f"{clean_name}@{self.school.code.lower()}"
            
            # 2. Handle collisions (if two teachers have the same name)
            unique_username = base_username
            counter = 1
            while User.objects.filter(username=unique_username).exists():
                unique_username = f"{clean_name}{counter}@{self.school.code.lower()}"
                counter += 1
            
            # Create user if it doesn't exist
            if not self.user_id:
                initial_password = f"{self.first_name}{random.randint(100, 999)}"
                user = User.objects.create_user(
                    username=unique_username,
                    password=initial_password,
                    role=User.Role.TEACHER,
                    school=self.school
                )
                self.user = user
            else:
                self.user.username = unique_username
                self.user.save()
            
        super().save(*args, **kwargs)

class PasswordResetRequest(SchoolOwnedModel):
    """
    Staff-initiated password reset. Teachers/support staff have no email, so
    instead of a reset link we queue a request the school admin approves in
    person; approval generates a fresh temporary password shown once to the admin.
    """
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        DENIED = 'DENIED', 'Denied'

    EXPIRY_HOURS = 48

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='password_reset_requests')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='resolved_password_resets')

    @property
    def is_expired(self):
        return self.status == self.Status.PENDING and \
            self.created_at < timezone.now() - timedelta(hours=self.EXPIRY_HOURS)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Reset request: {self.user.username} ({self.get_status_display()})"

# ----------------------------------------------------------------------
# 7. Academics (Marks)
# ----------------------------------------------------------------------
class Mark(SchoolOwnedModel):
    student = models.ForeignKey(Student, on_delete=models.CASCADE)
    assessment = models.ForeignKey('Assessment', on_delete=models.CASCADE, null=True)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, null=True)
    max_score = models.IntegerField(default=100)
    # -1 is used as a marker for Y (Cancelled)
    score = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(-1)])
    paper_scores = models.JSONField(default=dict, blank=True, help_text="Per-paper raw scores, e.g. {\"p1\": 60, \"p2\": 50}")
    date_modified = models.DateTimeField(auto_now=True)

    def clean(self):
        super().clean()
        if self.score > self.max_score:
            from django.core.exceptions import ValidationError
            raise ValidationError({'score': f"Score ({self.score}) cannot exceed maximum score ({self.max_score})."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student.last_name} - {self.subject.name} - {self.score}/{self.max_score}"


class AssessmentSubjectMaxScore(SchoolOwnedModel):
    """Maximum score (out of) for a subject within a specific assessment."""
    assessment = models.ForeignKey('Assessment', on_delete=models.CASCADE, related_name='subject_max_scores')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='assessment_max_scores')
    max_score = models.IntegerField(default=100)
    is_multi_paper = models.BooleanField(default=False)
    entry_mode = models.CharField(max_length=20, default='single', choices=[
        ('single', 'Single Score Mode'),
        ('multi', 'Full Multi-Paper Mode'),
    ])
    calculation_mode = models.CharField(max_length=30, default='direct_sum', choices=[
        ('direct_sum', 'Direct Sum'),
        ('practical_weighted', 'Practical-Weighted (Sciences)'),
    ])
    papers_config = models.JSONField(default=list, blank=True, help_text="Paper definitions: [{\"paper_code\": \"p1\", \"paper_name\": \"Paper 1\", \"max_marks\": 80}, ...]")

    class Meta:
        unique_together = (('school', 'assessment', 'subject'),)

    def __str__(self):
        return f"{self.subject.name} — {self.assessment.name} (out of {self.max_score})"


class GradeScale(SchoolOwnedModel):
    grade_letter = models.CharField(max_length=5) # e.g., A, B, C
    min_score = models.DecimalField(max_digits=5, decimal_places=2)
    max_score = models.DecimalField(max_digits=5, decimal_places=2)

    def __str__(self):
        return f"{self.grade_letter} ({self.min_score}-{self.max_score})"

# ----------------------------------------------------------------------
# 7. Academic Terms & Assessments
# ----------------------------------------------------------------------
class AcademicTerm(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g., "Term 1"
    year = models.IntegerField(default=2026)
    is_active = models.BooleanField(default=False, help_text="Set this as the current active term for the school")
    
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.is_active:
            # When one term is set to active, deactivate all other terms for this school
            AcademicTerm.objects.filter(school=self.school, is_active=True).exclude(pk=self.pk).update(is_active=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} {self.year}"
    class Meta:
        unique_together = (('school', 'name', 'year'),)

class Assessment(SchoolOwnedModel):
    class Type(models.TextChoices):
        ALL_CLASSES = "ALL", "All Classes"
        SPECIFIC_CLASSES = "SPECIFIC", "Specific Classes"

    class Term(models.TextChoices):
        TERM_1 = "TERM_1", "Term 1"
        TERM_2 = "TERM_2", "Term 2"
        TERM_3 = "TERM_3", "Term 3"

    name = models.CharField(max_length=100) # e.g. "Term 1 CAT 1"
    academic_term = models.ForeignKey(AcademicTerm, on_delete=models.CASCADE, null=True, blank=True, related_name='assessments')
    academic_year = models.IntegerField(default=2026)
    term = models.CharField(max_length=10, choices=Term.choices, default=Term.TERM_1)
    type = models.CharField(max_length=10, choices=Type.choices, default=Type.ALL_CLASSES)
    applicable_grades = models.ManyToManyField(GradeDefinition, blank=True)
    deadline = models.DateField(null=True, blank=True, help_text="Deadline for marks entry")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.academic_year} {self.get_term_display()})"

class SubjectAssignment(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='assignments')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, null=True, blank=True, related_name='subject_assignments')
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    room = models.ForeignKey('Room', on_delete=models.SET_NULL, null=True, blank=True, related_name='subject_assignments')
    lessons_per_week = models.PositiveSmallIntegerField(default=1)
    double_lessons_per_week = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = ('subject', 'stream', 'school')

    def save(self, *args, **kwargs):
        if self.stream_id:
            self.grade_id = self.stream.grade_id
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.double_lessons_per_week > self.lessons_per_week // 2:
            from django.core.exceptions import ValidationError
            raise ValidationError({
                'double_lessons_per_week': 'Double lessons per week cannot exceed half of total lessons per week.'
            })

    def __str__(self):
        return f"{self.teacher.first_name} - {self.subject.name} ({self.stream or self.grade})"


class DoubleLessonRoom(SchoolOwnedModel):
    subject_assignment = models.ForeignKey(SubjectAssignment, on_delete=models.CASCADE, related_name='double_rooms')
    instance = models.PositiveSmallIntegerField(default=1)
    room = models.ForeignKey('Room', on_delete=models.SET_NULL, null=True, blank=True, related_name='double_lesson_assignments')

    class Meta:
        unique_together = ('subject_assignment', 'instance')

    def __str__(self):
        return f"Double {self.instance} for {self.subject_assignment} in {self.room}"


class ElectiveGroup(SchoolOwnedModel):
    name = models.CharField(max_length=100)
    learning_stage = models.CharField(max_length=20, choices=LearningStage.choices, default=LearningStage.PRIMARY)
    sessions_per_week = models.PositiveSmallIntegerField(default=1)
    double_sessions_per_week = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    streams = models.ManyToManyField(StreamDefinition, blank=True, related_name='elective_groups')

    class Meta:
        ordering = ['name']

    def clean(self):
        super().clean()
        if self.double_sessions_per_week > self.sessions_per_week:
            from django.core.exceptions import ValidationError
            raise ValidationError('Double sessions cannot exceed total sessions.')

    def __str__(self):
        return f"{self.name} ({self.get_learning_stage_display()})"


class ElectiveGroupSubject(SchoolOwnedModel):
    group = models.ForeignKey(ElectiveGroup, on_delete=models.CASCADE, related_name='subjects')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE)
    room = models.ForeignKey('Room', on_delete=models.SET_NULL, null=True, blank=True, related_name='elective_subjects')
    double_room = models.ForeignKey('Room', on_delete=models.SET_NULL, null=True, blank=True, related_name='elective_double_subjects')

    def __str__(self):
        return f"{self.subject.name} - {self.group.name}"

# ----------------------------------------------------------------------
# 7.5 Timetable
# ----------------------------------------------------------------------
class Day(models.TextChoices):
    MON = "MON", "Monday"
    TUE = "TUE", "Tuesday"
    WED = "WED", "Wednesday"
    THU = "THU", "Thursday"
    FRI = "FRI", "Friday"


class Room(SchoolOwnedModel):
    name = models.CharField(max_length=100)
    capacity = models.PositiveIntegerField(default=40)
    is_lab = models.BooleanField(default=False)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Period(SchoolOwnedModel):
    name = models.CharField(max_length=50)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_break = models.BooleanField(default=False)
    sequence = models.IntegerField(default=0)
    learning_stage = models.CharField(
        max_length=20,
        choices=LearningStage.choices,
        default=LearningStage.PRIMARY,
        help_text="School level this period schedule applies to"
    )
    period_group = models.CharField(
        max_length=50,
        default='default',
        help_text="Set name for this period schedule, e.g. Weekday or Weekend"
    )

    class Meta:
        ordering = ['learning_stage', 'period_group', 'sequence', 'start_time']
        unique_together = ('school', 'learning_stage', 'period_group', 'name')

    def __str__(self):
        return f"{self.name} ({self.start_time:%H:%M}-{self.end_time:%H:%M})"


class TimetableBatch(SchoolOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"

    academic_term = models.ForeignKey(AcademicTerm, on_delete=models.CASCADE, related_name='timetable_batches')
    learning_stage = models.CharField(
        max_length=20,
        choices=LearningStage.choices,
        default=LearningStage.PRIMARY,
        help_text="School level this timetable covers"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    generated_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('school', 'academic_term', 'learning_stage')
        ordering = ['-generated_at']

    def __str__(self):
        return f"{self.academic_term} - {self.get_learning_stage_display()} ({self.get_status_display()})"


class TimetableEntry(SchoolOwnedModel):
    batch = models.ForeignKey(TimetableBatch, on_delete=models.CASCADE, related_name='entries')
    day = models.CharField(max_length=3, choices=Day.choices)
    period = models.ForeignKey(Period, on_delete=models.CASCADE, related_name='entries')
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='timetable_entries')
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, null=True, blank=True, related_name='timetable_entries')
    assignment = models.ForeignKey(SubjectAssignment, on_delete=models.CASCADE, null=True, blank=True, related_name='timetable_entries')
    elective_group = models.ForeignKey(ElectiveGroup, on_delete=models.CASCADE, null=True, blank=True, related_name='timetable_entries')
    elective_group_subject = models.ForeignKey(ElectiveGroupSubject, on_delete=models.CASCADE, null=True, blank=True, related_name='elective_group_subject_entries')
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True)
    is_double = models.BooleanField(default=False)
    is_double_partner_of = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'batch', 'day', 'period', 'stream'], name='unique_stream_slot'),
            models.UniqueConstraint(fields=['school', 'batch', 'day', 'period', 'assignment'], name='unique_teacher_slot'),
        ]

    def save(self, *args, **kwargs):
        if self.stream_id:
            self.grade_id = self.stream.grade_id
        elif self.assignment_id and not self.grade_id:
            self.grade_id = self.assignment.grade_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.day} {self.period} - {self.display_subject} ({self.stream or self.grade})"

    @property
    def display_subject(self):
        if self.elective_group_subject:
            egs = self.elective_group_subject
            room = egs.double_room if self.is_double and egs.double_room else egs.room
            suffix = room.name if room else 'TBD'
            return f"{egs.subject.name}({suffix})"
        if self.elective_group:
            labels = []
            for subj in self.elective_group.subjects.select_related('subject', 'room', 'double_room'):
                room = subj.double_room if self.is_double and subj.double_room else subj.room
                suffix = room.name if room else 'TBD'
                labels.append(f"{subj.subject.name}({suffix})")
            return '/'.join(labels) if labels else self.elective_group.name
        if self.assignment:
            return self.assignment.subject.name
        return '-'

    @property
    def teacher_label(self):
        if self.elective_group_subject:
            t = self.elective_group_subject.teacher
            return f"{t.first_name} {t.last_name}" if t else '-'
        if self.elective_group:
            names = []
            for subj in self.elective_group.subjects.select_related('teacher'):
                names.append(f"{subj.teacher.first_name} {subj.teacher.last_name}")
            return ' / '.join(names) if names else '-'
        if self.assignment:
            return f"{self.assignment.teacher.first_name} {self.assignment.teacher.last_name}"
        return '-'

    @property
    def teacher(self):
        if self.elective_group_subject:
            return self.elective_group_subject.teacher
        if self.elective_group:
            return None
        return self.assignment.teacher if self.assignment else None

    def teacher_slot_entries(self):
        """Return all entries for the same teacher/day/period/batch across assignments."""
        if self.elective_group or not self.assignment:
            return TimetableEntry.objects.none()
        return TimetableEntry.objects.filter(
            school=self.school,
            batch=self.batch,
            day=self.day,
            period=self.period,
            assignment__teacher=self.assignment.teacher,
        ).exclude(pk=self.pk)


class TimetableWeights(SchoolOwnedModel):
    """Tunable penalty weights for the CP-SAT timetable generator."""
    teacher_gap_weight = models.PositiveIntegerField(default=10, help_text='Penalty for a teacher having free periods between two lessons on the same day.')
    same_subject_repetition_weight = models.PositiveIntegerField(default=20, help_text='Penalty for the same subject appearing more than once per day (excluding intentional double lessons).')
    even_spread_weight = models.PositiveIntegerField(default=15, help_text='Penalty for a subject clustering on the same days rather than spreading across the week.')

    class Meta:
        unique_together = ('school',)
        verbose_name_plural = 'Timetable weights'

    def __str__(self):
        return f'Weights for {self.school.name}'


class TeacherAvailability(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='unavailability')
    day = models.CharField(max_length=3, choices=Day.choices)
    period = models.ForeignKey(Period, on_delete=models.CASCADE)

    class Meta:
        unique_together = ('school', 'teacher', 'day', 'period')

    def __str__(self):
        return f"{self.teacher} - {self.day} {self.period} (unavailable)"


class SubjectConstraint(SchoolOwnedModel):
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    period = models.ForeignKey(Period, on_delete=models.CASCADE)

    class Meta:
        unique_together = ('school', 'stream', 'subject', 'period')

    def __str__(self):
        return f"{self.subject} for {self.stream} - {self.period} (avoid)"


# ----------------------------------------------------------------------
# 9. Attendance
# ----------------------------------------------------------------------
class Attendance(SchoolOwnedModel):
    class Status(models.TextChoices):
        PRESENT = "P", "Present"
        ABSENT = "A", "Absent"
        LATE = "L", "Late"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='attendance')
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE)
    date = models.DateField()
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.PRESENT)

    class Meta:
        unique_together = ('student', 'date')

    def __str__(self):
        return f"{self.student.first_name} - {self.date} ({self.get_status_display()})"

# ----------------------------------------------------------------------
# 8. School Branding
# ----------------------------------------------------------------------
class SchoolBranding(models.Model):
    class HeadDesignation(models.TextChoices):
        HEAD_OF_INSTITUTION = "HEAD_OF_INSTITUTION", "Head of Institution"
        PRINCIPAL = "PRINCIPAL", "Principal"

    school = models.OneToOneField(School, on_delete=models.CASCADE, related_name='branding')
    report_card_name = models.CharField(max_length=255, blank=True, null=True, help_text="Custom school name for report cards (e.g. ALL CAPS)")
    logo = models.ImageField(upload_to='logos/', null=True, blank=True)
    head_designation = models.CharField(max_length=20, choices=HeadDesignation.choices, default=HeadDesignation.HEAD_OF_INSTITUTION)
    head_name = models.CharField(max_length=255, blank=True, null=True, help_text="Name of the Head of Institution or Principal")
    head_signature = models.ImageField(upload_to='signatures/heads/', null=True, blank=True)
    school_stamp = models.ImageField(upload_to='stamps/', null=True, blank=True)

    def save(self, *args, **kwargs):
        for field in ('logo', 'head_signature', 'school_stamp'):
            optimized = optimize_image_upload(getattr(self, field))
            if optimized:
                setattr(self, field, optimized)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name_plural = "School Branding"

# ----------------------------------------------------------------------
# 10. Library Management
# ----------------------------------------------------------------------
class BookCategory(SchoolOwnedModel):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name_plural = "Book Categories"

class Book(SchoolOwnedModel):
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    isbn = models.CharField(max_length=20, blank=True, null=True)
    category = models.ForeignKey(BookCategory, on_delete=models.SET_NULL, null=True, related_name='books')
    total_copies = models.PositiveIntegerField(default=1)
    available_copies = models.PositiveIntegerField(default=1)
    location = models.CharField(max_length=100, blank=True, null=True) # Shelf number etc.

    def __str__(self):
        return f"{self.title} by {self.author}"

class Borrowing(SchoolOwnedModel):
    class Status(models.TextChoices):
        ISSUED = "ISSUED", "Issued"
        RETURNED = "RETURNED", "Returned"
        OVERDUE = "OVERDUE", "Overdue"

    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='borrowings')
    # Borrowers can be students or teachers. For simplicity, we can link to User or have two fields.
    # Linking to Student and TeacherProfile separately might be clearer for reporting.
    student = models.ForeignKey(Student, on_delete=models.CASCADE, null=True, blank=True, related_name='borrowed_books')
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, null=True, blank=True, related_name='borrowed_books')
    
    issue_date = models.DateField(auto_now_add=True)
    due_date = models.DateField()
    return_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ISSUED)

    def __str__(self):
        borrower = self.student if self.student else self.teacher
        return f"{self.book.title} issued to {borrower}"

# ----------------------------------------------------------------------
# 11. Financial Management
# ----------------------------------------------------------------------
class FeeCategory(SchoolOwnedModel):
    name = models.CharField(max_length=100) # e.g. Tuition, Lunch, Transport
    description = models.TextField(blank=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name_plural = "Fee Categories"

class FeeStructure(SchoolOwnedModel):
    category = models.ForeignKey(FeeCategory, on_delete=models.CASCADE, related_name='structures')
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, related_name='fee_structures')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    term = models.CharField(max_length=20) # e.g. Term 1, 2026
    
    def __str__(self):
        return f"{self.category.name} - {self.grade.name} ({self.term})"

class StudentFee(SchoolOwnedModel):
    class Status(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PARTIAL = "PARTIAL", "Partially Paid"
        PAID = "PAID", "Fully Paid"
        OVERPAID = "OVERPAID", "Overpaid"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='fees')
    fee_structure = models.ForeignKey(FeeStructure, on_delete=models.CASCADE)
    amount_due = models.DecimalField(max_digits=12, decimal_places=2)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNPAID)
    created_at = models.DateTimeField(auto_now_add=True)
    
    @property
    def balance(self):
        return self.amount_due - self.amount_paid

    def update_status(self):
        if self.amount_paid <= 0:
            self.status = self.Status.UNPAID
        elif self.amount_paid < self.amount_due:
            self.status = self.Status.PARTIAL
        elif self.amount_paid == self.amount_due:
            self.status = self.Status.PAID
        else:
            self.status = self.Status.OVERPAID
        self.save()

    def __str__(self):
        return f"{self.student.first_name} - {self.fee_structure.category.name} ({self.balance} bal)"

class Transaction(SchoolOwnedModel):
    class Method(models.TextChoices):
        CASH = "CASH", "Cash"
        MPESA = "MPESA", "M-Pesa"
        BANK = "BANK", "Bank Deposit"
        CHEQUE = "CHEQUE", "Cheque"

    student_fee = models.ForeignKey(StudentFee, on_delete=models.CASCADE, related_name='transactions')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    date = models.DateTimeField(auto_now_add=True)
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.CASH)
    reference = models.CharField(max_length=100, blank=True) # e.g. Mpesa Code

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new:
            # Lock the parent record to prevent race conditions
            # Note: Caller should use transaction.atomic()
            fee = StudentFee.objects.select_for_update().get(pk=self.student_fee_id)
            fee.amount_paid += self.amount
            fee.update_status()

    def __str__(self):
        return f"{self.student_fee.student.first_name} - {self.amount} via {self.method}"

class FeeReminder(SchoolOwnedModel):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        SENT = "SENT", "Sent"
        DELIVERED = "DELIVERED", "Delivered"
        FAILED = "FAILED", "Failed"

    student_fee = models.ForeignKey(StudentFee, on_delete=models.CASCADE, related_name='reminders')
    message = models.TextField()
    channel = models.CharField(max_length=20, default="SMS")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SENT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Reminder -> {self.student_fee.student} ({self.status})"

# ----------------------------------------------------------------------
# 12. Blogging System
# ----------------------------------------------------------------------
class BlogCategory(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True, db_index=True)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('portal:blog_category', kwargs={'slug': self.slug})

    class Meta:
        verbose_name_plural = "Blog Categories"

class BlogPost(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, db_index=True)
    category = models.ForeignKey(BlogCategory, on_delete=models.PROTECT, related_name='posts')
    content = models.TextField()
    summary = models.CharField(max_length=250, help_text="Short summary for SEO and cards")
    featured_image = models.ImageField(upload_to='blog_images/', null=True, blank=True, help_text="Image for social media previews and headers")
    
    is_breaking = models.BooleanField(default=False, db_index=True)
    status = models.CharField(
        max_length=10, 
        choices=Status.choices, 
        default=Status.DRAFT,
        db_index=True
    )
    
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'is_breaking', '-created_at']),
        ]

    def save(self, *args, **kwargs):
        optimized = optimize_image_upload(self.featured_image)
        if optimized:
            self.featured_image = optimized
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('portal:blog_detail', kwargs={'slug': self.slug})

# ----------------------------------------------------------------------
# 13. IndexNow Automation
# ----------------------------------------------------------------------
import threading
import requests
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

def ping_indexnow(url_list):
    """
    Sends a background POST request to IndexNow API.
    """
    data = {
        "host": "mwalimuease.com",
        "key": "2efa97311afa4f9c861406c7989e3408",
        "keyLocation": "https://mwalimuease.com/2efa97311afa4f9c861406c7989e3408.txt",
        "urlList": url_list
    }
    try:
        # We use a short timeout to not hang the process
        response = requests.post(
            "https://api.indexnow.org/IndexNow",
            json=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=10
        )
        # Log success/failure if needed (optional)
        print(f"IndexNow Ping Status: {response.status_code}")
    except Exception as e:
        print(f"IndexNow Ping Failed: {e}")

@receiver(post_save, sender=BlogPost)
def blog_post_saved(sender, instance, created, **kwargs):
    """Notify IndexNow when a blog post is published or updated."""
    if instance.status == BlogPost.Status.PUBLISHED:
        # Build absolute URL
        site_url = f"https://mwalimuease.com{instance.get_absolute_url()}"
        # Run in background thread to avoid blocking the admin save
        threading.Thread(target=ping_indexnow, args=([site_url],)).start()

# ----------------------------------------------------------------------
# 14. Upgrade Requests
# ----------------------------------------------------------------------
class UpgradeRequest(SchoolOwnedModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='upgrade_requests')
    full_name = models.CharField(max_length=255)
    personal_email = models.EmailField()
    personal_phone = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Upgrade Request: {self.full_name} ({self.school.code})"


# ----------------------------------------------------------------------
# 16. Support Staff Management
# ----------------------------------------------------------------------
class SupportStaffProfile(SchoolOwnedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='support_staff_profile')
    full_name = models.CharField(max_length=255)
    role = models.CharField(max_length=100, help_text="e.g., Security, Nurse, Accountant, Secretary")
    phone_number = models.CharField(max_length=20, validators=[RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")])
    must_change_password = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.full_name} - {self.role}"

    class Meta:
        verbose_name_plural = "Support Staff Profiles"


class Announcement(SchoolOwnedModel):
    title = models.CharField(max_length=255)
    content = models.TextField()
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_announcements')
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)
    priority = models.CharField(max_length=20, choices=[('LOW', 'Low'), ('MEDIUM', 'Medium'), ('HIGH', 'High')], default='MEDIUM')

    def __str__(self):
        return self.title

    class Meta:
        ordering = ['-created_at']


class StaffMessage(SchoolOwnedModel):
    class MessageType(models.TextChoices):
        ADMIN_TO_STAFF = "ADMIN_TO_STAFF", "Admin to Staff"
        STAFF_TO_ADMIN = "STAFF_TO_ADMIN", "Staff to Admin"

    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_messages')
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='received_messages')
    support_staff = models.ForeignKey(SupportStaffProfile, on_delete=models.CASCADE, related_name='messages', null=True, blank=True)
    message_type = models.CharField(max_length=20, choices=MessageType.choices)
    subject = models.CharField(max_length=255)
    content = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.sender.username} -> {self.recipient.username}: {self.subject}"

    class Meta:
        ordering = ['-created_at']


# ----------------------------------------------------------------------
# 18. Affiliate / Referral Program
# ----------------------------------------------------------------------
class Referral(models.Model):
    referrer = models.ForeignKey(User, on_delete=models.CASCADE, related_name='referrals_made')
    referred_school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='referrals_received', null=True, blank=True)
    school_name_at_signup = models.CharField(max_length=255, blank=True, help_text="Name provided for the referred school before it is fully created")
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    has_paid = models.BooleanField(default=False)
    commission_earned = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        school = self.referred_school.name if self.referred_school else self.school_name_at_signup or "Unknown"
        return f"{self.referrer.username} -> {school}"

    def credit_commission(self):
        if not self.has_paid:
            return
        commission = (self.amount_paid * Decimal('0.10')).quantize(Decimal('0.01'))
        if commission != self.commission_earned:
            diff = commission - self.commission_earned
            self.commission_earned = commission
            self.referrer.affiliate_balance += diff
            self.referrer.save(update_fields=['affiliate_balance'])
            self.save(update_fields=['commission_earned'])


class ActivityLog(models.Model):
    """Audit trail of mutating actions performed by members of a school."""
    class Category(models.TextChoices):
        CREATE = 'CREATE', 'Create'
        UPDATE = 'UPDATE', 'Update'
        DELETE = 'DELETE', 'Delete'
        OTHER = 'OTHER', 'Other'

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='activity_logs')
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='activity_logs')
    actor_name = models.CharField(max_length=255, blank=True, help_text="Snapshot of the actor's name/role so the log survives user deletion")
    action = models.CharField(max_length=255)
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.OTHER, db_index=True)
    method = models.CharField(max_length=10, blank=True)
    path = models.CharField(max_length=500, blank=True)
    details = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.actor_name or self.user}: {self.action}"


# ----------------------------------------------------------------------
# 17. Teacher Swap - Isolated Public Models
# ----------------------------------------------------------------------
# MOVED TO swap/models.py

# ----------------------------------------------------------------------
# 18. School Newsletter
# ----------------------------------------------------------------------
class Newsletter(SchoolOwnedModel):
    class Audience(models.TextChoices):
        ALL = 'ALL', 'Everyone'
        TEACHERS = 'TEACHERS', 'Teachers'
        PARENTS = 'PARENTS', 'Parents'
        STUDENTS = 'STUDENTS', 'Students'

    title = models.CharField(max_length=255)
    content = models.TextField()
    target_audience = models.CharField(max_length=20, choices=Audience.choices, default=Audience.ALL)
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


# ----------------------------------------------------------------------
# 19. School Calendar Events
# ----------------------------------------------------------------------
class SchoolEvent(SchoolOwnedModel):
    """Calendar events: holidays, exams, sports days, closures, etc."""
    class EventType(models.TextChoices):
        HOLIDAY = 'HOLIDAY', 'Holiday'
        ACADEMIC = 'ACADEMIC', 'Academic'
        EXAM = 'EXAM', 'Exam'
        SPORTS = 'SPORTS', 'Sports'
        CULTURAL = 'CULTURAL', 'Cultural'
        MEETING = 'MEETING', 'Meeting'
        TRIP = 'TRIP', 'Trip'
        CLOSURE = 'CLOSURE', 'Closure'
        PARENT_DAY = 'PARENT_DAY', 'Parent Day'
        GRADUATION = 'GRADUATION', 'Graduation'
        OTHER = 'OTHER', 'Other'

    title = models.CharField(max_length=150)
    event_type = models.CharField(max_length=20, choices=EventType.choices, default=EventType.OTHER)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, help_text="Leave blank for single-day events")
    description = models.TextField(blank=True)
    academic_term = models.ForeignKey(AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='events')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start_date', 'title']
        indexes = [
            models.Index(fields=['school', 'start_date']),
        ]

    def __str__(self):
        return f"{self.title} ({self.start_date})"

    @property
    def effective_end_date(self):
        return self.end_date or self.start_date

    def occurs_on(self, day):
        return self.start_date <= day <= self.effective_end_date


# ----------------------------------------------------------------------
# 20. Student Clearance Workflow
# ----------------------------------------------------------------------
class Department(SchoolOwnedModel):
    """A sign-off unit in the student clearance workflow.

    ACADEMIC departments (Languages, Sciences, ...) attach to a clearance
    session when the student takes one of the mapped ``subjects``.
    OPERATIONAL departments (Library, Finance, Kitchen, Farm, ...) map to a
    ``role_key`` checkpoint handled by support staff or designated teachers.
    """
    class DeptType(models.TextChoices):
        ACADEMIC = 'ACADEMIC', 'Academic Department'
        OPERATIONAL = 'OPERATIONAL', 'Operational / Role-Based'

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20)
    dept_type = models.CharField(max_length=15, choices=DeptType.choices, default=DeptType.ACADEMIC)
    is_active = models.BooleanField(default=True)
    is_conditional = models.BooleanField(
        default=False,
        help_text="Only attach to a clearance when triggered (e.g. Farm/Agriculture needs a linked subject enrolment)."
    )
    role_key = models.CharField(
        max_length=20, blank=True, default='',
        help_text="For operational departments: the RoleClearance role this department maps to."
    )
    head_of_department = models.ForeignKey(
        'TeacherProfile', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='headed_departments'
    )
    subjects = models.ManyToManyField(
        'Subject', blank=True, related_name='clearance_departments',
        help_text="Subjects that link a student to this department for clearance."
    )

    class Meta:
        unique_together = ('school', 'code')
        ordering = ['dept_type', 'name']

    def __str__(self):
        return self.name


class ClearanceSession(SchoolOwnedModel):
    """One clearance process for a student (graduation, transfer, etc.)."""
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    class Reason(models.TextChoices):
        GRADUATING = 'GRADUATING', 'Graduating'
        TRANSFERRING = 'TRANSFERRING', 'Transferring'
        END_OF_YEAR = 'END_OF_YEAR', 'End of Year'
        OTHER = 'OTHER', 'Other'

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='clearance_sessions')
    academic_year = models.IntegerField(default=2026)
    term = models.CharField(max_length=30, blank=True, default='')
    reason = models.CharField(max_length=20, choices=Reason.choices, default=Reason.GRADUATING)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING)
    initiated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='initiated_clearances'
    )
    initiated_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Soft delete — sessions tied to financial flags or completed sign-offs are never hard-deleted.
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='deleted_clearances'
    )

    class Meta:
        ordering = ['-initiated_at']

    def __str__(self):
        return f"Clearance: {self.student} ({self.get_status_display()})"

    def all_items(self):
        """Every checkpoint (departmental + role) as a single ordered list."""
        items = list(self.departmental_items.select_related('department', 'cleared_by'))
        items += list(self.role_items.select_related('cleared_by'))
        return items

    def progress(self):
        """(cleared, flagged, pending, total) counts across all checkpoints."""
        cleared = flagged = pending = 0
        for item in self.all_items():
            if item.status == item.Status.CLEARED:
                cleared += 1
            elif item.status == item.Status.FLAGGED:
                flagged += 1
            else:
                pending += 1
        total = cleared + flagged + pending
        return cleared, flagged, pending, total

    def refresh_status(self, save=True):
        """Recompute overall status from checkpoint states."""
        if self.status == self.Status.REJECTED:
            return
        cleared, flagged, pending, total = self.progress()
        if total == 0 or (pending == total and flagged == 0):
            self.status = self.Status.PENDING
            self.completed_at = None
        elif cleared == total:
            self.status = self.Status.APPROVED
            if not self.completed_at:
                self.completed_at = timezone.now()
        else:
            self.status = self.Status.IN_PROGRESS
            self.completed_at = None
        if save:
            self.save(update_fields=['status', 'completed_at'])

    @property
    def can_delete(self):
        """Active sessions with financial flags/sign-offs or approval are locked.
        An auto-cleared finance check (no human action, no liability) does not
        count as a tied financial record."""
        if self.status == self.Status.APPROVED:
            return False
        finance_flagged = self.role_items.filter(
            role=RoleClearance.Role.FINANCE, status=RoleClearance.Status.FLAGGED
        ).exists()
        finance_signed = self.role_items.filter(
            role=RoleClearance.Role.FINANCE, cleared_by__isnull=False
        ).exists()
        return not (finance_flagged or finance_signed)


class ClearanceItemBase(models.Model):
    """Shared fields for a single sign-off checkpoint."""
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        CLEARED = 'CLEARED', 'Cleared'
        FLAGGED = 'FLAGGED', 'Flagged'

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    cleared_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    cleared_by_name = models.CharField(
        max_length=255, blank=True,
        help_text="Snapshot of the sign-off officer's name so certificates survive user deletion."
    )
    remarks = models.TextField(blank=True)
    cleared_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class DepartmentalClearance(ClearanceItemBase, SchoolOwnedModel):
    """Checkpoint tied to an academic/operational Department."""
    session = models.ForeignKey(ClearanceSession, on_delete=models.CASCADE, related_name='departmental_items')
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='clearance_items')

    class Meta:
        unique_together = ('session', 'department')

    def __str__(self):
        return f"{self.session.student.admission_number} - {self.department.name} ({self.get_status_display()})"


class RoleClearance(ClearanceItemBase, SchoolOwnedModel):
    """Checkpoint tied to a non-subject staff role (Librarian, Finance, etc.)."""
    class Role(models.TextChoices):
        CLASS_TEACHER = 'CLASS_TEACHER', 'Class Teacher'
        LIBRARIAN = 'LIBRARIAN', 'Librarian'
        FINANCE = 'FINANCE', 'Finance Officer'
        KITCHEN = 'KITCHEN', 'Kitchen Supervisor'
        FARM = 'FARM', 'Farm Manager'
        BOARDING = 'BOARDING', 'Boarding / Hostel'
        GAMES = 'GAMES', 'Games & Sports'

    session = models.ForeignKey(ClearanceSession, on_delete=models.CASCADE, related_name='role_items')
    role = models.CharField(max_length=20, choices=Role.choices)

    class Meta:
        unique_together = ('session', 'role')

    def __str__(self):
        return f"{self.session.student.admission_number} - {self.get_role_display()} ({self.get_status_display()})"


class ClearanceAuditLog(SchoolOwnedModel):
    """Per-session audit trail: every sign-off toggle, override and lifecycle event."""
    session = models.ForeignKey(ClearanceSession, on_delete=models.CASCADE, related_name='clearance_audit_logs')
    item_label = models.CharField(max_length=255, blank=True, help_text="Checkpoint affected, e.g. 'Department: Sciences'")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='clearance_audit_logs')
    actor_name = models.CharField(max_length=255, blank=True)
    action = models.CharField(max_length=120)
    remarks = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.actor_name or self.user}: {self.action}"


class Notification(SchoolOwnedModel):
    """Lightweight event notification shown in the staff bell/topbar."""

    class Kind(models.TextChoices):
        GENERIC = 'GENERIC', 'General'
        ASSESSMENT = 'ASSESSMENT', 'Assessment'
        ASSESSMENT_DEADLINE = 'ASSESSMENT_DEADLINE', 'Assessment Deadline'
        CLEARANCE = 'CLEARANCE', 'Student Clearance'
        EVENT = 'EVENT', 'Calendar Event'
        TIMETABLE = 'TIMETABLE', 'Timetable'
        ELECTION = 'ELECTION', 'Election'

    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='notifications_triggered',
        help_text="Who triggered the event (blank = system).",
    )
    kind = models.CharField(max_length=30, choices=Kind.choices, default=Kind.GENERIC)
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    link = models.CharField(max_length=255, blank=True, help_text="Local URL opened when the notification is clicked.")
    dedupe_key = models.CharField(
        max_length=200, blank=True, db_index=True,
        help_text="Idempotency key — prevents duplicate notifications from repeated triggers.",
    )
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['school', 'recipient', 'dedupe_key'],
                condition=~models.Q(dedupe_key=''),
                name='uniq_notification_dedupe',
            ),
        ]

    def __str__(self):
        return f"[{self.kind}] {self.title} -> {self.recipient}"


# ----------------------------------------------------------------------
# Mobile (offline-first Expo app) API
# ----------------------------------------------------------------------
class MobileAuthToken(models.Model):
    """Bearer token for the mobile app. Only a SHA-256 digest is stored."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mobile_tokens')
    key_hash = models.CharField(max_length=64, unique=True, db_index=True)
    device_name = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def hash_key(raw_key):
        import hashlib
        return hashlib.sha256(raw_key.encode()).hexdigest()

    @classmethod
    def issue(cls, user, device_name=''):
        import secrets
        raw_key = secrets.token_urlsafe(32)
        cls.objects.create(user=user, key_hash=cls.hash_key(raw_key), device_name=device_name[:100])
        return raw_key

    def __str__(self):
        return f"Mobile token for {self.user.username} ({self.device_name or 'device'})"


class MobileSyncOp(SchoolOwnedModel):
    """Client-generated operation IDs already applied, so offline retries are idempotent."""
    op_id = models.CharField(max_length=64)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    op_type = models.CharField(max_length=30)
    result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'op_id'], name='uniq_mobile_sync_op'),
        ]

    def __str__(self):
        return f"{self.op_type} {self.op_id}"
