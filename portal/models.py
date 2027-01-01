import random
import re
import string
import os
from decimal import Decimal
from django.conf import settings
from django.db import models
from django.urls import reverse
from django.db.models.functions import Lower
from django.contrib.auth.models import AbstractUser
from django.contrib.auth.hashers import check_password, make_password
from django.utils.text import slugify
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.utils import timezone
from datetime import timedelta
from .image_utils import optimize_avatar_upload, optimize_image_upload
from .blog_images import sanitize_blog_images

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
    website = models.URLField(blank=True, default='',
                              help_text="School website shown on official documents")
    contact_email = models.EmailField(blank=True, default='', help_text="Public school email shown on official documents")
    county = models.CharField(max_length=100, blank=True, default='')
    sub_county = models.CharField(max_length=100, blank=True, default='')
    registration_code = models.CharField(
        max_length=50, blank=True, default='',
        help_text="Ministry of Education registration / institution code printed on official documents")
    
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
# 2.5 Administrator roles & corner-ribbon styles (upgrade blueprint §5)
# ----------------------------------------------------------------------
class AdminRole(models.TextChoices):
    """Administrative posts a staff member can hold. Holders get an
    Administrator login plus a corner role ribbon on their profile photo."""
    HEAD = 'HEAD', 'Head of Institution'
    DEPUTY_HEAD = 'DEPUTY_HEAD', 'Deputy Head of Institution'
    PRINCIPAL = 'PRINCIPAL', 'Principal'
    DP_ACADEMICS = 'DP_ACADEMICS', 'Deputy Principal Academics'
    DP_ADMIN = 'DP_ADMIN', 'Deputy Principal Administration'
    DIRECTOR_STUDIES = 'DIRECTOR_STUDIES', 'Director of Studies'
    DEAN_STUDIES = 'DEAN_STUDIES', 'Dean of Studies'
    SYSTEM_ADMIN = 'SYSTEM_ADMIN', 'System Administrator'


# Default ribbon text + colour per role (schools can override in Branding).
ADMIN_ROLE_RIBBON_DEFAULTS = {
    AdminRole.HEAD: ('HEAD', '#7c3aed'),
    AdminRole.DEPUTY_HEAD: ('DEPUTY HEAD', '#4f46e5'),
    AdminRole.PRINCIPAL: ('PRINCIPAL', '#2563eb'),
    AdminRole.DP_ACADEMICS: ('DP ACADEMICS', '#0d9488'),
    AdminRole.DP_ADMIN: ('DP ADMIN', '#14b8a6'),
    AdminRole.DIRECTOR_STUDIES: ('DIR. STUDIES', '#16a34a'),
    AdminRole.DEAN_STUDIES: ('DEAN STUDIES', '#d97706'),
    AdminRole.SYSTEM_ADMIN: ('SYS ADMIN', '#475569'),
}

# Indicative staff-directory display order from the blueprint.
ADMIN_ROLE_ORDER = list(ADMIN_ROLE_RIBBON_DEFAULTS.keys())


class OpsRole(models.TextChoices):
    """Operational roles a SUPPORT_STAFF member can be assigned. Each maps to a
    dedicated dashboard + capability set (see staffops.permissions)."""
    SECRETARY = 'SECRETARY', 'Secretary'
    BURSAR = 'BURSAR', 'Bursar'
    WATCHMAN = 'WATCHMAN', 'Watchman / Security Officer'
    STOREKEEPER = 'STOREKEEPER', 'Storekeeper'
    LIBRARIAN = 'LIBRARIAN', 'Librarian'
    COOK = 'COOK', 'Cook / Kitchen Staff'
    NURSE = 'NURSE', 'Nurse / School Clinic'
    FARM_MANAGER = 'FARM_MANAGER', 'Farm Manager'


# Roles that may have multiple holders vs. single-designated.
OPS_SINGLE_ROLES = (OpsRole.SECRETARY,)


class RoleRibbonStyle(SchoolOwnedModel):
    """Per-school override of an admin role's ribbon label/colour
    (School Settings > Branding)."""
    role = models.CharField(max_length=20, choices=AdminRole.choices)
    short_label = models.CharField(max_length=20)
    colour = models.CharField(max_length=9, default='#4f46e5')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'role'], name='unique_ribbon_style_per_school'),
        ]

    def __str__(self):
        return f'{self.school.code} {self.role} → {self.short_label}'


