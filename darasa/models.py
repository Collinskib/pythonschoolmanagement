"""Mwalimu Darasa — Virtual Class module (Development Blueprint v1.2).

Live online lessons + Subject Spaces (units, notes, assignments, forum,
messages, ratings, progress) inside the existing school account.

Class group = a StreamDefinition (grade + stream) — students enrolled via
``Student.stream``. Students sign in through the shared PIN learner session
(``SESSION_STUDENT``), not Django Users, so participant/author fields are
dual ``user``/``student`` foreign keys.
"""
import secrets
import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from portal.models import School


def _new_jti():
    return secrets.token_hex(16)


class SchoolOwnedModel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


class ActorMixin:
    """Display helpers for rows that may belong to a User or a PIN learner."""
    def actor_name(self):
        user = getattr(self, 'user', None)
        student = getattr(self, 'student', None)
        if user_id := getattr(self, 'user_id', None):
            return user.get_full_name() or user.username
        if student_id := getattr(self, 'student_id', None):
            return f"{student.first_name} {student.last_name}".strip() or student.admission_number
        return getattr(self, 'name', '') or '—'


# ---------------------------------------------------------------------------
# vc_settings — one row per school, edited by the administrator (VC-01)
# ---------------------------------------------------------------------------
class DarasaSettings(SchoolOwnedModel):
    enabled = models.BooleanField(
        default=True,
        help_text='Master switch — disabling stops new sessions but keeps history.')
    recording_allowed = models.BooleanField(
        default=False,
        help_text='Off unless the school opts in (safeguarding default).')
    retention_days = models.PositiveIntegerField(
        default=365,
        help_text='Days recordings and chat logs are kept before auto-delete.')
    min_present_pct = models.PositiveSmallIntegerField(
        default=70,
        help_text='Minimum % of the session a learner must attend to count present.')
    late_after_minutes = models.PositiveSmallIntegerField(
        default=10, help_text='Joined more than this after the start = LATE.')
    rejoin_grace_minutes = models.PositiveSmallIntegerField(
        default=5,
        help_text='Dropped learners who re-join within this keep their attendance.')
    auto_admit = models.BooleanField(
        default=False,
        help_text='Waiting area is ON by default — admit learners automatically when ticked.')
    chat_enabled = models.BooleanField(default=True)
    fee_rule_on = models.BooleanField(
        default=False,
        help_text='Block joining for fee-flagged learners (VC-21, off by default).')
    max_participants = models.PositiveIntegerField(default=100)
    max_session_minutes = models.PositiveIntegerField(
        default=120, help_text='Extendable by the host in the room.')
    notes_require_approval = models.BooleanField(
        default=False,
        help_text='Notes need head-of-department / administrator approval before learners see them (VC-33).')
    skills_tab = models.BooleanField(
        default=False, help_text='Show the Skills tab (CBC competencies) on Subject Spaces.')
    notes_file_limit_mb = models.PositiveIntegerField(default=25)
    submission_file_limit_mb = models.PositiveIntegerField(default=25)
    recording_policy_text = models.TextField(
        blank=True,
        help_text='Recording and conduct policy text shown to parents.')
    parent_copy_cancellations = models.BooleanField(
        default=True, help_text='Parents get a copy of cancellation notices.')
    alert_notes_updated = models.BooleanField(
        default=True, help_text='Learners are alerted when published notes change.')
    at_risk_days = models.PositiveSmallIntegerField(
        default=7, help_text='Days without opening notes before a learner counts as at-risk.')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'Darasa settings'

    @classmethod
    def for_school(cls, school):
        obj, _ = cls.objects.get_or_create(school=school)
        return obj

    def __str__(self):
        return f'Darasa settings — {self.school.name}'


