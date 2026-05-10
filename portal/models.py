import random
import string
import os
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.utils.text import slugify
from django.core.validators import MinValueValidator, MaxValueValidator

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
    
    # Temporary storage for setup credentials (cleared after first successful dashboard entry)
    temp_admin_username = models.CharField(max_length=100, null=True, blank=True)
    temp_admin_password = models.CharField(max_length=100, null=True, blank=True)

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

# ----------------------------------------------------------------------
# 3. Academic Structure
# ----------------------------------------------------------------------
class GradeCategory(models.Model):
    name = models.CharField(max_length=50) # e.g. "Junior Secondary"
    code = models.CharField(max_length=20, unique=True) # e.g. "JSS"

    def __str__(self):
        return self.name

class GradeDefinition(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g., "Grade 7"
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    sequence = models.IntegerField(default=0) # For ordering PP1 -> Grade 12
    category = models.ForeignKey(GradeCategory, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ['sequence']

    def __str__(self):
        return self.name


    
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
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    admission_number = models.CharField(max_length=50, unique=True)
    assessment_number = models.CharField(max_length=50, blank=True, null=True)
    # Linked to both for easier filtering, though Stream->Grade also works
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE)
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    photo = models.ImageField(upload_to='student_photos/', null=True, blank=True)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"

    def get_performance_level(self):
        from django.db.models import Avg
        avg = Mark.objects.filter(student=self).aggregate(Avg('score'))['score__avg']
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
        ('CBC', 'CBC'),
        ('844', '8-4-4'),
    ]
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, blank=True)
    system = models.CharField(max_length=10, choices=SYSTEM_CHOICES, default='CBC')
    grade_categories = models.ManyToManyField(GradeCategory, related_name='subjects')
    requires_lab = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.name} ({self.system})"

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
        if not self.user_id or not self.user.username:
            # 1. Create a clean username: firstname.lastname@schoolcode
            clean_name = f"{self.first_name.lower()}.{self.last_name.lower()}"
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
    score = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(100)])
    date_modified = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.student.last_name} - {self.subject.name} - {self.score}/{self.max_score}"

class GradeScale(SchoolOwnedModel):
    grade_letter = models.CharField(max_length=5) # e.g., A, B, C
    min_score = models.FloatField()
    max_score = models.FloatField()

    def __str__(self):
        return f"{self.grade_letter} ({self.min_score}-{self.max_score})"

# ----------------------------------------------------------------------
# 7. Assessment Settings
# ----------------------------------------------------------------------
class Assessment(SchoolOwnedModel):
    class Type(models.TextChoices):
        ALL_CLASSES = "ALL", "All Classes"
        SPECIFIC_CLASSES = "SPECIFIC", "Specific Classes"

    name = models.CharField(max_length=100) # e.g. "Term 1 CAT 1"
    type = models.CharField(max_length=10, choices=Type.choices, default=Type.ALL_CLASSES)
    applicable_grades = models.ManyToManyField(GradeDefinition, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class SubjectAssignment(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='assignments')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE)
    lessons_per_week = models.PositiveIntegerField(default=5)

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
    school = models.OneToOneField(School, on_delete=models.CASCADE, related_name='branding')
    logo = models.ImageField(upload_to='logos/', null=True, blank=True)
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
            self.student_fee.amount_paid += self.amount
            self.student_fee.update_status()

    def __str__(self):
        return f"{self.student_fee.student.first_name} - {self.amount} via {self.method}"

# ----------------------------------------------------------------------
# 12. Timetabling
# ----------------------------------------------------------------------
class TimetablePeriod(SchoolOwnedModel):
    name = models.CharField(max_length=50) # e.g. "Lesson 1", "Morning Break"
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_break = models.BooleanField(default=False)
    sequence = models.IntegerField(default=0) # For ordering periods in the day
    categories = models.ManyToManyField(GradeCategory, related_name='periods', blank=True)

    class Meta:
        ordering = ['sequence', 'start_time']

    def __str__(self):
        return f"{self.name} ({self.start_time}-{self.end_time})"

class Location(SchoolOwnedModel):
    name = models.CharField(max_length=100) # e.g. "Lab 1", "Science Lab"
    is_lab = models.BooleanField(default=False)

    def __str__(self):
        return self.name

class TimetableEntry(SchoolOwnedModel):
    class Day(models.TextChoices):
        MONDAY = "MON", "Monday"
        TUESDAY = "TUE", "Tuesday"
        WEDNESDAY = "WED", "Wednesday"
        THURSDAY = "THU", "Thursday"
        FRIDAY = "FRI", "Friday"
        SATURDAY = "SAT", "Saturday"
        SUNDAY = "SUN", "Sunday"

    day = models.CharField(max_length=3, choices=Day.choices)
    period = models.ForeignKey(TimetablePeriod, on_delete=models.CASCADE, related_name='entries')
    assignment = models.ForeignKey(SubjectAssignment, on_delete=models.CASCADE, related_name='timetable_entries', null=True, blank=True)
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='entries')
    
    # Redundant but helpful for quick filtering
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE, related_name='timetable_entries')

    class Meta:
        unique_together = ('day', 'period', 'stream', 'school')

    def __str__(self):
        return f"{self.day} - {self.period.name} - {self.stream}"

class TeacherAvailability(SchoolOwnedModel):
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE, related_name='availability')
    day = models.CharField(max_length=3, choices=TimetableEntry.Day.choices)
    period = models.ForeignKey(TimetablePeriod, on_delete=models.CASCADE)
    is_available = models.BooleanField(default=False) # False means "Unavailable"

    class Meta:
        unique_together = ('teacher', 'day', 'period', 'school')

    def __str__(self):
        return f"{self.teacher.first_name} - {self.day} - {self.period.name} (Unavailable)"
