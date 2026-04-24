# portal/models.py
import re
from django.db import models
from django.db.models import Max
from django.contrib.auth.models import AbstractUser


# ----------------------------------------------------------------------
# Custom User Model (no change, except adding school FK)
# ----------------------------------------------------------------------
class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        TEACHER = "TEACHER", "Teacher"
        STUDENT = "STUDENT", "Student"
        PARENT = "PARENT", "Parent"

    role = models.CharField(
        max_length=10,
        choices=Role.choices,
        default=Role.ADMIN,
    )
    profile_picture = models.ImageField(upload_to='profiles/', null=True, blank=True)
    school = models.ForeignKey(
        'School',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='users',
    )

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


# ----------------------------------------------------------------------
# School model (tenant) – unchanged
# ----------------------------------------------------------------------
class School(models.Model):
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=20, unique=True, help_text="Unique code used for login (e.g., SCH001)")
    phone = models.CharField(max_length=20, blank=True)
    motto = models.CharField(max_length=2000, blank=True)
    email = models.EmailField(blank=True)
    logo = models.ImageField(upload_to='schools/logos/', null=True, blank=True)
    address = models.TextField(blank=True)
    principal_name = models.CharField(max_length=255, blank=True)
    principal_title = models.CharField(max_length=100, default='Head of Institution')
    stream_mode = models.CharField(
        max_length=20,
        choices=[('per_grade', 'Per-grade streams'), ('global', 'Same streams for all grades'), ('none', 'No streams')],
        default='per_grade',
    )
    admin_user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='owned_school',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.code})"


# ----------------------------------------------------------------------
# Abstract Base Class + Custom Manager for school‑owned models
# ----------------------------------------------------------------------
class SchoolOwnedQuerySet(models.QuerySet):
    """Automatically filter by school when using .for_school()"""
    def for_school(self, school):
        return self.filter(school=school)


class SchoolOwnedManager(models.Manager):
    """Manager that returns a SchoolOwnedQuerySet"""
    def get_queryset(self):
        return SchoolOwnedQuerySet(self.model, using=self._db)

    def for_school(self, school):
        return self.get_queryset().for_school(school)


class SchoolOwnedModel(models.Model):
    """
    Abstract base class for all models that belong to a specific school.
    Provides school FK, created_at, updated_at, and a custom manager
    with a .for_school() method to avoid repeating school filtering.
    """
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = SchoolOwnedManager()

    class Meta:
        abstract = True


# ----------------------------------------------------------------------
# TeacherProfile – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class TeacherProfile(SchoolOwnedModel):
    class PositionChoices(models.TextChoices):
        PRINCIPAL = 'PRINCIPAL', 'Principal/HOI'
        DEPUTY_PRINCIPAL = 'DEPUTY_PRINCIPAL', 'Deputy Principal/DHOI'
        DIRECTOR_OF_STUDIES = 'DIRECTOR_OF_STUDIES', 'Director of Studies'
        SENIOR_TEACHER = 'SENIOR_TEACHER', 'Senior Teacher'
        TEACHER = 'TEACHER', 'Teacher'
        TEACHING_ASSISTANT = 'TEACHING_ASSISTANT', 'Teaching Assistant'

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='teacher_profile',
        limit_choices_to={'role': User.Role.TEACHER},
    )
    # school is inherited from SchoolOwnedModel
    subject = models.CharField(max_length=120, blank=True)
    tsc_number = models.CharField(max_length=50, blank=True)
    position = models.CharField(
        max_length=30,
        choices=PositionChoices.choices,
        default=PositionChoices.TEACHER,
    )
    class_grade = models.ForeignKey(
        'GradeDefinition',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='class_teachers',
    )
    class_stream = models.ForeignKey(
        'Stream',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='class_teachers',
    )
    hired_at = models.DateTimeField(auto_now_add=True)
    seniority_order = models.PositiveSmallIntegerField(default=0, editable=False)

    def save(self, *args, **kwargs):
        seniority_map = {
            'PRINCIPAL': 1,
            'DEPUTY_PRINCIPAL': 2,
            'DIRECTOR_OF_STUDIES': 3,
            'SENIOR_TEACHER': 4,
            'TEACHER': 5,
            'TEACHING_ASSISTANT': 6,
        }
        self.seniority_order = seniority_map.get(self.position, 99)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.get_position_display()}"