# ---------------------------------------------------------------------------
# Sessions / room / attendance (VC-02 … VC-10, VC-44)
# ---------------------------------------------------------------------------
class VcSession(SchoolOwnedModel):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        SCHEDULED = 'SCHEDULED', 'Scheduled'
        LIVE = 'LIVE', 'Live'
        ENDED = 'ENDED', 'Ended'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class Mode(models.TextChoices):
        ONLINE = 'ONLINE', 'Online'
        IN_CLASS = 'IN_CLASS', 'In class'
        BLENDED = 'BLENDED', 'Blended'

    class Repeat(models.TextChoices):
        NONE = 'NONE', 'Does not repeat'
        WEEKLY = 'WEEKLY', 'Weekly'

    stream = models.ForeignKey('portal.StreamDefinition', on_delete=models.CASCADE,
                               related_name='darasa_sessions')
    subject = models.ForeignKey('portal.Subject', on_delete=models.SET_NULL,
                                null=True, blank=True, related_name='darasa_sessions')
    host = models.ForeignKey('portal.TeacherProfile', on_delete=models.CASCADE,
                             related_name='darasa_sessions')
    cohost = models.ForeignKey('portal.TeacherProfile', on_delete=models.SET_NULL,
                               null=True, blank=True, related_name='darasa_cohost_sessions')
    space = models.ForeignKey('SubjectSpace', on_delete=models.SET_NULL, null=True,
                              blank=True, related_name='sessions',
                              help_text='Subject Space this session appears in, if any.')
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    repeat_rule = models.CharField(max_length=10, choices=Repeat.choices,
                                   default=Repeat.NONE)
    repeat_until = models.DateField(null=True, blank=True)
    series_id = models.UUIDField(
        default=uuid.uuid4, db_index=True,
        help_text='Sessions created together by a weekly repeat share this id.')
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    mode = models.CharField(max_length=10, choices=Mode.choices,
                            default=Mode.ONLINE)
    created_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                   null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['start_at']
        indexes = [
            models.Index(fields=['school', 'start_at']),
            models.Index(fields=['stream', 'status']),
            models.Index(fields=['host', 'status']),
        ]

    JOIN_EARLY_MINUTES = 10

    @property
    def duration_minutes(self):
        if not (self.start_at and self.end_at):
            return 0
        return max(0, int((self.end_at - self.start_at).total_seconds() // 60))

    @property
    def join_opens_at(self):
        return self.start_at - timezone.timedelta(minutes=self.JOIN_EARLY_MINUTES)

    def join_window_open(self, now=None):
        """True inside the join window: 10 min before start until the room ends."""
        now = now or timezone.now()
        if self.status == self.Status.LIVE:
            return True
        if self.status != self.Status.SCHEDULED:
            return False
        return self.join_opens_at <= now <= self.end_at

    def __str__(self):
        return f'{self.title} · {self.stream} ({self.start_at:%d %b %H:%M})'


class VcRoom(SchoolOwnedModel):
    """Created when the host presses Start (teacher must be present)."""
    session = models.OneToOneField(VcSession, on_delete=models.CASCADE,
                                   related_name='room')
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    locked = models.BooleanField(default=False)
    chat_off = models.BooleanField(default=False)
    recording_on = models.BooleanField(default=False)
    recording_started_at = models.DateTimeField(null=True, blank=True)
    media_ref = models.CharField(
        max_length=120, blank=True,
        help_text='Room name on the media provider.')

    def room_name(self):
        if not self.media_ref:
            self.media_ref = f'school{self.school_id}-sess{self.session_id}'
        return self.media_ref


class VcJoinToken(SchoolOwnedModel):
    """Audit of signed join tokens issued by POST join (VC-05, VC-22)."""
    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                related_name='join_tokens')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    jti = models.CharField(max_length=40, unique=True,
                           default=_new_jti)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)


