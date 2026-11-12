"""Visual Feedback & Debugging system.

Lets platform administrators flag individual accounts as testers, captures
in-app bug reports / improvement suggestions (optionally pinned to a DOM
element), and gives developers a shared triage dashboard plus a scoped API
for Devin-style implementation handoff.

Tenancy: FeedbackSubmission is school-scoped via SchoolOwnedModel; teachers
only ever see their own submissions. DeveloperAccess / DeveloperApiToken are
platform-level and deliberately NOT school-scoped.
"""
import hashlib
import secrets
import uuid

from django.db import models, transaction
from django.utils import timezone

from portal.models import School, User

# Use the concrete-FK variant other apps use (portal.SchoolOwnedModel's
# 'School' reference resolves inside the declaring app).
class SchoolOwnedModel(models.Model):  # noqa: F811 — intentional shadow
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


# ----------------------------------------------------------------------
# Tester access control (which accounts may use visual feedback mode)
# ----------------------------------------------------------------------
class FeedbackAccess(models.Model):
    """Per-account Visual Feedback Mode switch, managed by site admins."""

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='feedback_access')
    enabled = models.BooleanField(default=False)
    enabled_at = models.DateTimeField(null=True, blank=True)
    enabled_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='feedback_grants_made')
    disabled_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = 'Tester access'
        verbose_name_plural = 'Tester access'

    def __str__(self):
        state = 'enabled' if self.enabled else 'disabled'
        return f'{self.user} — feedback {state}'

    @classmethod
    def is_enabled(cls, user) -> bool:
        if not (user and user.is_authenticated):
            return False
        return cls.objects.filter(user=user, enabled=True).exists()


class DeveloperAccess(models.Model):
    """Platform-level grant giving a user access to the developer feedback
    dashboard. Superusers are always developers; this model exists so
    additional developers (e.g. Devin operators) can be granted and revoked
    without sharing the superuser account."""

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='developer_access')
    can_read = models.BooleanField(default=True)
    can_write = models.BooleanField(
        default=True,
        help_text='May edit statuses, priorities, metadata and comments.')
    granted_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='developer_grants_made')
    granted_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = 'Developer access'
        verbose_name_plural = 'Developer access'

    @property
    def is_active(self):
        return self.revoked_at is None

    def __str__(self):
        return f'{self.user} — developer access'