# ----------------------------------------------------------------------
# Student – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class Student(SchoolOwnedModel):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='student_profile',
        limit_choices_to={'role': User.Role.STUDENT},
        null=True,          # allow temporary creation before user is created?
        blank=True,
    )
    admission_number = models.CharField(max_length=50)
    # school is inherited
    indiscipline_notes = models.TextField(blank=True)

    @staticmethod
    def generate_admission_number(school):
        max_adm = Student.objects.for_school(school).aggregate(Max('admission_number'))['admission_number__max']
        if max_adm is None:
            return "1001"
        digits = re.sub(r'[^0-9]', '', max_adm)
        return str(int(digits) + 1) if digits else "1001"

    def save(self, *args, **kwargs):
        if not self.admission_number and self.school_id:
            self.admission_number = self.generate_admission_number(self.school)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.admission_number})"


# ----------------------------------------------------------------------
# Assessment – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class Assessment(SchoolOwnedModel):
    TERM_CHOICES = [
        ('Term 1', 'Term 1'),
        ('Term 2', 'Term 2'),
        ('Term 3', 'Term 3'),
    ]

    term = models.CharField(max_length=10, choices=TERM_CHOICES)
    name = models.CharField(max_length=100, help_text="e.g., CAT 1, End Term Exam")
    weight = models.PositiveSmallIntegerField(default=100, help_text="Weight percentage (0-100)")

    class Meta:
        ordering = ['term', 'name']
        unique_together = ['school', 'term', 'name']

    def __str__(self):
        return f"{self.term} - {self.name}"


# ----------------------------------------------------------------------
# Grade – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class Grade(SchoolOwnedModel):
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='grades',
    )
    subject = models.CharField(max_length=120)
    marks = models.PositiveSmallIntegerField()
    term = models.CharField(max_length=50, default='Term 1')

    class Meta:
        ordering = ['-updated_at', 'subject']

    def __str__(self):
        return f"{self.student} - {self.subject}: {self.marks}"


# ----------------------------------------------------------------------
# Attendance – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class Attendance(SchoolOwnedModel):
    STATUS_CHOICES = [
        ('P', 'Present'),
        ('A', 'Absent'),
        ('L', 'Late'),
    ]

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='attendance_records',
    )
    date = models.DateField()
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default='P')
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return f"{self.student} - {self.get_status_display()} on {self.date}"


# ----------------------------------------------------------------------
# GradeDefinition – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class GradeDefinition(SchoolOwnedModel):
    name = models.CharField(max_length=100, help_text="Grade name (e.g., Grade 7, Form 3)")
    curriculum = models.CharField(
        max_length=20,
        choices=[('CBC', 'CBC'), ('8-4-4', '8-4-4'), ('CUSTOM', 'Custom')],
        default='CUSTOM',
    )

    class Meta:
        ordering = ['name']
        unique_together = ['school', 'name']

    def __str__(self):
        return f"{self.name} ({self.get_curriculum_display()})"


# ----------------------------------------------------------------------
# Stream – inherits SchoolOwnedModel
# ----------------------------------------------------------------------
class Stream(SchoolOwnedModel):
    grade = models.ForeignKey(
        GradeDefinition,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='streams',
        help_text="Leave blank for global streams (applies to all grades)",
    )
    name = models.CharField(max_length=100, help_text="Stream name (e.g., North, A)")

    class Meta:
        ordering = ['name']
        unique_together = ['school', 'name', 'grade']

    def __str__(self):
        if self.grade:
            return f"{self.name} ({self.grade.name})"
        return self.name
class Mark(SchoolOwnedModel):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='academic_marks')
    teacher = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    term = models.CharField(max_length=10, choices=[('Term 1', 'Term 1'), ('Term 2', 'Term 2'), ('Term 3', 'Term 3')])
    assessment_type = models.ForeignKey(Assessment, on_delete=models.CASCADE)
    subject = models.CharField(max_length=100)
    score = models.FloatField()
    max_score = models.FloatField(default=100)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('student', 'subject', 'term', 'assessment_type')

    def get_grade(self):
        perc = (self.score / self.max_score) * 100
        if perc >= 75: return 'EE'
        if perc >= 50: return 'ME'
        if perc >= 25: return 'AE'
        return 'BE'


class Mark(SchoolOwnedModel):
    student = models.ForeignKey('Student', on_delete=models.CASCADE, related_name='academic_marks')
    teacher = models.ForeignKey('User', on_delete=models.SET_NULL, null=True)
    term = models.CharField(max_length=20)
    assessment_type = models.ForeignKey('Assessment', on_delete=models.CASCADE)
    subject = models.CharField(max_length=100)
    score = models.FloatField()
    max_score = models.FloatField(default=100)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('student', 'subject', 'term', 'assessment_type')