class VcParticipantLog(SchoolOwnedModel, ActorMixin):
    """One row per join/leave — the source for attendance (VC-09)."""
    class Role(models.TextChoices):
        HOST = 'HOST', 'Host'
        COHOST = 'COHOST', 'Co-host'
        STUDENT = 'STUDENT', 'Student'
        OBSERVER = 'OBSERVER', 'Observer'

    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                related_name='participant_logs')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    name = models.CharField(max_length=160, blank=True)
    role = models.CharField(max_length=10, choices=Role.choices,
                            default=Role.STUDENT)
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)
    device = models.CharField(max_length=200, blank=True)
    quality_note = models.CharField(max_length=160, blank=True)
    token_jti = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ['joined_at']
        indexes = [models.Index(fields=['session', 'student'])]

    @property
    def minutes(self):
        end = self.left_at or timezone.now()
        return max(0, int((end - self.joined_at).total_seconds() // 60))


class VcAttendance(SchoolOwnedModel):
    """Calculated from participant logs, then editable until locked (VC-09)."""
    class Status(models.TextChoices):
        PRESENT = 'PRESENT', 'Present'
        LATE = 'LATE', 'Late'
        ABSENT = 'ABSENT', 'Absent'
        EXCUSED = 'EXCUSED', 'Excused'

    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                related_name='attendance')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_attendance')
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.ABSENT)
    minutes_present = models.PositiveIntegerField(default=0)
    late_minutes = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=255, blank=True)
    edited_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                  null=True, blank=True)
    locked = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('session', 'student')
        ordering = ['student__last_name', 'student__first_name']


class VcMaterial(SchoolOwnedModel):
    """Files, links and Mwalimu Hub resources attached to a session (VC-11)."""
    class Kind(models.TextChoices):
        FILE = 'FILE', 'File'
        LINK = 'LINK', 'Link'
        HUB = 'HUB', 'Mwalimu Hub resource'

    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                related_name='materials')
    kind = models.CharField(max_length=6, choices=Kind.choices,
                            default=Kind.FILE)
    title = models.CharField(max_length=160)
    file = models.FileField(upload_to='darasa/materials/', null=True, blank=True)
    url = models.URLField(blank=True)
    visible_from = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                    null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class VcRecording(SchoolOwnedModel):
    """At most one recording per session (VC-14, VC-15)."""
    class Status(models.TextChoices):
        PROCESSING = 'PROCESSING', 'Processing'
        READY = 'READY', 'Ready'
        FAILED = 'FAILED', 'Failed'
        DELETED = 'DELETED', 'Deleted'

    session = models.OneToOneField(VcSession, on_delete=models.CASCADE,
                                   related_name='recording')
    file = models.FileField(upload_to='darasa/recordings/', null=True, blank=True)
    url = models.URLField(blank=True,
                          help_text='External playback URL when stored by the media provider.')
    duration_s = models.PositiveIntegerField(default=0)
    size_mb = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PROCESSING)
    expires_at = models.DateField(null=True, blank=True)
    published = models.BooleanField(default=True)
    created_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                   null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def expired(self):
        return self.expires_at and self.expires_at <= timezone.localdate()


class VcChatLog(SchoolOwnedModel, ActorMixin):
    """Safeguarding log of room chat — kept per school retention (§14)."""
    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                related_name='chat_logs')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    name = models.CharField(max_length=160, blank=True)
    message = models.TextField()
    sent_at = models.DateTimeField(default=timezone.now)
    removed_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                   null=True, blank=True,
                                   related_name='darasa_chats_removed')

    class Meta:
        ordering = ['sent_at']


class VcAccessLog(SchoolOwnedModel, ActorMixin):
    """Every join, removal, chat-flag and recording — admin view (VC-22)."""
    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                null=True, blank=True,
                                related_name='access_logs')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    name = models.CharField(max_length=160, blank=True)
    action = models.CharField(max_length=40)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['school', 'created_at'])]


# ---------------------------------------------------------------------------
# Subject Spaces (VC-24, VC-25, VC-46–VC-53)
# ---------------------------------------------------------------------------
def _default_quick_tiles():
    return [
        {'label': 'School Guide', 'url': ''},
        {'label': 'Notice Board', 'url': ''},
        {'label': 'Study Pack', 'url': ''},
    ]