def role_ribbon_styles(school):
    """role_key -> {'label', 'colour', 'name'} merging defaults + school overrides.
    The merged map is cached on the school instance to avoid per-row queries."""
    if school is not None and hasattr(school, '_ribbon_styles'):
        return school._ribbon_styles
    styles = {
        key: {'label': label, 'colour': colour, 'name': AdminRole(key).label}
        for key, (label, colour) in ADMIN_ROLE_RIBBON_DEFAULTS.items()
    }
    if school:
        for row in RoleRibbonStyle.objects.filter(school=school):
            if row.role in styles:
                styles[row.role]['label'] = row.short_label
                styles[row.role]['colour'] = row.colour
        school._ribbon_styles = styles
    return styles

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
    is_active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(null=True, blank=True)


    def archive(self):
        if self.is_active:
            self.is_active = False
            self.archived_at = timezone.now()
            self.save(update_fields=['is_active', 'archived_at'])

    def restore(self):
        if not self.is_active:
            self.is_active = True
            self.archived_at = None
            self.save(update_fields=['is_active', 'archived_at'])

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
    is_active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(null=True, blank=True)


    def archive(self):
        if self.is_active:
            self.is_active = False
            self.archived_at = timezone.now()
            self.save(update_fields=['is_active', 'archived_at'])

    def restore(self):
        if not self.is_active:
            self.is_active = True
            self.archived_at = None
            self.save(update_fields=['is_active', 'archived_at'])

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
    guardian_phone = models.CharField(
        max_length=20, blank=True, default='',
        validators=[RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")],
        help_text="Optional parent/guardian phone — used for SMS/WhatsApp results alerts",
    )
    date_of_birth = models.DateField(null=True, blank=True)
    
    grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    pathway = models.ForeignKey(Pathway, on_delete=models.SET_NULL, null=True, blank=True) # Required for Grade 10, 11, 12
    track = models.ForeignKey('Track', on_delete=models.SET_NULL, null=True, blank=True, related_name='students')
    subject_combination = models.CharField(max_length=50, blank=True, null=True) # e.g. "AS1021" — determines the track
    
    # Life-cycle and Safeguards
    is_alumni = models.BooleanField(default=False)
    is_removed = models.BooleanField(default=False, help_text="Removed from the active register; can be restored")
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True, related_name='students_removed')
    removal_reason = models.CharField(max_length=255, blank=True, default='')
    restored_at = models.DateTimeField(null=True, blank=True)
    restored_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True, related_name='students_restored')
    boarding_house = models.ForeignKey('BoardingHouse', on_delete=models.SET_NULL, null=True, blank=True, related_name='students')
    graduation_year = models.IntegerField(null=True, blank=True)
    
    previous_grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='promoted_from')
    previous_stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True, related_name='promoted_from')
    previous_is_alumni = models.BooleanField(default=False)
    upi = models.CharField(max_length=50, blank=True, default='',
                           help_text="Unique Personal Identifier — required on KJSEA leaving certificates")
    promoted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Stamped when the promotion wizard moves this learner — marks them revertable even when they had no grade/stream before.")

    class Way(models.TextChoices):
        ONE_WAY = "ONE_WAY", "One way"
        TWO_WAY = "TWO_WAY", "Two way"

    transport_route = models.ForeignKey(
        'TransportRoute', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='riders',
        help_text="Bus route used for transport fee invoicing",
    )
    transport_way = models.CharField(
        max_length=10, choices=Way.choices, default=Way.TWO_WAY,
    )

    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'admission_number'], name='unique_adm_per_school')
        ]
    photo = models.ImageField(upload_to='student_photos/', null=True, blank=True)

    # Assessment Portal learner sign-in: admission number + PIN (hashed).
    exam_pin_hash = models.CharField(max_length=128, blank=True, help_text="Hashed PIN for the learner assessment portal")
    exam_pin_issued_at = models.DateTimeField(null=True, blank=True)

    def set_exam_pin(self, pin):
        self.exam_pin_hash = make_password(str(pin))
        self.exam_pin_issued_at = timezone.now()

    def check_exam_pin(self, pin):
        return bool(self.exam_pin_hash) and check_password(str(pin), self.exam_pin_hash)

    def save(self, *args, **kwargs):
        optimized = optimize_image_upload(self.photo)
        if optimized:
            self.photo = optimized
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"

    def clean(self):
        super().clean()
        if self.stream_id and self.grade_id:
            if self.stream and self.stream.grade_id != self.grade_id:
                raise models.ValidationError({
                    'stream': 'Selected stream belongs to a different grade.'
                })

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

    # Administrative post (upgrade blueprint §5) — blank = plain Teacher.
    admin_role = models.CharField(max_length=20, choices=AdminRole.choices, blank=True, default='')
    extra_duties = models.JSONField(default=list, blank=True,
                                    help_text='Optional extra role keys held alongside the primary role')
    photo = models.ImageField(upload_to='staff_photos/', null=True, blank=True)
    phone = models.CharField(max_length=20, blank=True, default='')

    signature = models.ImageField(upload_to='signatures/', null=True, blank=True)

    @property
    def initials(self):
        return f'{self.first_name[:1]}{self.last_name[:1]}'.upper() or '?'

    @property
    def role_title(self):
        """Full role title shown under the name."""
        if self.admin_role:
            if self.admin_role in AdminRole.values:
                return AdminRole(self.admin_role).label
            # Unknown/legacy post key — badge as Administrator, never raise.
            return 'Administrator'
        if self.user_id and self.user.role == User.Role.ADMIN:
            # Pre-AdminRole admin logins hold no post but are still admins.
            return 'Administrator'
        return 'Teacher'

    @property
    def extra_duty_titles(self):
        return [AdminRole(r).label for r in (self.extra_duties or []) if r in AdminRole.values]

    @property
    def ribbon(self):
        """Corner-ribbon style for the profile photo, or None for plain teachers."""
        if self.admin_role:
            style = role_ribbon_styles(self.school).get(self.admin_role)
            if style:
                return style
            label = self.admin_role.replace('_', ' ').upper()[:20]
            return {'label': label, 'colour': '#4f46e5',
                    'name': label, 'title': label}
        if self.user_id and self.user.role == User.Role.ADMIN:
            return {'label': 'ADMIN', 'colour': '#4f46e5',
                    'name': 'Administrator', 'title': 'Administrator'}
        return None

    def save(self, *args, **kwargs):
        self.first_name = self.first_name.strip()
        self.last_name = self.last_name.strip()
        optimized_sig = optimize_image_upload(self.signature)
        if optimized_sig:
            self.signature = optimized_sig
        optimized_photo = optimize_avatar_upload(self.photo)
        if optimized_photo:
            self.photo = optimized_photo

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
    max_per_day = models.PositiveSmallIntegerField(
        default=2,
        help_text="Maximum lessons of this subject per day for the class (1/2/3)",
    )

    class DoubleMode(models.TextChoices):
        NOT_ALLOWED = "NOT_ALLOWED", "Not allowed"
        ALLOWED = "ALLOWED", "Allowed"
        REQUIRED = "REQUIRED", "Required"

    double_mode = models.CharField(
        max_length=12, choices=DoubleMode.choices, default=DoubleMode.ALLOWED,
        help_text="Whether double lessons are not allowed, allowed, or required",
    )
    spread_across_week = models.BooleanField(
        default=True,
        help_text="Soft rule: spread this subject's lessons across the week",
    )
    allow_parallel = models.BooleanField(
        default=True,
        help_text="Allow this subject to run in several classes at the same time",
    )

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
        if self.double_mode == self.DoubleMode.NOT_ALLOWED and self.double_lessons_per_week:
            from django.core.exceptions import ValidationError
            raise ValidationError({
                'double_lessons_per_week': 'Double lessons are not allowed for this subject.',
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
    class Kind(models.TextChoices):
        LESSON = "LESSON", "Lesson"
        BREAK = "BREAK", "Break"
        ASSEMBLY = "ASSEMBLY", "Assembly"
        ACTIVITY = "ACTIVITY", "Activity"

    name = models.CharField(max_length=50)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_break = models.BooleanField(default=False)
    kind = models.CharField(
        max_length=10, choices=Kind.choices, default=Kind.LESSON,
        help_text="LESSON periods are timetable slots; BREAK/ASSEMBLY/ACTIVITY bands are printed but never scheduled",
    )
    period_no = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Lesson number printed in the timetable header (1-9); blank for breaks/assembly/activity bands",
    )
    double_pair = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Pair number grouping adjacent lessons (e.g. 1 for periods 1+2) so double lessons never straddle a break",
    )
    locked = models.BooleanField(
        default=False,
        help_text="Set when a timetable version covering this grid is published; unlock needs an admin",
    )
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

    def save(self, *args, **kwargs):
        # Keep kind and the legacy is_break flag in sync, in both directions:
        # callers that still pass is_break=True get kind=BREAK, and callers
        # that set a non-lesson kind get is_break=True.
        if self.is_break and self.kind == self.Kind.LESSON:
            self.kind = self.Kind.BREAK
        self.is_break = self.kind != self.Kind.LESSON
        if self.kind != self.Kind.LESSON:
            self.period_no = None
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['learning_stage', 'period_group', 'sequence', 'start_time']
        unique_together = ('school', 'learning_stage', 'period_group', 'name')

    def __str__(self):
        return f"{self.name} ({self.start_time:%H:%M}-{self.end_time:%H:%M})"


class TimetableBatch(SchoolOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        ARCHIVED = "ARCHIVED", "Archived"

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
    published_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='published_timetables',
    )
    score = models.FloatField(
        null=True, blank=True,
        help_text="Soft-rule score recorded when the draft was generated (higher is better)",
    )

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
    locked = models.BooleanField(
        default=False,
        help_text="Locked lessons stay fixed when the timetable is regenerated or edited",
    )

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


class AvailabilityState(models.TextChoices):
    """Three-state availability used by the selection-mode grid."""
    AVAILABLE = "A", "Available"
    CONDITIONAL = "C", "Conditional"
    NOT_AVAILABLE = "N", "Not available"


