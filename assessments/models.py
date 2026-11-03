import re

from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

from portal.models import (
    GradeDefinition, School, StreamDefinition, Subject, User,
)


class AssessmentsSchoolModel(models.Model):
    """Local equivalent of SchoolOwnedModel (mirrors elections.ElectionSchoolModel)."""
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


TERM_CHOICES = [
    ('TERM_1', 'Term 1'),
    ('TERM_2', 'Term 2'),
    ('TERM_3', 'Term 3'),
]


# ----------------------------------------------------------------------
# 1. Question bank
# ----------------------------------------------------------------------
class Question(models.Model):
    """A banked assessment item tagged to subject, grade and CBC strand/topic.

    ``school=None`` marks a centrally curated Mwalimu Ease library question,
    visible (read-only) to every school.
    """

    class Type(models.TextChoices):
        MCQ = 'MCQ', 'Multiple Choice'
        TRUE_FALSE = 'TRUE_FALSE', 'True / False'
        MATCHING = 'MATCHING', 'Matching'
        SHORT_ANSWER = 'SHORT_ANSWER', 'Short Answer'
        STRUCTURED = 'STRUCTURED', 'Structured'
        ESSAY = 'ESSAY', 'Essay'

    OBJECTIVE_TYPES = (
        Type.MCQ.value, Type.TRUE_FALSE.value,
        Type.MATCHING.value, Type.SHORT_ANSWER.value,
    )

    class Difficulty(models.TextChoices):
        EASY = 'EASY', 'Easy'
        MEDIUM = 'MEDIUM', 'Medium'
        HARD = 'HARD', 'Hard'

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        APPROVED = 'APPROVED', 'Approved'
        ARCHIVED = 'ARCHIVED', 'Archived'

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, null=True, blank=True,
        help_text='Blank = central Mwalimu Ease library question (read-only).',
    )
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='bank_questions')
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, related_name='bank_questions')
    qtype = models.CharField(max_length=15, choices=Type.choices)
    text = models.TextField(help_text='Question body / stem')
    options = models.JSONField(default=list, blank=True, help_text='MCQ answer options (list of strings)')
    correct_option = models.PositiveSmallIntegerField(null=True, blank=True, help_text='MCQ: index into options')
    correct_bool = models.BooleanField(null=True, blank=True, help_text='TRUE_FALSE: the correct answer')
    pairs = models.JSONField(default=list, blank=True, help_text='MATCHING: [{"left": ..., "right": ...}]')
    accepted_answers = models.JSONField(default=list, blank=True, help_text='SHORT_ANSWER: exact-match answers')
    expected_answer = models.TextField(
        blank=True,
        help_text='Marking-scheme content: model answer, working or rubric (also used for structured/essay).',
    )
    marks = models.DecimalField(max_digits=5, decimal_places=1, default=1)
    difficulty = models.CharField(max_length=10, choices=Difficulty.choices, default=Difficulty.MEDIUM)
    strand = models.CharField(max_length=120, blank=True)
    topic = models.CharField(max_length=120, blank=True)
    term = models.CharField(max_length=10, choices=TERM_CHOICES, blank=True, help_text='Best-fit term; blank = any')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.APPROVED)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['subject__name', 'topic', 'pk']

    def __str__(self):
        return f'[{self.get_qtype_display()}] {self.text[:70]}'

    @property
    def is_objective(self):
        return self.qtype in self.OBJECTIVE_TYPES

    @property
    def is_central(self):
        return self.school_id is None

    @property
    def correct_answer_text(self):
        """Human-readable correct answer, used in marking-scheme previews."""
        if self.qtype == self.Type.MCQ:
            if self.correct_option is not None and self.correct_option < len(self.options):
                return self.options[self.correct_option]
            return ''
        if self.qtype == self.Type.TRUE_FALSE:
            if self.correct_bool is None:
                return ''
            return 'True' if self.correct_bool else 'False'
        if self.qtype == self.Type.SHORT_ANSWER:
            return ' / '.join(str(a) for a in self.accepted_answers)
        if self.qtype == self.Type.MATCHING:
            return ' ; '.join(f"{p.get('left', '')} → {p.get('right', '')}" for p in self.pairs)
        return self.expected_answer


# ----------------------------------------------------------------------
# 2. Assessment paper (a composed test)
# ----------------------------------------------------------------------
def _subject_code(subject):
    code = re.sub(r'[^A-Z0-9]', '', (subject.code or '').upper())
    if code:
        return code[:6]
    name = re.sub(r'[^A-Z]', '', (subject.name or '').upper())
    return (name[:3] or 'GEN')