class SubjectSpace(SchoolOwnedModel):
    """One per class group + subject + term (VC-24)."""
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        ARCHIVED = 'ARCHIVED', 'Archived'

    stream = models.ForeignKey('portal.StreamDefinition', on_delete=models.CASCADE,
                               related_name='darasa_spaces')
    subject = models.ForeignKey('portal.Subject', on_delete=models.CASCADE,
                                related_name='darasa_spaces')
    term = models.ForeignKey('portal.AcademicTerm', on_delete=models.CASCADE,
                             related_name='darasa_spaces')
    owner = models.ForeignKey('portal.TeacherProfile', on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='darasa_spaces')
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.ACTIVE)
    is_revision = models.BooleanField(
        default=False,
        help_text='Revision/holiday space — only enrolled learners join (enrol_code).')
    enrol_code = models.CharField(max_length=12, blank=True, db_index=True)
    image = models.ImageField(upload_to='darasa/spaces/', null=True, blank=True)
    colour = models.CharField(
        max_length=7, blank=True,
        help_text='Fallback card colour when no picture is set.')
    meet_video = models.FileField(
        upload_to='darasa/spaces/video/', null=True, blank=True,
        help_text='"Meet Your Mwalimu" intro video.')
    quick_tiles = models.JSONField(default=_default_quick_tiles)
    skills_tab = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('stream', 'subject', 'term')
        ordering = ['subject__name']

    PALETTE = ['#1f3b63', '#0e7490', '#92400e', '#7c2d12', '#14532d',
               '#4c1d95', '#9f1239', '#134e4a']

    @property
    def card_colour(self):
        if self.colour:
            return self.colour
        return self.PALETTE[self.pk % len(self.PALETTE)] if self.pk else self.PALETTE[0]

    @property
    def initials(self):
        words = (self.subject.name or '?').split()
        return ''.join(w[0] for w in words[:2]).upper()

    def regenerate_enrol_code(self):
        alphabet = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
        self.enrol_code = ''.join(secrets.choice(alphabet) for _ in range(8))

    def is_enrolled(self, student):
        """Revision spaces need explicit enrolment; class spaces auto-enrol
        every active learner on the stream."""
        if self.is_revision:
            return self.enrolments.filter(student=student).exists()
        return (student.stream_id == self.stream_id
                and not student.is_alumni)

    def students(self):
        from portal.models import Student
        if self.is_revision:
            return Student.objects.filter(
                darasa_enrolments__space=self, is_alumni=False, is_removed=False)
        return Student.objects.filter(
            school=self.school, stream=self.stream, is_alumni=False, is_removed=False)

    def teachers(self):
        from portal.models import SubjectAssignment, TeacherProfile
        ids = set(
            SubjectAssignment.objects.filter(
                school=self.school, subject=self.subject, stream=self.stream,
            ).values_list('teacher_id', flat=True))
        if self.owner_id:
            ids.add(self.owner_id)
        return TeacherProfile.objects.filter(pk__in=ids).select_related('user')

    def __str__(self):
        return f'{self.subject.name} · {self.stream} · {self.term}'


class SpaceEnrolment(SchoolOwnedModel):
    """Explicit member of a revision Subject Space."""
    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='enrolments')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_enrolments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('space', 'student')


class Unit(SchoolOwnedModel):
    """Unit or week block inside a Subject Space (VC-24, VC-52)."""
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PUBLISHED = 'PUBLISHED', 'Published'
        SCHEDULED = 'SCHEDULED', 'Scheduled'

    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='units')
    title = models.CharField(max_length=160)
    position = models.PositiveIntegerField(default=0)
    release_at = models.DateTimeField(
        null=True, blank=True,
        help_text='Units can be released one at a time on set dates.')
    author = models.ForeignKey('portal.TeacherProfile', on_delete=models.SET_NULL,
                               null=True, blank=True)
    study_minutes = models.PositiveIntegerField(
        default=0, help_text='Shown as Study Time on the unit page.')
    overview = models.TextField(blank=True)
    i_can_goals = models.TextField(
        blank=True,
        help_text='One "I can" goal per line — shown numbered on the unit page.')
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['position', 'pk']

    def is_released(self, now=None):
        if self.status != self.Status.PUBLISHED:
            return False
        return not self.release_at or self.release_at <= (now or timezone.now())

    def i_can_list(self):
        return [g.strip() for g in self.i_can_goals.splitlines() if g.strip()]

    def __str__(self):
        return f'{self.space} · {self.title}'