class TeacherAvailability(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='unavailability')
    day = models.CharField(max_length=3, choices=Day.choices)
    period = models.ForeignKey(Period, on_delete=models.CASCADE)
    state = models.CharField(
        max_length=1, choices=AvailabilityState.choices,
        default=AvailabilityState.NOT_AVAILABLE,
        help_text="N = hard block, C = soft preference the solver tries to avoid, A = neutral",
    )

    class Meta:
        unique_together = ('school', 'teacher', 'day', 'period')

    def __str__(self):
        return f"{self.teacher} - {self.day} {self.period} ({self.get_state_display()})"


class Availability(SchoolOwnedModel):
    """Generic 3-state availability cell for the selection-mode grid.

    One component serves teachers, streams (class availability) and subjects
    (allowed periods). ``stream`` is also set on SUBJECT rows so a subject can
    be restricted per class.
    """
    class EntityType(models.TextChoices):
        TEACHER = "TEACHER", "Teacher"
        STREAM = "STREAM", "Class / Stream"
        SUBJECT = "SUBJECT", "Subject"

    entity_type = models.CharField(max_length=10, choices=EntityType.choices)
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, null=True, blank=True)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE, null=True, blank=True)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, null=True, blank=True)
    day = models.CharField(max_length=3, choices=Day.choices)
    period = models.ForeignKey(Period, on_delete=models.CASCADE)
    state = models.CharField(
        max_length=1, choices=AvailabilityState.choices,
        default=AvailabilityState.AVAILABLE,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['school', 'entity_type', 'teacher', 'stream', 'subject', 'day', 'period'],
                name='unique_availability_cell',
            ),
        ]

    def __str__(self):
        target = self.teacher or self.stream or self.subject
        return f"{target} - {self.day} {self.period} ({self.get_state_display()})"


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
    timetabler_name = models.CharField(max_length=255, blank=True, null=True, help_text="Name signed on generated timetables")
    timetabler_signature = models.ImageField(upload_to='signatures/timetabler/', null=True, blank=True)

    def save(self, *args, **kwargs):
        for field in ('logo', 'head_signature', 'school_stamp', 'timetabler_signature'):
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
    parent = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='subcategories',
    )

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
    price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Replacement price — overdue fines are capped at this amount",
    )

    def __str__(self):
        return f"{self.title} by {self.author}"

class BorrowPolicy(SchoolOwnedModel):
    """Borrowing rule resolved at issue time. Most specific rule wins:
    borrower type + grade category, then borrower type only, then the
    system default (3 books / 14 days / KES 10 per day)."""
    class BorrowerType(models.TextChoices):
        STUDENT = "STUDENT", "Student"
        TEACHER = "TEACHER", "Teacher"
        STAFF = "STAFF", "Support Staff"

    borrower_type = models.CharField(max_length=10, choices=BorrowerType.choices)
    grade_category = models.ForeignKey(
        GradeCategory, on_delete=models.CASCADE, null=True, blank=True,
        help_text="Leave empty to apply to all grades for this borrower type",
    )
    max_books = models.PositiveSmallIntegerField(default=3)
    loan_days = models.PositiveSmallIntegerField(default=14)
    daily_fine = models.DecimalField(max_digits=8, decimal_places=2, default=10)
    grace_days = models.PositiveSmallIntegerField(
        default=0, help_text="Overdue days forgiven before fines accrue",
    )
    renewals_allowed = models.PositiveSmallIntegerField(default=1)
    hold_expiry_days = models.PositiveSmallIntegerField(
        default=3, help_text="Days a ready hold is kept before it expires",
    )
    max_fine = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Cap for a single fine; blank caps at the book's price",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['borrower_type', 'grade_category__name']

    # System fallback when no rule matches (blueprint defaults).
    DEFAULT_MAX_BOOKS = 3
    DEFAULT_LOAN_DAYS = 14
    DEFAULT_DAILY_FINE = 10

    def __str__(self):
        scope = self.grade_category.name if self.grade_category else "All grades"
        return f"{self.get_borrower_type_display()} — {scope} ({self.max_books} books / {self.loan_days}d)"

    @classmethod
    def default_policy(cls):
        """Fallback used when no configured rule matches."""
        return cls(
            borrower_type=cls.BorrowerType.STUDENT,
            max_books=cls.DEFAULT_MAX_BOOKS,
            loan_days=cls.DEFAULT_LOAN_DAYS,
            daily_fine=cls.DEFAULT_DAILY_FINE,
        )

    @classmethod
    def resolve(cls, school, borrower_type, grade_category=None):
        """Most specific rule wins: type+grade, then type, then default."""
        qs = cls.objects.filter(school=school, borrower_type=borrower_type, is_active=True)
        if grade_category is not None:
            specific = qs.filter(grade_category=grade_category).first()
            if specific:
                return specific
        general = qs.filter(grade_category__isnull=True).first()
        return general or cls.default_policy()

    @classmethod
    def for_student(cls, school, student):
        grade_category = getattr(getattr(student, 'grade', None), 'category', None)
        return cls.resolve(school, cls.BorrowerType.STUDENT, grade_category)

    @classmethod
    def seed_defaults(cls, school):
        """Create the blueprint's starter rules on first use (idempotent)."""
        defaults = [
            # (borrower_type, grade_category code or None, max_books, loan_days, daily_fine)
            (cls.BorrowerType.STUDENT, None, 3, 14, 10),
            (cls.BorrowerType.STUDENT, 'KINDERGARTEN', 1, 7, 0),
            (cls.BorrowerType.STUDENT, 'JSS', 4, 14, 10),
            (cls.BorrowerType.TEACHER, None, 5, 30, 0),
            (cls.BorrowerType.STAFF, None, 5, 30, 0),
        ]
        created = 0
        for borrower_type, cat_code, max_books, loan_days, fine in defaults:
            category = GradeCategory.objects.filter(code=cat_code).first() if cat_code else None
            _, was_created = cls.objects.get_or_create(
                school=school, borrower_type=borrower_type, grade_category=category,
                defaults={
                    'max_books': max_books, 'loan_days': loan_days,
                    'daily_fine': fine,
                },
            )
            created += int(was_created)
        return created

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
    renewals_used = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        borrower = self.student if self.student else self.teacher
        return f"{self.book.title} issued to {borrower}"

    @property
    def borrower(self):
        return self.student or self.teacher

    @property
    def borrower_type(self):
        return BorrowPolicy.BorrowerType.STUDENT if self.student_id else BorrowPolicy.BorrowerType.TEACHER

    def policy(self):
        """Resolve the borrowing rule that applies to this loan."""
        if self.student_id:
            return BorrowPolicy.for_student(self.school, self.student)
        return BorrowPolicy.resolve(self.school, BorrowPolicy.BorrowerType.TEACHER)

    def days_overdue(self, today=None):
        if not self.due_date:
            return 0
        today = today or timezone.now().date()
        end = self.return_date or today
        return max((end - self.due_date).days, 0)

    def fine_amount(self, today=None):
        """Overdue fine per the resolved policy: (days - grace) x daily fine,
        capped at the policy cap or the book's price."""
        pol = self.policy()
        chargeable = max(self.days_overdue(today) - pol.grace_days, 0)
        amount = chargeable * pol.daily_fine
        cap = pol.max_fine if pol.max_fine is not None else self.book.price
        if cap is not None:
            amount = min(amount, cap)
        return amount

    def can_renew(self):
        return (
            self.status in (self.Status.ISSUED, self.Status.OVERDUE)
            and self.renewals_used < self.policy().renewals_allowed
        )


