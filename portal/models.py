import re
from django.db import models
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
        CLASS_TEACHER = 'CLASS_TEACHER', 'Class Teacher'
        TEACHER = 'TEACHER', 'Teacher'
        HEAD_OF_INSTITUTION = 'HEAD_OF_INSTITUTION', 'Head of Institution'
        PRINCIPAL = 'PRINCIPAL', 'Principal'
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

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.get_position_display()}"


class Student(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='student_profile',
        limit_choices_to={'role': User.Role.STUDENT},
    )
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name='students',
    )
    admission_number = models.CharField(max_length=50)  # Removed unique=True to allow per-school uniqueness logic
    class_name = models.CharField(max_length=100, blank=True)
    enrolled_at = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def generate_admission_number(school):
        """
        Generates the next admission number for a specific school.
        Logic: Find max existing int admission_number for school, add 1.
        Start at 1001 if no students exist.
        """
        # Filter students belonging to this school
        school_students = Student.objects.filter(school=school)
        
        max_adm_no = 0
        
        # Iterate to find the highest numeric admission number
        # We handle potential non-numeric legacy data gracefully by ignoring them
        for student in school_students:
            if student.admission_number:
                try:
                    # Try to convert directly first
                    num = int(student.admission_number)
                    if num > max_adm_no:
                        max_adm_no = num
                except ValueError:
                    # If it contains letters, try to extract digits
                    digits = re.sub(r'[^0-9]', '', student.admission_number)
                    if digits:
                        num = int(digits)
                        if num > max_adm_no:
                            max_adm_no = num
                            
        return str(max_adm_no + 1)

    def save(self, *args, **kwargs):
        # Auto-generate admission number if missing and school is set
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