class Item(SchoolOwnedModel):
    """Ordered lesson item inside a unit — notes, assignments, links and
    activities are all Items so learners see one list (§5 diagram)."""
    class Kind(models.TextChoices):
        NOTE = 'NOTE', 'Notes'
        ASSIGNMENT = 'ASSIGNMENT', 'Assignment'
        SESSION = 'SESSION', 'Live session'
        RECORDING = 'RECORDING', 'Recording'
        ASSESSMENT = 'ASSESSMENT', 'Assessment link'
        POLL = 'POLL', 'Poll'
        MATERIAL = 'MATERIAL', 'Material'

    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name='items')
    kind = models.CharField(max_length=12, choices=Kind.choices)
    ref_id = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Id of the linked session / recording / assessment when kind is a link.')
    title = models.CharField(max_length=180)
    position = models.PositiveIntegerField(default=0)
    visible_from = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'pk']

    def is_visible(self, now=None):
        return not self.visible_from or self.visible_from <= (now or timezone.now())

    def __str__(self):
        return f'{self.get_kind_display()}: {self.title}'


class SpaceRating(SchoolOwnedModel):
    """Anonymous star rating — the average shows to teachers only after
    at least 5 ratings (VC-50, acceptance #18)."""
    RATING_THRESHOLD = 5

    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='ratings')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_ratings')
    stars = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('space', 'student')

    @classmethod
    def summary(cls, space):
        """(average, count) — count below the threshold reports as None."""
        agg = cls.objects.filter(space=space).aggregate(
            n=models.Count('pk'), avg=models.Avg('stars'))
        count = agg['n'] or 0
        avg = round(agg['avg'], 1) if count >= cls.RATING_THRESHOLD else None
        return avg, count


class SpaceProgress(SchoolOwnedModel):
    """Cached per-learner progress — updated by events (VC-43)."""
    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='progress_rows')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_progress')
    items_done = models.PositiveIntegerField(default=0)
    items_total = models.PositiveIntegerField(default=0)
    last_active_at = models.DateTimeField(null=True, blank=True)
    at_risk = models.BooleanField(default=False)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('space', 'student')

    @property
    def pct(self):
        if not self.items_total:
            return 0
        return round(100 * self.items_done / self.items_total)


# ---------------------------------------------------------------------------
# Notes (VC-26 … VC-33)
# ---------------------------------------------------------------------------
class Note(SchoolOwnedModel):
    """Typed or uploaded notes inside a unit (item kind NOTE)."""
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PENDING = 'PENDING', 'Pending approval'
        PUBLISHED = 'PUBLISHED', 'Published'
        SCHEDULED = 'SCHEDULED', 'Scheduled'

    item = models.OneToOneField(Item, on_delete=models.CASCADE,
                                related_name='note')
    body = models.TextField(blank=True, help_text='Rich text (sanitised HTML).')
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    publish_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    current_version = models.PositiveIntegerField(default=1)
    requires_approval = models.BooleanField(default=False)
    approved_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                    null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    allow_download = models.BooleanField(
        default=True, help_text='Learners may download for offline use.')
    shared_library = models.BooleanField(
        default=False,
        help_text='Shared in the school subject library — other teachers of this subject can copy it (VC-32).')
    updated_at = models.DateTimeField(auto_now=True)

    def is_live(self, now=None):
        now = now or timezone.now()
        if self.status == self.Status.PUBLISHED:
            return not self.publish_at or self.publish_at <= now
        if self.status == self.Status.SCHEDULED:
            return bool(self.publish_at and self.publish_at <= now)
        return False

    def files_list(self):
        return list(self.files.all())

    def __str__(self):
        return self.item.title