class Hold(SchoolOwnedModel):
    """Reservation queue entry for a book that is unavailable or at limit."""
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        READY = "READY", "Ready for pickup"
        FULFILLED = "FULFILLED", "Fulfilled"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='holds')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, null=True, blank=True, related_name='book_holds')
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, null=True, blank=True, related_name='book_holds')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    placed_on = models.DateTimeField(auto_now_add=True)
    expires_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['status', 'placed_on']

    def __str__(self):
        return f"Hold: {self.book.title} for {self.student or self.teacher} ({self.get_status_display()})"


class Fine(SchoolOwnedModel):
    """Overdue fine; posts to the student fee ledger when confirmed."""
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        POSTED = "POSTED", "Posted to ledger"
        WAIVED = "WAIVED", "Waived"

    borrowing = models.ForeignKey(Borrowing, on_delete=models.CASCADE, related_name='fines')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    ledger_entry = models.ForeignKey(
        'LedgerEntry', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='library_fines',
    )
    reason = models.CharField(max_length=255, blank=True)
    waived_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='waived_fines',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Fine {self.amount} on {self.borrowing} ({self.get_status_display()})"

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
    academic_term = models.ForeignKey(
        AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='fee_structures',
        help_text="Calendar term this fee belongs to — anchors invoice due dates",
    )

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
    due_date = models.DateField(
        null=True, blank=True,
        help_text="Payment deadline — should fall inside the academic term",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def balance(self):
        return self.amount_due - self.amount_paid

    @property
    def credit(self):
        """Amount paid above the invoice total (carried forward as credit)."""
        return max(self.amount_paid - self.amount_due, Decimal('0'))

    def due_date_outside_term(self):
        term = getattr(self.fee_structure, 'academic_term', None)
        if not (self.due_date and term and term.start_date and term.end_date):
            return False
        return not (term.start_date <= self.due_date <= term.end_date)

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
    verified = models.BooleanField(
        default=True,
        help_text="Unverified deposits stay pending until matched; only verified payments post as income",
    )
    recorded_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='recorded_payments',
    )
    verified_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='verified_payments',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    # Portion of `amount` that exceeded the invoice total and was carried
    # forward to the student's credit balance.
    credited_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    # Groups transactions recorded in one payment action (invoice splitting).
    payment_group = models.CharField(max_length=36, blank=True, db_index=True)

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new and self.verified:
            # Only verified money counts toward the invoice — unverified
            # deposits stay pending until matched via verify_transaction.
            # Note: Caller should use transaction.atomic()
            fee = StudentFee.objects.select_for_update().get(pk=self.student_fee_id)
            fee.amount_paid += self.amount
            fee.update_status()

    def __str__(self):
        return f"{self.student_fee.student.first_name} - {self.amount} via {self.method}"


class LedgerEntry(SchoolOwnedModel):
    """Single student fee ledger — every charge and credit lands here.

    Dashboard, invoices, receipts and arrears all read from these rows.
    Balance rule: balance = charges - payments - waivers + refunds."""
    class Kind(models.TextChoices):
        CHARGE = "CHARGE", "Charge"          # fee component billed (debit)
        PAYMENT = "PAYMENT", "Payment"       # verified payment (credit)
        WAIVER = "WAIVER", "Waiver/Discount" # bursary, staff child (credit)
        CREDIT = "CREDIT", "Overpayment credit"  # carried forward (credit)
        REFUND = "REFUND", "Refund/Reversal" # money returned (debit)
        FINE = "FINE", "Library fine"        # from the library portal (debit)
        ADJUSTMENT = "ADJUSTMENT", "Adjustment"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='ledger_entries')
    academic_term = models.ForeignKey(
        AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ledger_entries',
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    running_balance = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Student's balance after this entry",
    )
    description = models.CharField(max_length=255, blank=True)
    source = models.CharField(
        max_length=100, blank=True,
        help_text="Traceable origin, e.g. 'student_fee:12', 'fine:34', 'transaction:55'",
    )
    recorded_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ledger_entries',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    # Kinds that reduce the balance (credits). Everything else is a debit.
    CREDIT_KINDS = {Kind.PAYMENT, Kind.WAIVER, Kind.CREDIT}

    @property
    def is_credit(self):
        return self.kind in self.CREDIT_KINDS

    @classmethod
    def post(cls, *, school, student, kind, amount, description='', source='',
             term=None, recorded_by=None):
        """Append an entry and keep the running balance. Returns the entry."""
        from django.db import transaction as db_transaction
        amount = Decimal(amount)
        with db_transaction.atomic():
            last = (cls.objects.select_for_update()
                    .filter(school=school, student=student)
                    .order_by('created_at', 'id').last())
            prev = last.running_balance if last else Decimal('0')
            signed = -amount if kind in cls.CREDIT_KINDS else amount
            return cls.objects.create(
                school=school, student=student, academic_term=term, kind=kind,
                amount=amount, running_balance=prev + signed,
                description=description, source=source, recorded_by=recorded_by,
            )

    @classmethod
    def balance_for(cls, student):
        last = (cls.objects.filter(student=student)
                .order_by('created_at', 'id').last())
        return last.running_balance if last else Decimal('0')

    def __str__(self):
        return f"{self.student} {self.get_kind_display()} {self.amount} -> {self.running_balance}"


class CreditTransfer(SchoolOwnedModel):
    """Audit record for a credit moved between two students — captures who
    came to school to initiate the transfer (FB-2026-00082)."""
    from_student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name='credit_transfers_out')
    to_student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name='credit_transfers_in')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    transfer_group = models.CharField(
        max_length=40,
        help_text="Matches the 'transfer:<group>' source on the ledger rows")
    initiator_name = models.CharField(
        max_length=150,
        help_text="Full name of the parent/guardian or person who initiated the transfer")
    initiator_id_number = models.CharField(max_length=30, blank=True)
    initiator_relationship = models.CharField(
        max_length=60, help_text="Relationship of the initiator to the student")
    recorded_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"KES {self.amount} {self.from_student} → {self.to_student}"


class TransportRoute(SchoolOwnedModel):
    """A bus route; rates vary per route and way (one-way / two-way)."""
    name = models.CharField(max_length=100)
    is_test = models.BooleanField(
        default=False,
        help_text="Test routes are excluded from sync and invoicing",
    )
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ['name']
        unique_together = ('school', 'name')

    def __str__(self):
        return self.name


class RouteRate(SchoolOwnedModel):
    route = models.ForeignKey(TransportRoute, on_delete=models.CASCADE, related_name='rates')
    term = models.CharField(max_length=20, blank=True, help_text="e.g. Term 1, 2026 — blank applies all terms")
    one_way = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    two_way = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ['route__name']

    def rate_for(self, way):
        return self.one_way if way == Student.Way.ONE_WAY else self.two_way

    def __str__(self):
        return f"{self.route.name}: {self.one_way}/{self.two_way}"


