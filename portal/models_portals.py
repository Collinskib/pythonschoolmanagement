"""Update blueprint v1.0 models — Assessment Schedule, Admission Portal,
Final Assessment Analysis. Tables get the portal_ prefix automatically."""
import uuid

from django.db import models
from django.utils import timezone

from .models import (
    SchoolOwnedModel, GradeDefinition, StreamDefinition, Subject,
    TeacherProfile, AcademicTerm, Student, User, OpsRole,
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


# ---------------------------------------------------------------------------
# LOGIN UPDATE BLUEPRINT v1.1 — PIN portals, Mwalimu Hub, document verification
# ---------------------------------------------------------------------------
from django.contrib.auth.hashers import check_password, make_password


class PortalAccount(SchoolOwnedModel):
    """PIN sign-in for a school-controlled role portal (blueprint "PortalUser").

    Wraps a SUPPORT_STAFF ``User`` whose ``SupportStaffProfile.ops_role`` grants
    the actual capabilities — the account only controls whether the PIN door
    is open."""
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        DISABLED = 'DISABLED', 'Disabled'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='portal_accounts')
    portal_role = models.CharField(max_length=20, choices=OpsRole.choices)
    pin_hash = models.CharField(max_length=128)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (('school', 'user'),)

    def set_pin(self, pin):
        self.pin_hash = make_password(str(pin))

    def check_pin(self, pin):
        return self.pin_hash and check_password(str(pin), self.pin_hash)

    def __str__(self):
        return f"{self.user.username} — {self.get_portal_role_display()} ({self.school.code})"


class HubMember(models.Model):
    """Mwalimu Hub member — a member of the public, not tied to a school."""
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending approval'
        APPROVED = 'APPROVED', 'Approved'
        SUSPENDED = 'SUSPENDED', 'Suspended'

    FEE = 100  # one-time Shs. 100 per the blueprint

    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(unique=True)
    pin_hash = models.CharField(max_length=128)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    payment_reference = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def set_pin(self, pin):
        self.pin_hash = make_password(str(pin))

    def check_pin(self, pin):
        return self.pin_hash and check_password(str(pin), self.pin_hash)

    @property
    def has_access(self):
        return self.status == self.Status.APPROVED and self.paid_at is not None

    def __str__(self):
        return f"{self.name} <{self.email}>"


def validate_pdf_upload(field_file):
    """Reject a damaged or truncated PDF upload.

    A truncated upload can still save a file row, but the browser PDF viewer
    then spins forever because the stream never parses — reported as
    'document does not open'. Catching it here surfaces a clear error at
    upload time instead."""
    from django.core.exceptions import ValidationError
    name = (getattr(field_file, 'name', '') or '').lower()
    if not field_file or not name.endswith('.pdf'):
        return
    try:
        head = field_file.read(5)
        field_file.seek(0)
    except (OSError, AttributeError):
        return
    if head != b'%PDF-':
        raise ValidationError(
            'That file is not a valid PDF — please re-upload it.')
    size = getattr(field_file, 'size', None)
    if size and size > 1024:
        try:
            field_file.seek(max(0, size - 1024))
            tail = field_file.read()
            field_file.seek(0)
        except (OSError, AttributeError):
            return
        if b'%%EOF' not in tail:
            raise ValidationError(
                'That PDF looks incomplete — please re-upload the full file.')


