"""Update blueprint v1.0 models — Assessment Schedule, Admission Portal,
Final Assessment Analysis. Tables get the portal_ prefix automatically."""
from django.db import models
from django.utils import timezone

from .models import (
    SchoolOwnedModel, GradeDefinition, StreamDefinition, Subject,
    TeacherProfile, AcademicTerm, Student, User,
)


# ---------------------------------------------------------------------------
# ASSESSMENT SCHEDULE
# ---------------------------------------------------------------------------
class ExamSchedule(SchoolOwnedModel):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PUBLISHED = 'PUBLISHED', 'Published'

    name = models.CharField(max_length=120)  # e.g. "Midterm 2 Examination"
    schedule_type = models.CharField(max_length=20, default='ASSESSMENT')
    academic_term = models.ForeignKey(AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True)
    week_label = models.CharField(max_length=40, blank=True)  # e.g. "Week 6"
    grades = models.ManyToManyField(GradeDefinition, blank=True, related_name='exam_schedules')
    teachers_per_paper = models.PositiveSmallIntegerField(default=2)
    max_papers_per_day = models.PositiveSmallIntegerField(default=3)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class ExamDay(SchoolOwnedModel):
    schedule = models.ForeignKey(ExamSchedule, on_delete=models.CASCADE, related_name='days')
    date = models.DateField()
    blocked = models.BooleanField(default=False)
    week_label = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ['date']
        unique_together = (('schedule', 'date'),)

    def __str__(self):
        return f"{self.schedule.name} — {self.date}"


class ExamSession(SchoolOwnedModel):
    schedule = models.ForeignKey(ExamSchedule, on_delete=models.CASCADE, related_name='sessions')
    label = models.CharField(max_length=20)  # e.g. "8.00"
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order']

    def __str__(self):
        return self.label


class ExamPaper(SchoolOwnedModel):
    schedule = models.ForeignKey(ExamSchedule, on_delete=models.CASCADE, related_name='papers')
    day = models.ForeignKey(ExamDay, on_delete=models.CASCADE, related_name='papers')
    session = models.ForeignKey(ExamSession, on_delete=models.CASCADE, related_name='papers')
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE)
    # Nullable for custom papers that don't map to a Subject (e.g.
    # "English Paper 1") — name then lives in custom_name.
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, null=True, blank=True)
    custom_name = models.CharField(max_length=120, blank=True)
    teachers = models.ManyToManyField(TeacherProfile, blank=True, through='ExamPaperTeacher', related_name='exam_papers')

    class Meta:
        ordering = ['day__date', 'session__order']
        unique_together = (('schedule', 'day', 'session', 'grade'),)

    @property
    def display_name(self):
        if self.custom_name:
            return self.custom_name
        if self.subject_id:
            return getattr(self.subject, 'code', None) or self.subject.name
        return 'Paper'


class ExamPaperTeacher(SchoolOwnedModel):
    class Role(models.TextChoices):
        SUPERVISOR = 'SUPERVISOR', 'Supervisor'
        INVIGILATOR = 'INVIGILATOR', 'Invigilator'

    paper = models.ForeignKey(ExamPaper, on_delete=models.CASCADE, related_name='paper_teachers')
    teacher = models.ForeignKey(TeacherProfile, on_delete=models.CASCADE)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.INVIGILATOR)

    class Meta:
        unique_together = (('paper', 'teacher'),)


# ---------------------------------------------------------------------------
# ADMISSION PORTAL
# ---------------------------------------------------------------------------
class AdmissionEnquiry(SchoolOwnedModel):
    class Status(models.TextChoices):
        NEW = 'NEW', 'New'
        FORM_ISSUED = 'FORM_ISSUED', 'Form issued'
        APPLIED = 'APPLIED', 'Applied'
        ADMITTED = 'ADMITTED', 'Admitted'
        CLOSED = 'CLOSED', 'Closed'

    learner_name = models.CharField(max_length=150)
    guardian_name = models.CharField(max_length=150)
    guardian_phone = models.CharField(max_length=30)
    grade_sought = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    form_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.learner_name} ({self.get_status_display()})"