def _grade_code(grade):
    m = re.search(r'(\d+)', grade.name or '')
    if m:
        return f'G{int(m.group(1))}'
    return re.sub(r'[^A-Z0-9]', '', (grade.name or 'X').upper())[:4] or 'GX'


def _term_code(term):
    return {'TERM_1': 'T1', 'TERM_2': 'T2', 'TERM_3': 'T3'}.get(term, 'TX')


class AssessmentPaper(AssessmentsSchoolModel):
    """A test composed from the question bank (or from scratch).

    ``paper_code`` follows the blueprint format ME-[Subject]-[Grade]-[Term]-[Version],
    unique per school.
    """

    class Type(models.TextChoices):
        CAT = 'CAT', 'CAT'
        MID_TERM = 'MID_TERM', 'Mid Term'
        END_TERM = 'END_TERM', 'End of Term'
        MOCK = 'MOCK', 'Mock'
        PRACTICE = 'PRACTICE', 'Practice'

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        IN_REVIEW = 'IN_REVIEW', 'In Review'
        PUBLISHED = 'PUBLISHED', 'Published'
        CLOSED = 'CLOSED', 'Closed'

    DEFAULT_INSTRUCTIONS = (
        '1. Answer ALL questions in the spaces provided.\n'
        '2. Show all your working clearly.\n'
        '3. Calculators are not allowed.'
    )

    title = models.CharField(max_length=150)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='papers')
    grade = models.ForeignKey(GradeDefinition, on_delete=models.CASCADE, related_name='papers')
    term = models.CharField(max_length=10, choices=TERM_CHOICES, default='TERM_1')
    academic_year = models.IntegerField(default=2026)
    type = models.CharField(max_length=10, choices=Type.choices, default=Type.CAT)
    duration_minutes = models.PositiveIntegerField(default=60)
    instructions = models.TextField(blank=True, default=DEFAULT_INSTRUCTIONS)
    version = models.CharField(max_length=5, default='A', help_text='Paper version letter, e.g. A or B')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    paper_code = models.CharField(max_length=40, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_papers')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_papers')
    review_note = models.CharField(max_length=255, blank=True,
                                   help_text='Moderator comment when a paper is returned for revision')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['school', 'paper_code'], name='unique_paper_code_per_school'),
        ]

    def __str__(self):
        return f'{self.title} ({self.paper_code or "unassigned"})'

    def save(self, *args, **kwargs):
        if not self.paper_code and self.subject_id and self.grade_id:
            self.paper_code = self._generate_paper_code()
        super().save(*args, **kwargs)

    def _generate_paper_code(self):
        base = f'ME-{_subject_code(self.subject)}-{_grade_code(self.grade)}-{_term_code(self.term)}-{self.version or "A"}'
        code, n = base, 2
        while AssessmentPaper.objects.filter(school=self.school, paper_code=code).exclude(pk=self.pk).exists():
            code = f'{base}{n}'
            n += 1
        return code

    @property
    def scheme_code(self):
        return f'{self.paper_code}-MS' if self.paper_code else ''

    @property
    def question_count(self):
        return self.items.count()

    @property
    def total_marks(self):
        return self.items.aggregate(t=models.Sum('marks'))['t'] or 0

    @property
    def is_editable(self):
        return self.status in (self.Status.DRAFT, self.Status.IN_REVIEW)


class PaperSection(AssessmentsSchoolModel):
    paper = models.ForeignKey(AssessmentPaper, on_delete=models.CASCADE, related_name='sections')
    title = models.CharField(max_length=120)
    instructions = models.CharField(max_length=255, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'pk']

    def __str__(self):
        return f'{self.title} ({self.paper.title})'


class PaperItem(models.Model):
    """A question placed on a paper, inside a section, at a position."""
    paper = models.ForeignKey(AssessmentPaper, on_delete=models.CASCADE, related_name='items')
    section = models.ForeignKey(PaperSection, on_delete=models.SET_NULL, null=True, blank=True, related_name='items')
    question = models.ForeignKey(Question, on_delete=models.PROTECT, related_name='paper_items')
    order = models.PositiveIntegerField(default=0)
    marks = models.DecimalField(max_digits=5, decimal_places=1, default=1)

    class Meta:
        ordering = ['order', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['paper', 'question'], name='unique_question_per_paper'),
        ]

    def __str__(self):
        return f'{self.paper.paper_code} Q{self.order}'