class Expense(SchoolOwnedModel):
    """School expense entry shown on the Expenses & Income tab."""
    category = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    date = models.DateField(default=timezone.now)
    vendor = models.CharField(max_length=150, blank=True)
    note = models.TextField(blank=True)
    recorded_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='recorded_expenses',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']

    def __str__(self):
        return f"{self.category} {self.amount} ({self.date})"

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
        self.content = sanitize_blog_images(self.content)
        optimized = optimize_image_upload(self.featured_image)
        if optimized:
            self.featured_image = optimized
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('portal:blog_detail', kwargs={'slug': self.slug})

# ----------------------------------------------------------------------
# 12b. Content Intelligence (platform-level, not school-scoped)
# ----------------------------------------------------------------------
class ContentOpportunity(models.Model):
    """One discovered content opportunity, synced from the runner-side
    content_engine pipeline. `key` is a deterministic intent slug, so
    re-discovery upserts instead of duplicating."""

    class Status(models.TextChoices):
        DISCOVERED = 'discovered', 'Discovered'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        IN_PROGRESS = 'in_progress', 'In progress'
        PUBLISHED = 'published', 'Published'
        FAILED = 'failed', 'Failed'

    class WorkType(models.TextChoices):
        ARTICLE = 'article', 'SEO article'
        TOOL = 'tool', 'Interactive tool'
        RESOURCE = 'resource', 'Downloadable resource'
        REFRESH = 'refresh', 'Content refresh'
        COMMERCIAL = 'commercial', 'Commercial/comparison'

    key = models.SlugField(max_length=180, unique=True, db_index=True)
    topic = models.CharField(max_length=255)
    proposed_headline = models.CharField(max_length=255, blank=True)
    primary_keyword = models.CharField(max_length=180, blank=True)
    related_keywords = models.JSONField(default=list, blank=True)
    search_intent = models.CharField(max_length=40, blank=True)
    target_audience = models.CharField(max_length=120, blank=True)
    pillar = models.CharField(max_length=40, blank=True, db_index=True)
    evidence = models.JSONField(default=dict, blank=True)
    competitor_urls = models.JSONField(default=list, blank=True)
    content_gaps = models.TextField(blank=True)
    work_type = models.CharField(max_length=20, choices=WorkType.choices,
                                 default=WorkType.ARTICLE, db_index=True)
    product_feature = models.CharField(max_length=120, blank=True)
    authoritative_sources = models.JSONField(default=list, blank=True)
    requires_verification = models.BooleanField(default=False)
    scores = models.JSONField(default=dict, blank=True)
    priority_score = models.FloatField(default=0, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices,
                              default=Status.DISCOVERED, db_index=True)
    target_url = models.CharField(max_length=255, blank=True)
    published_url = models.CharField(max_length=255, blank=True)
    discovered_via = models.CharField(max_length=60, blank=True)
    log = models.JSONField(default=list, blank=True)
    discovered_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-priority_score', '-discovered_at']
        indexes = [
            models.Index(fields=['status', '-priority_score']),
            models.Index(fields=['work_type', 'status']),
        ]

    def __str__(self):
        return f"[{self.priority_score}] {self.topic}"


class ContentPerformanceSnapshot(models.Model):
    """Daily per-page GSC snapshot — feeds decay/CTR analysis over time."""
    page = models.CharField(max_length=255)
    date = models.DateField()
    clicks = models.IntegerField(default=0)
    impressions = models.IntegerField(default=0)
    ctr = models.FloatField(default=0)
    position = models.FloatField(default=0)
    queries = models.JSONField(default=list, blank=True)

    class Meta:
        unique_together = ('page', 'date')
        ordering = ['-date', '-impressions']

    def __str__(self):
        return f"{self.page} @ {self.date}"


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
    if not getattr(settings, 'INDEXNOW_ENABLED', True):
        return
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
# 15b. Selective Student Payments — paid features bought per learner
# ----------------------------------------------------------------------
class PaidFeature(models.Model):
    """Site-admin configured premium feature that can be bought per student.
    Not school-owned — this is platform pricing configuration. `enforce_paywall`
    stays False until a feature is deliberately switched on, so existing free
    behaviour is preserved until then."""
    class Scope(models.TextChoices):
        STUDENT = 'STUDENT', 'Per student'
        SCHOOL = 'SCHOOL', 'Whole school'

    code = models.SlugField(max_length=50, unique=True,
                            help_text='Stable key checked by access gates, e.g. exam_portal')
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    scope = models.CharField(max_length=10, choices=Scope.choices, default=Scope.STUDENT)
    unit_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text='KES per student per billing period. Blank = quote via WhatsApp only.')
    billing_days = models.PositiveIntegerField(
        null=True, blank=True, default=365,
        help_text='How long an entitlement lasts once activated. Blank = does not expire.')
    is_active = models.BooleanField(default=True)
    enforce_paywall = models.BooleanField(
        default=False,
        help_text='When on, non-Pro schools need a per-student entitlement to use this feature.')

    def __str__(self):
        return f'{self.name} ({self.code})'


class PaymentReferenceSequence(models.Model):
    """Global sequence for student-payment references (SPR-YYYY-NNNNN)."""
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ('year',)


class StudentPaymentRequest(SchoolOwnedModel):
    """A school's request to buy a paid feature for selected students.
    Amounts are snapshotted server-side — the browser never sets them."""
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        AWAITING_VERIFICATION = 'AWAITING_VERIFICATION', 'Awaiting verification'
        PAID = 'PAID', 'Paid'
        REJECTED = 'REJECTED', 'Rejected'
        CANCELLED = 'CANCELLED', 'Cancelled'
        EXPIRED = 'EXPIRED', 'Expired'

    reference = models.CharField(max_length=20, unique=True, blank=True)
    feature = models.ForeignKey(PaidFeature, on_delete=models.PROTECT,
                                related_name='payment_requests')
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                     related_name='student_payment_requests')
    student_count = models.PositiveIntegerField(default=0)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=24, choices=Status.choices,
                              default=Status.PENDING, db_index=True)
    whatsapp_opened_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='verified_student_payments')
    verified_at = models.DateTimeField(null=True, blank=True)
    payment_note = models.CharField(
        max_length=200, blank=True,
        help_text='Transaction reference recorded by the verifying admin.')
    admin_notes = models.TextField(blank=True)

    # Platform-prepared licence invoices reuse this same audited payment
    # request so verification and entitlement activation stay in one place.
    class Initiator(models.TextChoices):
        SCHOOL = 'SCHOOL', 'School initiated'
        PLATFORM = 'PLATFORM', 'Platform invoice'

    initiated_by = models.CharField(
        max_length=10, choices=Initiator.choices, default=Initiator.SCHOOL,
        help_text='SCHOOL = school asked to pay; PLATFORM = site team prepared a quotation invoice.')
    recipient_name = models.CharField(max_length=160, blank=True)
    recipient_phone = models.CharField(max_length=20, blank=True)
    quotation_requested = models.BooleanField(
        default=False,
        help_text='The school requested this quotation/invoice through a logged contact.')
    quotation_request_note = models.CharField(max_length=255, blank=True)
    marketing_allowed = models.BooleanField(
        default=False,
        help_text='Snapshot of whether promotional copy was permitted when shared.')
    shared_at = models.DateTimeField(null=True, blank=True)
    share_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['school', 'feature', 'status'])]

    def __str__(self):
        return f'{self.reference} — {self.school.code} × {self.feature.code}'