class DeveloperApiToken(models.Model):
    """Scoped bearer token for the /api/developer/feedback/ endpoints.

    Only the SHA-256 digest is stored; the plaintext token is shown once at
    creation. Prefix is kept for identification in the token list.
    """

    name = models.CharField(max_length=100)
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='developer_api_tokens',
        help_text='Identity used for audit attribution of API actions.')
    prefix = models.CharField(max_length=12, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    can_read = models.BooleanField(default=True)
    can_write = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='developer_api_tokens_created')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(
        null=True, blank=True,
        help_text='Blank = no expiry. Time-limited tokens are recommended.')
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Developer API token'
        verbose_name_plural = 'Developer API tokens'

    TOKEN_PREFIX = 'fbk_'

    @classmethod
    def issue(cls, *, name, user, created_by=None, can_write=False,
              expires_at=None):
        """Create a token row; returns (instance, plaintext_token)."""
        plaintext = cls.TOKEN_PREFIX + secrets.token_urlsafe(32)
        obj = cls.objects.create(
            name=name, user=user, created_by=created_by,
            prefix=plaintext[:len(cls.TOKEN_PREFIX) + 8],
            token_hash=cls.hash_token(plaintext),
            can_read=True, can_write=can_write, expires_at=expires_at,
        )
        return obj, plaintext

    @staticmethod
    def hash_token(plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()

    @classmethod
    def resolve(cls, plaintext: str):
        """Return the token row for a presented bearer token, or None."""
        if not plaintext or not plaintext.startswith(cls.TOKEN_PREFIX):
            return None
        try:
            token = cls.objects.select_related('user').get(
                token_hash=cls.hash_token(plaintext))
        except cls.DoesNotExist:
            return None
        if token.revoked_at is not None:
            return None
        if token.expires_at and token.expires_at <= timezone.now():
            return None
        if not token.user.is_active:
            return None
        cls.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
        return token

    @property
    def is_active(self):
        if self.revoked_at is not None:
            return False
        if self.expires_at and self.expires_at <= timezone.now():
            return False
        return True

    def __str__(self):
        return f'{self.name} ({self.prefix}…)'


# ----------------------------------------------------------------------
# Feedback submissions
# ----------------------------------------------------------------------
class FeedbackNumberSequence(models.Model):
    """Global per-year counter so reference IDs are short and unambiguous."""
    year = models.PositiveIntegerField(unique=True)
    next_number = models.PositiveIntegerField(default=1)

    @classmethod
    def next_ref(cls) -> str:
        year = timezone.now().year
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(year=year)
            number = seq.next_number
            seq.next_number = number + 1
            seq.save(update_fields=['next_number'])
        return f'FB-{year}-{number:05d}'


class FeedbackSubmission(SchoolOwnedModel):
    """A teacher's bug report or improvement suggestion.

    The teacher-authored fields (title, description, category, captured
    element context) are treated as immutable after submission; developer
    enrichment lives on FeedbackDeveloperMetadata so the original report is
    never overwritten."""

    # School is nullable: platform-level testers (e.g. a superuser without
    # a school) must still be able to submit — reporter tenancy is enforced
    # via submitted_by everywhere it matters.
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, null=True, blank=True)

    class Category(models.TextChoices):
        BUG = 'BUG', 'Bug / something is not working'
        DESIGN = 'DESIGN', 'Design improvement'
        FEATURE = 'FEATURE', 'Feature request'
        USABILITY = 'USABILITY', 'Usability improvement'
        PERFORMANCE = 'PERFORMANCE', 'Performance issue'
        OTHER = 'OTHER', 'Other'

    class Priority(models.TextChoices):
        LOW = 'LOW', 'Low'
        NORMAL = 'NORMAL', 'Normal'
        HIGH = 'HIGH', 'High'
        CRITICAL = 'CRITICAL', 'Critical'

    class Status(models.TextChoices):
        SUBMITTED = 'SUBMITTED', 'Submitted'
        UNDER_REVIEW = 'UNDER_REVIEW', 'Under review'
        ACCEPTED = 'ACCEPTED', 'Accepted'
        IN_PROGRESS = 'IN_PROGRESS', 'In progress'
        AWAITING_CLARIFICATION = 'AWAITING_CLARIFICATION', 'Awaiting clarification'
        IMPLEMENTED = 'IMPLEMENTED', 'Implemented'
        REJECTED = 'REJECTED', 'Rejected'
        CLOSED = 'CLOSED', 'Closed'

    reference_id = models.CharField(max_length=20, unique=True, editable=False)
    submitted_by = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='feedback_submissions')
    category = models.CharField(max_length=20, choices=Category.choices)
    title = models.CharField(max_length=200)
    description = models.TextField()
    suggested_priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.NORMAL,
        help_text="Reporter's suggested urgency — developers set the real one.")

    page_url = models.CharField(max_length=500, blank=True)
    page_title = models.CharField(max_length=255, blank=True)
    element_type = models.CharField(max_length=50, blank=True)
    element_text = models.CharField(max_length=300, blank=True)
    element_selector = models.TextField(blank=True)
    element_identifier = models.CharField(
        max_length=200, blank=True,
        help_text='Nearest data-feedback-id / stable component identifier.')
    element_metadata = models.JSONField(
        default=dict, blank=True,
        help_text='Sanitised element context captured client-side.')
    client_metadata = models.JSONField(
        default=dict, blank=True,
        help_text='Browser, viewport and timestamp context.')
    screenshot = models.ImageField(upload_to='feedback/shots/', blank=True)

    status = models.CharField(
        max_length=25, choices=Status.choices, default=Status.SUBMITTED,
        db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['school', 'status']),
            models.Index(fields=['submitted_by', 'status']),
        ]

    def save(self, *args, **kwargs):
        if not self.reference_id:
            self.reference_id = FeedbackNumberSequence.next_ref()
        super().save(*args, **kwargs)

    @property
    def is_open(self) -> bool:
        return self.status not in {
            self.Status.IMPLEMENTED, self.Status.REJECTED, self.Status.CLOSED}

    def __str__(self):
        return f'{self.reference_id} — {self.title}'