class PaperAssignment(AssessmentsSchoolModel):
    """Publishes a paper to a stream for a sitting window (used by the exam
    engine in a later phase; created now by the builder's assign step)."""
    paper = models.ForeignKey(AssessmentPaper, on_delete=models.CASCADE, related_name='assignments')
    stream = models.ForeignKey(StreamDefinition, on_delete=models.CASCADE, related_name='paper_assignments')
    exam_link = models.ForeignKey(
        'ExamLink', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='assignments',
        help_text='Set when this assignment was generated by an Exam Link.',
    )
    open_at = models.DateTimeField()
    close_at = models.DateTimeField()
    max_attempts = models.PositiveSmallIntegerField(default=1)
    shuffle_questions = models.BooleanField(default=True)
    shuffle_options = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-open_at']

    def __str__(self):
        return f'{self.paper.paper_code} → {self.stream}'

    @property
    def window_status(self):
        now = timezone.now()
        if now < self.open_at:
            return 'UPCOMING'
        if now > self.close_at:
            return 'CLOSED'
        return 'OPEN'


def generate_exam_pin():
    """5-digit numeric PIN for learner sign-in (blueprint: admission no + PIN)."""
    import secrets
    return f'{secrets.randbelow(100000):05d}'


class AssessmentModerator(AssessmentsSchoolModel):
    """A teacher designated by the school admin to approve papers
    (blueprint phase 1: teacher creates → HOD/moderator approves → published).
    Admins can always moderate; this grants the right to ordinary teachers."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='moderator_grants')
    added_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['school', 'user'], name='unique_moderator_per_school'),
        ]

    def __str__(self):
        return f'{self.user} moderates {self.school}'


def user_can_moderate(user):
    """Admins always moderate; teachers need a school moderator grant."""
    if not user.is_authenticated:
        return False
    if user.role == User.Role.ADMIN:
        return True
    return AssessmentModerator.objects.filter(school=user.school, user=user).exists()


# ----------------------------------------------------------------------
# 3. Exam engine (blueprint phase 2)
# ----------------------------------------------------------------------
class ExamGrant(AssessmentsSchoolModel):
    """Teacher-granted exception for one learner on one assignment —
    extra attempt(s) or extra time, with a recorded reason (blueprint §7)."""
    assignment = models.ForeignKey(PaperAssignment, on_delete=models.CASCADE, related_name='grants')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE, related_name='exam_grants')
    extra_attempts = models.PositiveSmallIntegerField(default=0)
    extra_minutes = models.PositiveSmallIntegerField(default=0)
    reason = models.CharField(max_length=255)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['assignment', 'student'], name='unique_grant_per_learner'),
        ]

    def __str__(self):
        return f'Grant {self.student.admission_number}: +{self.extra_attempts} attempts, +{self.extra_minutes} min'


class ExamAttempt(AssessmentsSchoolModel):
    """One learner's sitting of an assigned paper.

    The server owns the clock: ``deadline`` is fixed at start time
    (start + paper duration + granted extra minutes), so device-side
    manipulation cannot extend the exam.
    """

    class Status(models.TextChoices):
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        SUBMITTED = 'SUBMITTED', 'Submitted (awaiting marking)'
        MARKED = 'MARKED', 'Marked'
        RELEASED = 'RELEASED', 'Results Released'

    assignment = models.ForeignKey(PaperAssignment, on_delete=models.CASCADE, related_name='attempts')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE, related_name='exam_attempts')
    attempt_no = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IN_PROGRESS)
    started_at = models.DateTimeField(default=timezone.now)
    deadline = models.DateTimeField(help_text='Server-computed submit-by time')
    submitted_at = models.DateTimeField(null=True, blank=True)
    auto_submitted = models.BooleanField(default=False, help_text='Submitted by the timer, not the learner')
    score = models.DecimalField(max_digits=6, decimal_places=1, default=0)
    released_at = models.DateTimeField(null=True, blank=True)

    # Shuffled presentation order decided once at start, stored so resume is stable.
    question_order = models.JSONField(default=list, help_text='PaperItem ids in display order')
    option_order = models.JSONField(default=dict, blank=True,
                                    help_text='{item_id: [display-order original indices]} for MCQ / matching right side')

    # Integrity signals
    tab_switches = models.PositiveSmallIntegerField(default=0)
    start_ip = models.GenericIPAddressField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    second_device = models.BooleanField(
        default=False,
        help_text='Attempt was resumed from a different IP/device (exam-link PIN reuse).',
    )
    # Uploaded-paper sittings: the learner's photographed/ scanned written work.
    work_upload = models.FileField(upload_to='exam_work/', null=True, blank=True)

    class Meta:
        ordering = ['student__admission_number', 'attempt_no']
        constraints = [
            models.UniqueConstraint(fields=['assignment', 'student', 'attempt_no'], name='unique_attempt_number'),
        ]

    def __str__(self):
        return f'{self.student.admission_number} attempt {self.attempt_no} on {self.assignment.paper.paper_code}'

    @property
    def is_open(self):
        return self.status == self.Status.IN_PROGRESS and timezone.now() <= self.deadline

    @property
    def seconds_left(self):
        return max(0, int((self.deadline - timezone.now()).total_seconds()))

    @property
    def pending_marks_count(self):
        return self.responses.filter(needs_marking=True, marks_awarded__isnull=True).count()

    def recompute_score(self):
        self.score = self.responses.aggregate(t=models.Sum('marks_awarded'))['t'] or 0
        return self.score


class PaperDownload(AssessmentsSchoolModel):
    """Audit record for every generated paper/scheme file (blueprint §8:
    every download is logged so a leaked scheme traces back to the account)."""

    class Kind(models.TextChoices):
        PAPER = 'PAPER', 'Question paper'
        SCHEME = 'SCHEME', 'Marking scheme'
        BOTH = 'BOTH', 'Paper + scheme (zip)'

    class Format(models.TextChoices):
        PDF = 'PDF', 'PDF'
        DOCX = 'DOCX', 'Word'

    paper = models.ForeignKey(AssessmentPaper, on_delete=models.CASCADE, related_name='downloads')
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='paper_downloads')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    format = models.CharField(max_length=5, choices=Format.choices)
    grayscale = models.BooleanField(default=False)
    watermark_id = models.CharField(max_length=20, db_index=True,
                                    help_text='Unique code embedded in the scheme watermark, e.g. DL-7X4K2')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.watermark_id} {self.paper.paper_code} {self.kind} by {self.user}'

    @staticmethod
    def new_watermark_id():
        import secrets
        return 'DL-' + ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(5))


class ExamResponse(models.Model):
    """A learner's answer to one paper item, autosaved as they work."""

    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name='responses')
    item = models.ForeignKey(PaperItem, on_delete=models.CASCADE, related_name='responses')
    data = models.JSONField(default=dict, help_text='Answer payload keyed by question type')
    is_flagged = models.BooleanField(default=False)
    marks_awarded = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    needs_marking = models.BooleanField(default=False, help_text='Subjective item awaiting teacher marks')
    marker_comment = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['attempt', 'item'], name='unique_response_per_item'),
        ]

    def __str__(self):
        return f'{self.attempt} Q{self.item.order}'