class StudentPaymentRequestItem(models.Model):
    """Snapshot of one learner on a payment request (name/adm copied so the
    audit trail survives later renames)."""
    request = models.ForeignKey(StudentPaymentRequest, on_delete=models.CASCADE,
                                related_name='items')
    student = models.ForeignKey('Student', on_delete=models.CASCADE,
                                related_name='payment_request_items')
    student_name = models.CharField(max_length=200)
    admission_number = models.CharField(max_length=50)

    class Meta:
        unique_together = ('request', 'student')

    def __str__(self):
        return f'{self.student_name} on {self.request_id}'


class StudentEntitlement(SchoolOwnedModel):
    """One learner's activated access to a paid feature. One row per
    (student, feature) — re-verified payments update in place, so duplicate
    entitlements cannot exist."""
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        REVOKED = 'REVOKED', 'Revoked'

    student = models.ForeignKey('Student', on_delete=models.CASCADE,
                                related_name='entitlements')
    feature = models.ForeignKey(PaidFeature, on_delete=models.PROTECT,
                                related_name='entitlements')
    source_request = models.ForeignKey(
        StudentPaymentRequest, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='entitlements')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    starts_on = models.DateField()
    expires_on = models.DateField(
        null=True, blank=True, help_text='Blank = does not expire.')
    granted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='granted_entitlements')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('student', 'feature')
        indexes = [models.Index(fields=['school', 'feature', 'status'])]

    @property
    def is_live(self):
        return (self.status == self.Status.ACTIVE
                and (self.expires_on is None or self.expires_on >= timezone.now().date()))

    def __str__(self):
        return f'{self.student} → {self.feature.code}'


# ----------------------------------------------------------------------
# 15b-ii. Platform refund applications
# ----------------------------------------------------------------------
class RefundRequestSequence(models.Model):
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ('year',)


class RefundRequest(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = 'SUBMITTED', 'Submitted'
        UNDER_REVIEW = 'UNDER_REVIEW', 'Under review'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'
        PAID = 'PAID', 'Paid'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class PaymentMethod(models.TextChoices):
        MPESA = 'MPESA', 'M-Pesa'
        BANK = 'BANK', 'Bank transfer'
        CARD = 'CARD', 'Card'
        CASH = 'CASH', 'Cash'
        OTHER = 'OTHER', 'Other'

    class Reason(models.TextChoices):
        SERVICE_ISSUE = 'SERVICE_ISSUE', 'Service did not work as expected'
        ACCIDENTAL = 'ACCIDENTAL', 'Accidental or incorrect payment'
        DUPLICATE = 'DUPLICATE', 'Duplicate payment'
        CHANGED_MIND = 'CHANGED_MIND', 'Changed our mind'
        OTHER = 'OTHER', 'Other'

    reference = models.CharField(max_length=20, unique=True)
    idempotency_key = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='refund_requests')
    school = models.ForeignKey(School, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='refund_requests')
    full_name = models.CharField(max_length=160)
    email = models.EmailField()
    phone = models.CharField(max_length=30)
    school_name = models.CharField(max_length=255)
    payment_reference = models.CharField(max_length=120)
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices)
    refund_destination = models.CharField(max_length=160)
    reason = models.CharField(max_length=20, choices=Reason.choices)
    details = models.TextField(max_length=1500)
    privacy_acknowledged = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status.choices,
                              default=Status.SUBMITTED, db_index=True)
    admin_notes = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='reviewed_refund_requests')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['email', 'payment_reference']),
        ]

    def __str__(self):
        return f'{self.reference} — {self.school_name}'


# ----------------------------------------------------------------------
# 15c. Privacy notices, communication permissions and suppression
# ----------------------------------------------------------------------
class PrivacyNoticeVersion(models.Model):
    """Versioned privacy notice. Changing the active version can trigger a
    fresh acknowledgement review without conflating notice acceptance with
    consent to optional processing."""
    version = models.SlugField(max_length=40, unique=True)
    title = models.CharField(max_length=160)
    body = models.TextField()
    effective_at = models.DateField()
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-effective_at', '-id']

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_active:
            type(self).objects.exclude(pk=self.pk).filter(is_active=True).update(is_active=False)

    def __str__(self):
        return f'{self.title} ({self.version})'


class CommunicationProfile(models.Model):
    """Per-user communication preferences and contact-authorization state.

    Administrative messages are not treated as marketing consent: their lawful
    basis is contract/legitimate interest for operating the school account.
    Promotional WhatsApp messages require a separate affirmative opt-in.
    """
    class AuthorizationStatus(models.TextChoices):
        UNCONFIRMED = 'UNCONFIRMED', 'Unconfirmed'
        CONFIRMED = 'CONFIRMED', 'Self-authorized'
        VERIFIED = 'VERIFIED', 'Independently verified'
        REVOKED = 'REVOKED', 'Revoked'

    user = models.OneToOneField(User, on_delete=models.CASCADE,
                                related_name='communication_profile')
    school = models.ForeignKey(School, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='communication_profiles')
    contact_name = models.CharField(max_length=160, blank=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, db_index=True)
    phone_authorization_status = models.CharField(
        max_length=12, choices=AuthorizationStatus.choices,
        default=AuthorizationStatus.UNCONFIRMED, db_index=True)
    phone_authorized_at = models.DateTimeField(null=True, blank=True)
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    phone_verified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='verified_communication_profiles')
    notice_version = models.ForeignKey(PrivacyNoticeVersion, on_delete=models.SET_NULL,
                                       null=True, blank=True)
    notice_acknowledged_at = models.DateTimeField(null=True, blank=True)
    marketing_consent = models.BooleanField(default=False)
    marketing_consent_at = models.DateTimeField(null=True, blank=True)
    marketing_withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['school', 'phone_authorization_status'])]

    def __str__(self):
        return f'Communication preferences for {self.user.username}'


