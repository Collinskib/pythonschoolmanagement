import re
from django.db import models
from django.db.models import Max
from django.contrib.auth.models import AbstractUser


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


class TeacherProfile(models.Model):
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
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name='teacher_profiles',
    )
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

    # Seniority order for sorting (auto‑set on save)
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


# portal/models.py (relevant parts)
class Student(models.Model):
    admission_number = models.CharField(max_length=50)   # per‑school numeric (stored as string)
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    # portal/models.py – add to Student class
    indiscipline_notes = models.TextField(blank=True, help_text="Record any behavioural issues")

    @staticmethod
    def generate_admission_number(school):
        # Find highest numeric admission number for this school
        max_adm = Student.objects.filter(school=school).aggregate(Max('admission_number'))['admission_number__max']
        if max_adm is None:
            return "1001"
        # Extract numeric part (in case there are letters)
        digits = re.sub(r'[^0-9]', '', max_adm)
        return str(int(digits) + 1) if digits else "1001"

    def save(self, *args, **kwargs):
        if not self.admission_number and self.school_id:
            self.admission_number = self.generate_admission_number(self.school)
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.admission_number})"


class Grade(models.Model):
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='grades',
    )
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name='grades',
    )
    subject = models.CharField(max_length=120)
    marks = models.PositiveSmallIntegerField()
    term = models.CharField(max_length=50, default='Term 1')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', 'subject']

    def __str__(self):
        return f"{self.student} - {self.subject}: {self.marks}"


class Attendance(models.Model):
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
    school = models.ForeignKey(
        School,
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


class GradeDefinition(models.Model):
    """Defines available grades/classes for a school (e.g., Grade 7, Form 3)."""
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name='grade_definitions',
    )
    name = models.CharField(max_length=100, help_text="Grade name (e.g., Grade 7, Form 3)")
    curriculum = models.CharField(
        max_length=20,
        choices=[('CBC', 'CBC'), ('8-4-4', '8-4-4'), ('CUSTOM', 'Custom')],
        default='CUSTOM',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        unique_together = ['school', 'name']

    def __str__(self):
        return f"{self.name} ({self.get_curriculum_display()})"


class Stream(models.Model):
    """Defines streams/divisions within a grade (e.g., North, South, A, B)."""
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name='streams',
    )
    grade = models.ForeignKey(
        GradeDefinition,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='streams',
        help_text="Leave blank for global streams (applies to all grades)",
    )
    name = models.CharField(max_length=100, help_text="Stream name (e.g., North, A)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        unique_together = ['school', 'name', 'grade']

    def __str__(self):
        if self.grade:
            return f"{self.name} ({self.grade.name})"
        return self.name