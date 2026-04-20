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
    admin_user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='owned_school',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.code})"


class TeacherProfile(models.Model):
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
    hired_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.subject}"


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
    admission_number = models.CharField(max_length=50, unique=True)
    class_name = models.CharField(max_length=100, blank=True)
    enrolled_at = models.DateTimeField(auto_now_add=True)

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