class CommunicationEvent(models.Model):
    """Append-only communication/privacy audit record. Updates and deletes
    are blocked at model level so history cannot be silently rewritten."""
    class Purpose(models.TextChoices):
        PRIVACY_NOTICE = 'PRIVACY_NOTICE', 'Privacy notice'
        ADMINISTRATIVE = 'ADMINISTRATIVE', 'Administrative communications'
        MARKETING = 'MARKETING', 'Promotional marketing'
        CONTACT = 'CONTACT', 'Contact authorization/verification'
        INVOICE = 'INVOICE', 'Invoice communication'

    class Action(models.TextChoices):
        ACKNOWLEDGED = 'ACKNOWLEDGED', 'Acknowledged'
        GRANTED = 'GRANTED', 'Granted'
        DECLINED = 'DECLINED', 'Declined'
        WITHDRAWN = 'WITHDRAWN', 'Withdrawn'
        UPDATED = 'UPDATED', 'Updated'
        VERIFIED = 'VERIFIED', 'Verified'
        SHARED = 'SHARED', 'Shared'
        RESENT = 'RESENT', 'Resent'
        STOPPED = 'STOPPED', 'STOP received'

    class Method(models.TextChoices):
        REGISTRATION = 'REGISTRATION', 'Registration form'
        PRIVACY_PROMPT = 'PRIVACY_PROMPT', 'Privacy update prompt'
        SETTINGS = 'SETTINGS', 'Account settings'
        ADMIN_VERIFICATION = 'ADMIN_VERIFICATION', 'Independent admin verification'
        STOP_FORM = 'STOP_FORM', 'Public STOP form'
        WHATSAPP = 'WHATSAPP', 'WhatsApp message'
        EMAIL = 'EMAIL', 'Email'
        SYSTEM = 'SYSTEM', 'System'

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='communication_events')
    school = models.ForeignKey(School, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='communication_events')
    phone_number = models.CharField(max_length=20, blank=True, db_index=True)
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    action = models.CharField(max_length=16, choices=Action.choices)
    notice_version = models.ForeignKey(PrivacyNoticeVersion, on_delete=models.SET_NULL,
                                       null=True, blank=True)
    wording_version = models.CharField(max_length=40, blank=True)
    collection_method = models.CharField(max_length=24, choices=Method.choices)
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='recorded_communication_events')
    evidence_text = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'purpose', 'created_at']),
                   models.Index(fields=['phone_number', 'purpose'])]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValueError('CommunicationEvent records are append-only.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('CommunicationEvent records cannot be deleted.')

    def __str__(self):
        return f'{self.get_purpose_display()} {self.get_action_display()} — {self.phone_number or self.user_id}'


class MarketingSuppression(models.Model):
    """Phone-level opt-out marker. Kept even if a user later re-subscribes,
    preventing accidental re-import of a withdrawn marketing contact."""
    class Source(models.TextChoices):
        SETTINGS = 'SETTINGS', 'Account settings'
        STOP_FORM = 'STOP_FORM', 'Public STOP form'
        WHATSAPP = 'WHATSAPP', 'WhatsApp'
        EMAIL = 'EMAIL', 'Email'
        ADMIN = 'ADMIN', 'Platform admin'

    phone_number = models.CharField(max_length=20, unique=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    school = models.ForeignKey(School, on_delete=models.SET_NULL, null=True, blank=True)
    source = models.CharField(max_length=16, choices=Source.choices)
    reason = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    lifted_at = models.DateTimeField(null=True, blank=True)
    lifted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='lifted_marketing_suppressions')

    def __str__(self):
        state = 'active' if self.active else 'lifted'
        return f'{self.phone_number} marketing suppression ({state})'


# ----------------------------------------------------------------------
# 16. Support Staff Management
# ----------------------------------------------------------------------
class SupportStaffProfile(SchoolOwnedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='support_staff_profile')
    full_name = models.CharField(max_length=255)
    role = models.CharField(max_length=100, help_text="e.g., Security, Nurse, Accountant, Secretary")
    ops_role = models.CharField(
        max_length=20, choices=OpsRole.choices, blank=True, default='',
        help_text="Assigned operations role — unlocks the matching staffops dashboard.")
    revoked_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Set when access is revoked (staff member left employment).")
    phone_number = models.CharField(max_length=20, validators=[RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")])
    signature = models.ImageField(
        upload_to='support_staff_signatures/', null=True, blank=True,
        help_text="Optional signature image used on official receipts for roles such as Bursar.")
    must_change_password = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    def save(self, *args, **kwargs):
        optimized = optimize_image_upload(self.signature)
        if optimized:
            self.signature = optimized
        super().save(*args, **kwargs)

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
    target_grades = models.ManyToManyField(
        'GradeDefinition', blank=True, related_name='newsletters',
        help_text="Optional class targeting — shown as the named classes on the newsletter.")
    author = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='authored_newsletters')
    image = models.ImageField(upload_to='newsletters/', null=True, blank=True)
    attachment = models.FileField(upload_to='newsletter_files/', null=True, blank=True)
    is_published = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    scheduled_for = models.DateTimeField(
        null=True, blank=True,
        help_text="Future publication time — the newsletter stays hidden until this passes.")
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_scheduled(self):
        from django.utils import timezone
        return bool(self.is_published and self.scheduled_for
                    and self.scheduled_for > timezone.now())

    @property
    def is_live(self):
        """Visible to readers: published, not archived, schedule elapsed."""
        from django.utils import timezone
        return (self.is_published and not self.is_archived
                and (not self.scheduled_for or self.scheduled_for <= timezone.now()))

    @property
    def status_label(self):
        if self.is_archived:
            return 'ARCHIVED'
        if not self.is_published:
            return 'DRAFT'
        return 'SCHEDULED' if self.is_scheduled else 'PUBLISHED'

    @classmethod
    def live_qs(cls, school):
        from django.utils import timezone
        return cls.objects.filter(
            school=school, is_published=True, is_archived=False,
        ).filter(
            models.Q(scheduled_for__isnull=True) | models.Q(scheduled_for__lte=timezone.now())
        )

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


class ActivationEvent(SchoolOwnedModel):
    """First-time onboarding milestones used to measure school activation.

    Events are unique per school and type. They intentionally record only the
    first time a milestone is reached; repeated imports or additional teachers
    do not create more rows.
    """

    class EventType(models.TextChoices):
        SCHOOL_REGISTERED = 'SCHOOL_REGISTERED', 'School registered'
        SCHOOL_APPROVED = 'SCHOOL_APPROVED', 'School approved'
        FIRST_POST_APPROVAL_LOGIN = 'FIRST_POST_APPROVAL_LOGIN', 'First post-approval login'
        SETUP_WIZARD_STARTED = 'SETUP_WIZARD_STARTED', 'Setup wizard started'
        STRUCTURE_CONFIGURED = 'STRUCTURE_CONFIGURED', 'First grade/stream configured'
        TEACHER_CREATION_STARTED = 'TEACHER_CREATION_STARTED', 'Teacher creation started'
        FIRST_TEACHER = 'FIRST_TEACHER', 'First teacher added'
        STUDENT_CREATION_STARTED = 'STUDENT_CREATION_STARTED', 'Student creation started'
        STUDENT_IMPORT_STARTED = 'STUDENT_IMPORT_STARTED', 'Student import started'
        STUDENT_IMPORT_COMPLETED = 'STUDENT_IMPORT_COMPLETED', 'Student import completed'
        FIRST_STUDENT = 'FIRST_STUDENT', 'First student added'
        ACTIVATED = 'ACTIVATED', 'School activated'

    event_type = models.CharField(max_length=40, choices=EventType.choices, db_index=True)
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='activation_events',
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['school', 'event_type'],
                name='uniq_activation_event_per_school',
            ),
        ]
        indexes = [
            models.Index(fields=['event_type', 'created_at'], name='activation_type_time_idx'),
        ]

    def __str__(self):
        return f"{self.school.code}: {self.get_event_type_display()}"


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