class NoteFile(SchoolOwnedModel):
    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='files')
    file = models.FileField(upload_to='darasa/notes/')
    title = models.CharField(max_length=160, blank=True)
    allow_download = models.BooleanField(
        null=True, blank=True,
        help_text='Per-file download rule; blank = inherit the note rule.')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def filename(self):
        return self.title or (self.file.name.rsplit('/', 1)[-1] if self.file else '')


class NoteVersion(SchoolOwnedModel):
    """Kept for every edit — viewable and restorable by admin (VC-28)."""
    note = models.ForeignKey(Note, on_delete=models.CASCADE,
                             related_name='versions')
    version_no = models.PositiveIntegerField()
    body = models.TextField(blank=True)
    what_changed = models.CharField(max_length=255, blank=True)
    minor = models.BooleanField(
        default=False, help_text='Minor edit — do not alert learners.')
    file_names = models.JSONField(
        default=list, blank=True,
        help_text='Snapshot of attached file names at this version.')
    edited_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                  null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('note', 'version_no')
        ordering = ['-version_no']


class NoteView(SchoolOwnedModel):
    """Read tracking — who opened notes and how far they read (VC-30)."""
    note = models.ForeignKey(Note, on_delete=models.CASCADE,
                             related_name='views')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_note_views')
    first_opened_at = models.DateTimeField(auto_now_add=True)
    last_opened_at = models.DateTimeField(auto_now=True)
    percent_read = models.PositiveSmallIntegerField(default=0)
    version_seen = models.PositiveIntegerField(default=1)
    marked_done = models.BooleanField(default=False)

    class Meta:
        unique_together = ('note', 'student')