class AdmissionApplication(SchoolOwnedModel):
    class Status(models.TextChoices):
        NEW = 'NEW', 'New'
        APPLIED = 'APPLIED', 'Applied'
        APPROVED = 'APPROVED', 'Approved'
        OFFERED = 'OFFERED', 'Offered'
        ACCEPTED = 'ACCEPTED', 'Accepted'
        ADMITTED = 'ADMITTED', 'Admitted'
        WAITING = 'WAITING', 'Waiting list'
        DECLINED = 'DECLINED', 'Declined'
        WITHDRAWN = 'WITHDRAWN', 'Withdrawn'

    enquiry = models.ForeignKey(AdmissionEnquiry, on_delete=models.SET_NULL, null=True, blank=True, related_name='applications')
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, choices=Student.GENDER_CHOICES, blank=True)
    guardian_name = models.CharField(max_length=150)
    guardian_phone = models.CharField(max_length=30)
    guardian_email = models.EmailField(blank=True)
    grade_sought = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    stream_sought = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    photo = models.ImageField(upload_to='admission_photos/', null=True, blank=True)
    sibling_admission_no = models.CharField(max_length=30, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def __str__(self):
        return f"{self.full_name} — {self.get_status_display()}"


class ApplicantDocument(SchoolOwnedModel):
    application = models.ForeignKey(AdmissionApplication, on_delete=models.CASCADE, related_name='documents')
    doc_type = models.CharField(max_length=60)  # birth cert, report card, photo…
    file = models.FileField(upload_to='admission_docs/')
    verified = models.BooleanField(default=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)


class AdmissionDecision(SchoolOwnedModel):
    application = models.ForeignKey(AdmissionApplication, on_delete=models.CASCADE, related_name='decisions')
    outcome = models.CharField(max_length=10, choices=AdmissionApplication.Status.choices)
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    decided_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-decided_at']


class AdmissionLetter(SchoolOwnedModel):
    application = models.ForeignKey(AdmissionApplication, on_delete=models.CASCADE, related_name='letters')
    ref_no = models.CharField(max_length=40, unique=True)
    pdf_file = models.FileField(upload_to='admission_letters/', null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.ref_no


class GradeCapacity(SchoolOwnedModel):
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE)
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE, null=True, blank=True)
    seats = models.PositiveIntegerField(default=40)

    class Meta:
        unique_together = (('school', 'grade', 'stream'),)


class AdmissionTransfer(SchoolOwnedModel):
    """One-way gateway: an accepted applicant becomes a real Student row."""
    application = models.OneToOneField(AdmissionApplication, on_delete=models.CASCADE, related_name='transfer')
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name='admission_transfer')
    transferred_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    transferred_at = models.DateTimeField(auto_now_add=True)


# ---------------------------------------------------------------------------
# FINAL ASSESSMENT ANALYSIS  (KNEC eight-level scale)
# ---------------------------------------------------------------------------
FINAL_LEVELS = [
    ('EE1', 8, 90, 100, 'Exceptional'),
    ('EE2', 7, 75, 89, 'Very good'),
    ('ME1', 6, 58, 74, 'Good'),
    ('ME2', 5, 41, 57, 'Fair'),
    ('AE1', 4, 31, 40, 'Needs improvement'),
    ('AE2', 3, 21, 30, 'Below average'),
    ('BE1', 2, 11, 20, 'Well below average'),
    ('BE2', 1, 1, 10, 'Minimal'),
]
LEVEL_POINTS = {lv: pts for lv, pts, *_ in FINAL_LEVELS}
LEVEL_CHOICES = [(lv, lv) for lv, *_ in FINAL_LEVELS]


def level_from_score(pct):
    """Convert a percentage to the KNEC eight-level code."""
    for lv, _pts, lo, hi, _label in FINAL_LEVELS:
        if lo <= pct <= hi:
            return lv
    return 'EE1' if pct > 100 else 'BE2'


class FinalExamSetup(SchoolOwnedModel):
    class Exam(models.TextChoices):
        KPSEA = 'KPSEA', 'KPSEA — end of Grade 6'
        KJSEA = 'KJSEA', 'KJSEA — end of Grade 9'
        KSSEA = 'KSSEA', 'KSSEA — end of Grade 12'

    exam_type = models.CharField(max_length=10, choices=Exam.choices)
    year = models.PositiveIntegerField(default=2026)
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE)
    name = models.CharField(max_length=120, blank=True)
    subjects = models.ManyToManyField(Subject, blank=True, related_name='final_exam_setups')

    class Meta:
        ordering = ['-year', 'exam_type']

    @property
    def max_points(self):
        return 8 * max(self.subjects.count(), 1)

    def __str__(self):
        return self.name or f"{self.exam_type} {self.year}"


class ResultBatch(SchoolOwnedModel):
    class Source(models.TextChoices):
        MANUAL = 'MANUAL', 'Manual entry'
        EXCEL = 'EXCEL', 'Excel / CSV upload'
        UPLOAD = 'UPLOAD', 'PDF / photo upload'

    setup = models.ForeignKey(FinalExamSetup, on_delete=models.CASCADE, related_name='batches')
    label = models.CharField(max_length=120)  # e.g. "KJSEA 2026 results"
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.label


class LearnerFinalResult(SchoolOwnedModel):
    batch = models.ForeignKey(ResultBatch, on_delete=models.CASCADE, related_name='results')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='final_results')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    level = models.CharField(max_length=3, choices=LEVEL_CHOICES)
    points = models.PositiveSmallIntegerField()
    score = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)

    class Meta:
        unique_together = (('batch', 'student', 'subject'),)
        ordering = ['subject__name']

    def save(self, *args, **kwargs):
        self.points = LEVEL_POINTS.get(self.level, 1)
        super().save(*args, **kwargs)