class BoardingHouse(SchoolOwnedModel):
    """A school residence/hostel shown in Students > Boarding Section."""
    name = models.CharField(max_length=120)
    supervisor_name = models.CharField(max_length=160, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (('school', 'name'),)
        ordering = ['name']

    def __str__(self):
        return self.name


class StudentRemovalLog(SchoolOwnedModel):
    ACTION_REMOVE = 'REMOVE'
    ACTION_RESTORE = 'RESTORE'
    ACTION_CHOICES = ((ACTION_REMOVE, 'Removed'), (ACTION_RESTORE, 'Restored'))
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='removal_logs')
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    actor = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True)
    note = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class FeeStatementUpload(SchoolOwnedModel):
    """One uploaded fee-statement/balance batch."""
    fee_option = models.CharField(max_length=120)
    as_at = models.DateTimeField()
    grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    filename = models.CharField(max_length=255, blank=True, default='')
    rows_read = models.PositiveIntegerField(default=0)
    rows_updated = models.PositiveIntegerField(default=0)
    rows_skipped = models.PositiveIntegerField(default=0)
    rows_errors = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class FeeBalanceRow(models.Model):
    upload = models.ForeignKey(FeeStatementUpload, on_delete=models.CASCADE, related_name='rows')
    student = models.ForeignKey(Student, on_delete=models.SET_NULL, null=True, blank=True)
    admission_number = models.CharField(max_length=50)
    student_name = models.CharField(max_length=220, blank=True, default='')
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    row_number = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['admission_number']

    @property
    def ok(self):
        return not self.error


class PlatformUpdateEntry(models.Model):
    """Editorial changelog entry shown as Mwalimu Ease Updates."""
    class Category(models.TextChoices):
        NEW_MODULE = 'NEW_MODULE', 'New modules'
        APP_IMPROVEMENT = 'APP_IMPROVEMENT', 'App improvements'
        GENERAL_FIX = 'GENERAL_FIX', 'General fixes'
        GRADING_RESULTS = 'GRADING_RESULTS', 'Grading and results'
        STUDENTS_FEES = 'STUDENTS_FEES', 'Students and fees'
        OPPORTUNITIES = 'OPPORTUNITIES', 'Opportunities'

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        INTERNAL = 'INTERNAL', 'Internal'
        PUBLISHED = 'PUBLISHED', 'Published'

    release_date = models.DateField()
    version = models.CharField(max_length=40, blank=True, default='')
    module = models.CharField(max_length=120)
    category = models.CharField(max_length=30, choices=Category.choices)
    title = models.CharField(max_length=220)
    summary = models.TextField()
    detail_link = models.URLField(blank=True, default='')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    author_source = models.CharField(max_length=160, blank=True, default='')
    auto_key = models.CharField(max_length=120, unique=True, null=True, blank=True,
                                help_text='Stable key used when a release job creates a draft automatically')
    published_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True, related_name='platform_updates_published')
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-release_date', '-published_at', '-id']

    def publish(self, actor=None):
        self.status = self.Status.PUBLISHED
        self.published_by = actor
        self.published_at = timezone.now()
        self.save(update_fields=['status', 'published_by', 'published_at', 'updated_at'])

    @classmethod
    def record_change(cls, auto_key, *, module, category, title, summary, release_date=None, version=''):
        """Idempotently create the draft row a release job can later review/publish."""
        return cls.objects.get_or_create(
            auto_key=auto_key,
            defaults={
                'release_date': release_date or timezone.localdate(),
                'version': version, 'module': module, 'category': category,
                'title': title, 'summary': summary, 'status': cls.Status.DRAFT,
            },
        )[0]

    def __str__(self):
        return self.title


# ----------------------------------------------------------------------
# Weekly duty roster & student council
# ----------------------------------------------------------------------
class StudentCouncilMember(SchoolOwnedModel):
    """A prefect/student-council office holder.

    Members are either entered manually by the school or imported from a
    declared election. Position is text (rather than a FK to one election)
    because manual entries and successive elections reuse the same offices."""
    class Source(models.TextChoices):
        MANUAL = 'MANUAL', 'Manual entry'
        ELECTION = 'ELECTION', 'Election import'

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='council_positions')
    position = models.CharField(max_length=120)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['position', 'student__first_name', 'student__last_name']
        constraints = [
            models.UniqueConstraint(fields=['school', 'student', 'position'], name='unique_council_position_per_student'),
        ]
        indexes = [models.Index(fields=['school', 'is_active'])]

    def clean(self):
        super().clean()
        if self.student_id and self.student.school_id != self.school_id:
            from django.core.exceptions import ValidationError
            raise ValidationError({'student': 'Student belongs to a different school.'})

    @property
    def class_label(self):
        parts = []
        if self.student.grade:
            parts.append(self.student.grade.name)
        if self.student.stream:
            parts.append(self.student.stream.name)
        return ' '.join(parts) or '—'

    def __str__(self):
        return f'{self.student} — {self.position}'


class DutyRosterWeek(SchoolOwnedModel):
    """One weekly duty-roster row, holding any number of teachers and prefects."""
    week_start = models.DateField()
    week_end = models.DateField()
    notes = models.TextField(blank=True)
    teachers = models.ManyToManyField(
        TeacherProfile, through='DutyRosterTeacher', blank=True,
        related_name='duty_roster_weeks')
    council_members = models.ManyToManyField(
        StudentCouncilMember, through='DutyRosterPrefect', blank=True,
        related_name='duty_roster_weeks')
    created_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-week_start', '-id']
        constraints = [
            models.UniqueConstraint(fields=['school', 'week_start', 'week_end'], name='unique_duty_roster_week_per_school'),
        ]
        indexes = [
            models.Index(fields=['school', 'week_start']),
            models.Index(fields=['school', 'week_end']),
        ]

    def clean(self):
        super().clean()
        if self.week_start and self.week_end and self.week_end < self.week_start:
            from django.core.exceptions import ValidationError
            raise ValidationError({'week_end': 'The week end date cannot be before the start date.'})

    @property
    def date_label(self):
        return f'{self.week_start:%d %b %Y} — {self.week_end:%d %b %Y}'

    def __str__(self):
        return f'{self.school.code} duty roster {self.date_label}'


class DutyRosterTeacher(SchoolOwnedModel):
    roster = models.ForeignKey(DutyRosterWeek, on_delete=models.CASCADE, related_name='teacher_assignments')
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='duty_assignments')
    responsibility = models.CharField(max_length=160, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'teacher__first_name', 'teacher__last_name']
        constraints = [
            models.UniqueConstraint(fields=['roster', 'teacher'], name='unique_duty_roster_teacher'),
        ]

    def clean(self):
        super().clean()
        if self.roster_id and self.teacher_id and self.roster.school_id != self.teacher.school_id:
            from django.core.exceptions import ValidationError
            raise ValidationError({'teacher': 'Teacher belongs to a different school.'})

    def save(self, *args, **kwargs):
        if self.roster_id and not self.school_id:
            self.school_id = self.roster.school_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.teacher} on duty {self.roster.date_label}'


class DutyRosterPrefect(SchoolOwnedModel):
    roster = models.ForeignKey(DutyRosterWeek, on_delete=models.CASCADE, related_name='prefect_assignments')
    member = models.ForeignKey(StudentCouncilMember, on_delete=models.CASCADE, related_name='duty_assignments')
    responsibility = models.CharField(max_length=160, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'member__position', 'member__student__first_name']
        constraints = [
            models.UniqueConstraint(fields=['roster', 'member'], name='unique_duty_roster_prefect'),
        ]

    def clean(self):
        super().clean()
        if self.roster_id and self.member_id and self.roster.school_id != self.member.school_id:
            from django.core.exceptions import ValidationError
            raise ValidationError({'member': 'Prefect belongs to a different school.'})

    def save(self, *args, **kwargs):
        if self.roster_id and not self.school_id:
            self.school_id = self.roster.school_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.member} on duty {self.roster.date_label}'


from .models_portals import *  # blueprint v1.0 portals