def _attachment_path(instance, filename):
    return f'feedback/files/{instance.feedback.school_id}/{uuid.uuid4().hex}'


class FeedbackAttachment(models.Model):
    """A file attached to a submission — by the reporter or later uploads."""

    feedback = models.ForeignKey(
        FeedbackSubmission, on_delete=models.CASCADE,
        related_name='attachments')
    file = models.FileField(upload_to=_attachment_path)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['uploaded_at']

    def __str__(self):
        return self.original_filename


class FeedbackDeveloperMetadata(models.Model):
    """Developer-owned enrichment for a submission — kept separate so the
    teacher's original report stays immutable."""

    class Complexity(models.TextChoices):
        TRIVIAL = 'TRIVIAL', 'Trivial'
        SMALL = 'SMALL', 'Small'
        MEDIUM = 'MEDIUM', 'Medium'
        LARGE = 'LARGE', 'Large'
        UNKNOWN = 'UNKNOWN', 'Unknown'

    feedback = models.OneToOneField(
        FeedbackSubmission, on_delete=models.CASCADE,
        related_name='dev_metadata')
    internal_title = models.CharField(max_length=200, blank=True)
    internal_description = models.TextField(blank=True)
    developer_notes = models.TextField(blank=True)
    priority = models.CharField(
        max_length=10, choices=FeedbackSubmission.Priority.choices,
        default=FeedbackSubmission.Priority.NORMAL)
    assigned_to = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='feedback_assignments')
    tags = models.JSONField(default=list, blank=True)
    estimated_complexity = models.CharField(
        max_length=10, choices=Complexity.choices,
        default=Complexity.UNKNOWN)
    resolution_notes = models.TextField(blank=True)
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='feedback_metadata_edits')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'dev meta for {self.feedback_id}'


class FeedbackComment(models.Model):
    """Discussion on a submission. ``is_internal=True`` notes are only
    visible to developers; public comments are visible to the reporter."""

    feedback = models.ForeignKey(
        FeedbackSubmission, on_delete=models.CASCADE,
        related_name='comments')
    author = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True)
    body = models.TextField()
    is_internal = models.BooleanField(
        default=False,
        help_text='Internal notes are hidden from the reporting teacher.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        flag = 'internal' if self.is_internal else 'public'
        return f'{flag} comment on {self.feedback_id}'


class FeedbackAuditLog(models.Model):
    """Audit trail for feedback lifecycle events and developer edits.

    ``feedback`` is nullable so tester-access changes (enable/disable) can be
    recorded on the same trail with action='ACCESS_*'."""

    feedback = models.ForeignKey(
        FeedbackSubmission, on_delete=models.CASCADE, null=True, blank=True,
        related_name='audit_entries')
    school = models.ForeignKey(
        'portal.School', on_delete=models.CASCADE, null=True, blank=True)
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=50)
    field = models.CharField(max_length=50, blank=True)
    previous_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @classmethod
    def record(cls, *, feedback=None, school=None, actor=None, action,
               field='', previous='', new=''):
        return cls.objects.create(
            feedback=feedback,
            school=school or getattr(feedback, 'school', None),
            actor=actor, action=action, field=field,
            previous_value=str(previous or ''), new_value=str(new or ''))

    def __str__(self):
        return f'{self.action} @ {self.created_at:%Y-%m-%d %H:%M}'