class PersonalBookmark(SchoolOwnedModel):
    """Private learner bookmarks/personal notes — teachers cannot see (§5)."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_bookmarks')
    note = models.ForeignKey(Note, on_delete=models.CASCADE,
                             related_name='bookmarks')
    text = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('note', 'student')


# ---------------------------------------------------------------------------
# Assignments (VC-13, VC-34 … VC-41)
# ---------------------------------------------------------------------------
class Assignment(SchoolOwnedModel):
    class Kind(models.TextChoices):
        UPLOAD = 'UPLOAD', 'File upload'
        TYPED = 'TYPED', 'Typed answer'
        QUIZ = 'QUIZ', 'Quiz (assessment link)'
        GROUP = 'GROUP', 'Group assignment'

    class LateRule(models.TextChoices):
        BLOCKED = 'BLOCKED', 'No late submissions'
        PENALTY = 'PENALTY', 'Accepted with penalty'

    item = models.OneToOneField(Item, on_delete=models.CASCADE,
                                related_name='assignment')
    atype = models.CharField(max_length=8, choices=Kind.choices,
                             default=Kind.UPLOAD)
    instructions = models.TextField(blank=True)
    opens_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField()
    cutoff_at = models.DateTimeField(
        null=True, blank=True,
        help_text='Final cut-off — nothing accepted after this.')
    late_rule = models.CharField(max_length=8, choices=LateRule.choices,
                                 default=LateRule.PENALTY)
    penalty_pct = models.PositiveSmallIntegerField(
        default=10, help_text='% deducted per late day (suggested 10%, max 3 days).')
    penalty_max_days = models.PositiveSmallIntegerField(default=3)
    resubmit_until = models.DateTimeField(
        null=True, blank=True,
        help_text='Resubmission allowed until this date; earlier attempts kept.')
    max_score = models.PositiveIntegerField(default=100)
    counts_to_report = models.BooleanField(
        default=False,
        help_text='Continuous assessment — marks flow to the progress report.')
    weight_pct = models.PositiveSmallIntegerField(
        default=0, help_text='Weight used when feeding the progress report.')
    report_assessment = models.ForeignKey(
        'portal.Assessment', on_delete=models.SET_NULL, null=True, blank=True,
        help_text='Report-card assessment the marks push into.')
    rubric = models.JSONField(
        default=list, blank=True,
        help_text='Marking guide: [{"name":…, "max":…, "levels":[…]}]')
    anonymous_marking = models.BooleanField(default=False)
    exam_link = models.ForeignKey(
        'assessments.ExamLink', on_delete=models.SET_NULL, null=True, blank=True,
        help_text='QUIZ type — opens this existing exam link.')
    status = models.CharField(
        max_length=10, default='PUBLISHED',
        choices=[('DRAFT', 'Draft'), ('PUBLISHED', 'Published')])
    release_mode = models.CharField(
        max_length=10, default='MANUAL',
        choices=[('MANUAL', 'Teacher releases'), ('DATE', 'Release on date')])
    release_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def is_open(self, now=None):
        now = now or timezone.now()
        return self.status == 'PUBLISHED' and (
            not self.opens_at or self.opens_at <= now)

    def effective_due(self, student):
        """Due date for one learner — an approved extension overrides."""
        ext = self.extension_requests.filter(
            student=student, status=ExtensionRequest.Status.APPROVED,
        ).order_by('-new_due_at').first()
        return ext.new_due_at if ext and ext.new_due_at else self.due_at

    def accepts_submission(self, student, now=None):
        """(allowed, reason) — applies opens/due/cut-off/late rules (VC-35)."""
        now = now or timezone.now()
        if self.status != 'PUBLISHED':
            return False, 'This task is not open yet.'
        if self.opens_at and now < self.opens_at:
            return False, f'Opens {self.opens_at:%d %b %H:%M}.'
        if self.cutoff_at and now > self.cutoff_at:
            return False, 'The final cut-off has passed.'
        due = self.effective_due(student)
        if due and now > due and self.late_rule == self.LateRule.BLOCKED:
            return False, 'The due date has passed — late work is not accepted.'
        return True, ''

    def __str__(self):
        return self.item.title


class ReceiptSequence(models.Model):
    """Global VCS-YYYY-NNNNN submission receipt numbers."""
    year = models.PositiveIntegerField(unique=True)
    last = models.PositiveIntegerField(default=0)

    @classmethod
    def next(cls):
        year = timezone.now().year
        seq, _ = cls.objects.select_for_update().get_or_create(year=year)
        seq.last += 1
        seq.save(update_fields=['last'])
        return f'VCS-{year}-{seq.last:05d}'


class Submission(SchoolOwnedModel):
    """One row per attempt (VC-36)."""
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        SUBMITTED = 'SUBMITTED', 'Submitted'
        LATE = 'LATE', 'Late'
        MARKED = 'MARKED', 'Marked'
        RETURNED = 'RETURNED', 'Returned'

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE,
                                   related_name='submissions')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_submissions')
    group_label = models.CharField(
        max_length=60, blank=True,
        help_text='GROUP assignments — members share one submission row set.')
    attempt_no = models.PositiveIntegerField(default=1)
    text_answer = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    receipt_no = models.CharField(max_length=20, blank=True, db_index=True)
    late_minutes = models.PositiveIntegerField(default=0)
    score = models.DecimalField(max_digits=6, decimal_places=2,
                                null=True, blank=True)
    rubric_scores = models.JSONField(default=dict, blank=True)
    comment = models.TextField(blank=True)
    marked_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                  null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('assignment', 'student', 'attempt_no')
        ordering = ['student__last_name', 'student__first_name', 'attempt_no']

    @property
    def released(self):
        return self.released_at is not None and self.status in (
            self.Status.MARKED, self.Status.RETURNED)

    def adjusted_score(self):
        """Score after the assignment's late penalty is applied."""
        if self.score is None:
            return None
        score = float(self.score)
        if self.late_minutes and self.assignment.late_rule == Assignment.LateRule.PENALTY:
            days = min(self.assignment.penalty_max_days,
                       -(-self.late_minutes // (24 * 60)))  # ceil days
            score = max(0.0, score * (1 - days * self.assignment.penalty_pct / 100))
        return round(score, 2)


class SubmissionFile(SchoolOwnedModel):
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE,
                                   related_name='files')
    file = models.FileField(upload_to='darasa/submissions/')
    title = models.CharField(max_length=160, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def filename(self):
        return self.title or (self.file.name.rsplit('/', 1)[-1] if self.file else '')


class ExtensionRequest(SchoolOwnedModel):
    """Per-learner extra time (VC-37)."""
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        DECLINED = 'DECLINED', 'Declined'

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE,
                                   related_name='extension_requests')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_extensions')
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PENDING)
    new_due_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                   null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