class HubResource(SchoolOwnedModel):
    """A learning resource published to the Mwalimu Hub — e.g. an online
    assessment, an uploaded document, or an external link the platform curates.
    Resources are platform-wide: school is kept only as provenance for
    papers a school published, never as an access scope."""
    school = models.ForeignKey('School', on_delete=models.CASCADE,
                               null=True, blank=True)

    class Source(models.TextChoices):
        ASSESSMENT = 'ASSESSMENT', 'Online assessment'
        DOCUMENT = 'DOCUMENT', 'Document'
        LINK = 'LINK', 'External link'

    class Category(models.TextChoices):
        CLASS_NOTES = 'CLASS_NOTES', 'Class notes'
        TOPIC_SUMMARY = 'TOPIC_SUMMARY', 'Topic summaries'
        SCHEME_OF_WORK = 'SCHEME_OF_WORK', 'Schemes of work'
        LESSON_PLAN = 'LESSON_PLAN', 'Lesson plans'
        CURRICULUM_DESIGN = 'CURRICULUM_DESIGN', 'Curriculum designs'
        ACTIVITY_SHEET = 'ACTIVITY_SHEET', 'Learner activity sheets'
        REVISION_NOTES = 'REVISION_NOTES', 'Revision notes'
        PRACTICAL_GUIDE = 'PRACTICAL_GUIDE', 'Practical lesson guides'
        TEACHER_REFERENCE = 'TEACHER_REFERENCE', 'Teacher reference materials'
        HOMEWORK = 'HOMEWORK', 'Homework exercises'
        RECORDED_LESSON = 'RECORDED_LESSON', 'Recorded lessons'
        VIDEO = 'VIDEO', 'Educational videos'
        AUDIO = 'AUDIO', 'Audio lessons'
        DEMO_VIDEO = 'DEMO_VIDEO', 'Demonstration videos'
        EXPERIMENT = 'EXPERIMENT', 'Practical experiments'
        PRESENTATION = 'PRESENTATION', 'Interactive presentations'
        POWERPOINT = 'POWERPOINT', 'PowerPoint lessons'
        ANIMATION = 'ANIMATION', 'Animated learning materials'
        DOCUMENTARY = 'DOCUMENTARY', 'Educational documentaries'
        TUTOR = 'TUTOR', 'Subject tutor'
        OTHER = 'OTHER', 'Other'

    MULTIMEDIA_CATEGORIES = frozenset({
        Category.RECORDED_LESSON, Category.VIDEO, Category.AUDIO,
        Category.DEMO_VIDEO, Category.EXPERIMENT, Category.PRESENTATION,
        Category.POWERPOINT, Category.ANIMATION, Category.DOCUMENTARY,
        Category.TUTOR,
    })

    title = models.CharField(max_length=160)
    description = models.CharField(max_length=300, blank=True)
    category = models.CharField(max_length=20, choices=Category.choices, blank=True)
    subject = models.CharField(max_length=60, blank=True,
                               help_text='e.g. Mathematics — blank means all subjects')
    grade = models.CharField(max_length=60, blank=True,
                             help_text='e.g. Grade 7 — blank means all grades')
    stream = models.CharField(max_length=60, blank=True,
                              help_text='e.g. East — blank means all streams')
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.LINK)
    url = models.CharField(max_length=300, blank=True)
    document = models.FileField(upload_to='hub_resources/', blank=True)
    assessment = models.ForeignKey('assessments.AssessmentPaper', on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='hub_resources')
    published_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-published_at']

    def clean(self):
        super().clean()
        if self.document and getattr(self.document, '_committed', True) is False:
            validate_pdf_upload(self.document)

    @property
    def is_multimedia(self):
        return self.category in self.MULTIMEDIA_CATEGORIES

    def __str__(self):
        return self.title


class HubMemberDocument(models.Model):
    """A document uploaded for Hub members — member blank means it goes to
    every subscribed (paid) member's Hub home."""
    member = models.ForeignKey(HubMember, on_delete=models.CASCADE,
                               null=True, blank=True, related_name='documents',
                               help_text='Leave blank to share with all subscribed members')
    title = models.CharField(max_length=160)
    file = models.FileField(upload_to='hub_member_docs/')
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']

    def clean(self):
        super().clean()
        if self.file and getattr(self.file, '_committed', True) is False:
            validate_pdf_upload(self.file)

    def __str__(self):
        who = self.member.name if self.member else 'All members'
        return f'{self.title} — {who}'


class VerifyToken(SchoolOwnedModel):
    """Public verification token stamped (QR + link) on official documents."""
    class DocType(models.TextChoices):
        TRANSCRIPT = 'transcript', 'Transcript'
        PROGRESS = 'progress', 'Progress report'
        ASSESSMENT_REPORT = 'assessment-report', 'Assessment report'

    doc_type = models.CharField(max_length=20, choices=DocType.choices)
    document_ref = models.CharField(max_length=40)   # e.g. student pk or batch ref
    label = models.CharField(max_length=200)          # e.g. "Jane Doe — Term 1 2026"
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=10, default='ACTIVE')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def verify_path(self):
        return f"/verify/{self.doc_type}/{self.token}/"


class VerifyLog(SchoolOwnedModel):
    """Audit row for every public verification lookup (link or QR)."""
    class Method(models.TextChoices):
        LINK = 'LINK', 'Link'
        QR = 'QR', 'QR code'

    token = models.ForeignKey(VerifyToken, on_delete=models.CASCADE, related_name='logs')
    method = models.CharField(max_length=4, choices=Method.choices, default=Method.LINK)
    result = models.CharField(max_length=10)          # AUTHENTIC / INVALID
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
