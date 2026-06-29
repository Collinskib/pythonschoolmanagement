import random
import string
import os
from django.db import models
from django.urls import reverse
from django.db.models.functions import Lower
from django.contrib.auth.models import AbstractUser
from django.utils.text import slugify
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator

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
    pro_expiry_date = models.DateField(null=True, blank=True, help_text="Deadline for Pro account subscription")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        TEACHER = "TEACHER", "Teacher"
        STUDENT = "STUDENT", "Student"

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.ADMIN)
    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True, blank=True)
    has_completed_setup = models.BooleanField(default=True)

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
        if self.category:
            if self.category.code == 'KINDERGARTEN':
                self.learning_stage = LearningStage.KINDERGARTEN
            elif self.category.code in ['LOWER_PRIMARY', 'UPPER_PRIMARY']:
                self.learning_stage = LearningStage.PRIMARY
            elif self.category.code == 'JSS':
                self.learning_stage = LearningStage.JUNIOR_SCHOOL
            elif self.category.code in ['SS_CBC', 'SS_844']:
                self.learning_stage = LearningStage.SENIOR_SCHOOL

            if self.category.code == 'SS_CBC':
                self.requires_pathway = True
            else:
                self.requires_pathway = False

        # Fallback based on name to ensure Grade 10, 11, and 12 always require pathway
        if self.name in ["Grade 10", "Grade 11", "Grade 12"]:
            self.requires_pathway = True
            self.learning_stage = LearningStage.SENIOR_SCHOOL

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_learning_stage_display()})"

class StreamDefinition(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g., "East" or "Blue"
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, related_name='streams')
    school = models.ForeignKey(School, on_delete=models.CASCADE)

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
    
    grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    pathway = models.ForeignKey(Pathway, on_delete=models.SET_NULL, null=True, blank=True) # Required for Grade 10, 11, 12
    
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
    
    signature = models.ImageField(upload_to='signatures/', null=True, blank=True)

    def save(self, *args, **kwargs):
        self.first_name = self.first_name.strip()
        self.last_name = self.last_name.strip()
        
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
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.academic_year} {self.get_term_display()})"

class SubjectAssignment(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='assignments')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE)

    class Meta:
        unique_together = ('subject', 'stream', 'school')

    def __str__(self):
        return f"{self.teacher.first_name} - {self.subject.name} ({self.stream})"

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
# 15. Teacher Swap - Isolated Public Models
# ----------------------------------------------------------------------
# MOVED TO swap/models.py