# ---------------------------------------------------------------------------
# Ask Mwalimu board, notices, messages, polls (VC-42, VC-16 partial)
# ---------------------------------------------------------------------------
class ForumThread(SchoolOwnedModel, ActorMixin):
    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='forum_threads')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    title = models.CharField(max_length=180)
    body = models.TextField()
    pinned = models.BooleanField(default=False)
    closed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def has_best_answer(self):
        return self.posts.filter(best_answer=True).exists()

    class Meta:
        ordering = ['-pinned', '-created_at']


class ForumPost(SchoolOwnedModel, ActorMixin):
    thread = models.ForeignKey(ForumThread, on_delete=models.CASCADE,
                               related_name='posts')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    body = models.TextField()
    best_answer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class Notice(SchoolOwnedModel):
    """Notice Board post inside a Subject Space (VC-42)."""
    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='notices')
    title = models.CharField(max_length=180)
    body = models.TextField()
    posted_by = models.ForeignKey('portal.User', on_delete=models.SET_NULL,
                                  null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class MessageThread(SchoolOwnedModel):
    """Student → teacher private channel inside a Subject Space.
    No student-to-student private chat (safeguarding, VC-42)."""
    space = models.ForeignKey(SubjectSpace, on_delete=models.CASCADE,
                              related_name='message_threads')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_message_threads')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('space', 'student')


class Message(SchoolOwnedModel, ActorMixin):
    thread = models.ForeignKey(MessageThread, on_delete=models.CASCADE,
                               related_name='messages')
    user = models.ForeignKey('portal.User', on_delete=models.CASCADE,
                             null=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                null=True, blank=True)
    body = models.TextField()
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class Poll(SchoolOwnedModel):
    """Optional unit activity — async poll inside a Subject Space."""
    item = models.OneToOneField(Item, on_delete=models.CASCADE,
                                related_name='poll')
    question = models.CharField(max_length=255)
    options = models.JSONField(default=list, help_text='List of option labels.')
    closes_at = models.DateTimeField(null=True, blank=True)
    show_results = models.BooleanField(
        default=True, help_text='Learners see the tally after voting.')

    def is_open(self, now=None):
        return not self.closes_at or self.closes_at > (now or timezone.now())


class PollVote(SchoolOwnedModel):
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE,
                             related_name='votes')
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='darasa_poll_votes')
    option_index = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('poll', 'student')


# ---------------------------------------------------------------------------
# Assessment link (VC-12)
# ---------------------------------------------------------------------------
class AssessmentLink(SchoolOwnedModel):
    """Connects a session or unit item to the Assessment portal (VC-12).
    Scores stay in Assessment — Darasa shows link and status only."""
    session = models.ForeignKey(VcSession, on_delete=models.CASCADE,
                                null=True, blank=True, related_name='assessment_links')
    item = models.OneToOneField(Item, on_delete=models.CASCADE,
                                null=True, blank=True, related_name='assessment_link')
    exam_link = models.ForeignKey('assessments.ExamLink',
                                  on_delete=models.CASCADE,
                                  related_name='darasa_links')
    title = models.CharField(max_length=160)
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