# ----------------------------------------------------------------------
# 6. Exam links (upgrade blueprint §1): secret link + unique PIN per learner
# ----------------------------------------------------------------------
def generate_link_token():
    """Secret exam-link token like 'k7Xp-92QmA' (two 4-char groups)."""
    import secrets
    import string
    alphabet = string.ascii_letters + string.digits
    group = lambda: ''.join(secrets.choice(alphabet) for _ in range(4))
    return f'{group()}-{group()}'


def generate_link_pin():
    """6-digit numeric PIN for exam links (blueprint: no easy repeats —
    sequential/trivial values are filtered out)."""
    import secrets
    while True:
        pin = f'{secrets.randbelow(1000000):06d}'
        if pin in ('000000', '123456', '654321', '111111', '222222', '999999'):
            continue
        digits = [int(c) for c in pin]
        if all(digits[i] + 1 == digits[i + 1] for i in range(5)):
            continue  # straight run e.g. 123456
        return pin


class ExamLink(AssessmentsSchoolModel):
    """One shareable exam link: a paper (bank or uploaded file), a sitting
    window and one unique PIN per learner in the scoped streams."""

    class AnswerMode(models.TextChoices):
        ONLINE = 'ONLINE', 'Answer online (bank paper)'
        ANSWER_SHEET = 'ANSWER_SHEET', 'Uploaded paper + numbered answer boxes'
        PHOTO_UPLOAD = 'PHOTO_UPLOAD', 'Uploaded paper + photo of written work'

    class Status(models.TextChoices):
        SCHEDULED = 'SCHEDULED', 'Scheduled'
        LIVE = 'LIVE', 'Live'
        PAUSED = 'PAUSED', 'Paused'
        CLOSED = 'CLOSED', 'Closed'

    title = models.CharField(max_length=150)
    paper = models.ForeignKey(
        AssessmentPaper, on_delete=models.CASCADE, related_name='exam_links',
        help_text='The paper learners sit (auto-built for uploaded files).',
    )
    source_file = models.FileField(
        upload_to='exam_sources/', null=True, blank=True,
        help_text='Uploaded paper file (PDF, Word or image) shown to learners.',
    )
    answer_mode = models.CharField(max_length=15, choices=AnswerMode.choices,
                                   default=AnswerMode.ONLINE)
    answer_count = models.PositiveSmallIntegerField(
        default=0, help_text='ANSWER_SHEET mode: number of numbered answer boxes.')
    marks_each = models.DecimalField(
        max_digits=5, decimal_places=1, default=5,
        help_text='ANSWER_SHEET/PHOTO_UPLOAD mode: marks per numbered box.')

    streams = models.ManyToManyField(StreamDefinition, related_name='exam_links')
    token = models.CharField(max_length=24, unique=True, default=generate_link_token)

    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    late_join_full_duration = models.BooleanField(
        default=False,
        help_text='Unchecked: late joiners get only the time remaining to close.')
    shuffle_questions = models.BooleanField(default=True)
    shuffle_options = models.BooleanField(default=True)
    hide_results = models.BooleanField(
        default=True,
        help_text='Hide scores until the teacher releases results.')

    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.SCHEDULED)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} (/exam/{self.token})'

    @property
    def live_status(self):
        """Effective status: stored PAUSED/CLOSED wins, otherwise the window decides."""
        if self.status in (self.Status.PAUSED, self.Status.CLOSED):
            return self.status
        now = timezone.now()
        if now < self.opens_at:
            return self.Status.SCHEDULED
        if now > self.closes_at:
            return self.Status.CLOSED
        return self.Status.LIVE

    @property
    def is_open(self):
        return self.live_status == self.Status.LIVE

    def assignment_for(self, student):
        """The PaperAssignment covering this learner's stream, if any."""
        return self.assignments.filter(stream_id=student.stream_id).first()


def _pin_lookup(link_id, pin):
    import hashlib
    return hashlib.sha256(f'{link_id}:{pin}'.encode()).hexdigest()


class ExamLinkPin(models.Model):
    """One unique PIN per learner per exam link. Stored hashed; the plain
    PIN is shown once at generation for slips/SMS."""

    MAX_TRIES = 5

    link = models.ForeignKey(ExamLink, on_delete=models.CASCADE, related_name='pins')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='exam_link_pins')
    pin_hash = models.CharField(max_length=128)
    pin_lookup = models.CharField(max_length=64, db_index=True)
    attempts = models.PositiveSmallIntegerField(
        default=0, help_text='Failed presentations of this PIN')
    locked = models.BooleanField(default=False)
    used_at = models.DateTimeField(
        null=True, blank=True, help_text='Set when the learner starts the exam')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['link', 'student'], name='unique_pin_per_learner_link'),
            models.UniqueConstraint(fields=['link', 'pin_lookup'], name='unique_pin_value_per_link'),
        ]

    def __str__(self):
        return f'PIN for {self.student.admission_number} on {self.link.title}'

    def set_pin(self, pin):
        self.pin_hash = make_password(str(pin))
        self.pin_lookup = _pin_lookup(self.link_id, pin)
        self.attempts = 0
        self.locked = False
        self.used_at = None

    def set_pin_fast(self, pin):
        """Cheap one-way hash for bulk PIN saves — PBKDF2 per row times the
        request out on big classes, and pin_lookup is already unsalted, so the
        extra PBKDF2 work bought nothing. 'sha256$' prefix keeps old rows
        readable by check_pin."""
        import hashlib
        self.pin_hash = 'sha256$' + hashlib.sha256(f'lc:{self.link_id}:{pin}'.encode()).hexdigest()
        self.pin_lookup = _pin_lookup(self.link_id, pin)
        self.attempts = 0
        self.locked = False
        self.used_at = None

    def check_pin(self, pin):
        if self.pin_hash.startswith('sha256$'):
            import hashlib, hmac
            digest = 'sha256$' + hashlib.sha256(f'lc:{self.link_id}:{pin}'.encode()).hexdigest()
            return hmac.compare_digest(self.pin_hash, digest)
        return check_password(str(pin), self.pin_hash)

    @classmethod
    def find(cls, link, pin):
        """Look up a pin record by its fast lookup hash, then verify the hash."""
        row = cls.objects.filter(link=link, pin_lookup=_pin_lookup(link.pk, pin)).first()
        if row and row.check_pin(pin):
            return row
        return None
