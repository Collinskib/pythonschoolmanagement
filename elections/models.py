import secrets
import string

from django.db import models
from django.utils import timezone

from portal.models import (
    School, Student, AcademicTerm, GradeDefinition, StreamDefinition, TeacherProfile,
)


class ElectionSchoolModel(models.Model):
    """Local equivalent of SchoolOwnedModel — direct FK avoids lazy cross-app resolution."""
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


# ----------------------------------------------------------------------
# 1. Election container
# ----------------------------------------------------------------------
class Election(ElectionSchoolModel):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        OPEN = 'OPEN', 'Voting Open'
        CLOSED = 'CLOSED', 'Voting Closed'
        DECLARED = 'DECLARED', 'Results Declared'

    # Default posts created with every election
    DEFAULT_POSITIONS = [
        ('School Captain', 'SCHOOL'),
        ('Deputy Captain', 'SCHOOL'),
        ('Speaker', 'SCHOOL'),
        ('Class Representative', 'STATION'),
    ]

    title = models.CharField(max_length=150)
    academic_term = models.ForeignKey(AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True)
    returning_officer = models.ForeignKey(
        TeacherProfile, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='elections_presided',
        help_text="Teacher appointed by the admin to preside over this election and sign off results.",
    )
    # Public shareable voting link — /v/<token>/ — code-only access, no account.
    # Regenerate the token if the link leaks beyond the intended audience.
    vote_token = models.CharField(max_length=24, unique=True, null=True, blank=True)
    vote_link_enabled = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    voting_opens = models.DateTimeField(null=True, blank=True)
    voting_closes = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.school.name})"

    @property
    def is_open(self):
        now = timezone.now()
        if self.status != self.Status.OPEN:
            return False
        if self.voting_opens and now < self.voting_opens:
            return False
        if self.voting_closes and now > self.voting_closes:
            return False
        return True

    def ensure_vote_token(self):
        if not self.vote_token:
            self.vote_token = secrets.token_urlsafe(9)[:12]
            self.save(update_fields=['vote_token'])
        return self.vote_token

    def rotate_vote_token(self):
        self.vote_token = secrets.token_urlsafe(9)[:12]
        self.save(update_fields=['vote_token'])
        return self.vote_token


# ----------------------------------------------------------------------
# 2. Positions (institution-wide or per polling station)
# ----------------------------------------------------------------------
class ElectionPosition(ElectionSchoolModel):
    class Scope(models.TextChoices):
        SCHOOL = 'SCHOOL', 'Whole School'
        STATION = 'STATION', 'Per Polling Station'  # e.g. class representative

    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='positions')
    name = models.CharField(max_length=100)  # e.g. "School Captain", "Class Representative"
    scope = models.CharField(max_length=10, choices=Scope.choices, default=Scope.SCHOOL)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        unique_together = ('election', 'name')

    def __str__(self):
        return f"{self.name} ({self.get_scope_display()})"


# ----------------------------------------------------------------------
# 3. Candidates — picked from the student registry, then pipelined
# ----------------------------------------------------------------------
class ElectionCandidate(ElectionSchoolModel):
    class Status(models.TextChoices):
        APPLIED = 'APPLIED', 'Applied'
        CLEARED = 'CLEARED', 'Cleared'
        VETTED = 'VETTED', 'Vetted'
        SHORTLISTED = 'SHORTLISTED', 'Shortlisted'
        REJECTED = 'REJECTED', 'Rejected'

    # Pipeline order used by the funnel and the "advance" action
    PIPELINE = [Status.APPLIED, Status.CLEARED, Status.VETTED, Status.SHORTLISTED]

    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='candidates')
    position = models.ForeignKey(ElectionPosition, on_delete=models.CASCADE, related_name='candidates')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='candidacies')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.APPLIED)
    vetting_at = models.DateTimeField(null=True, blank=True)
    declared_unopposed = models.BooleanField(
        default=False,
        help_text="Declared winner without a vote because no other candidate applied.",
    )
    manifesto = models.TextField(blank=True)
    campaign_message = models.TextField(blank=True)
    poster = models.ImageField(upload_to='election_posters/', null=True, blank=True)
    photo = models.ImageField(upload_to='election_candidates/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position__order', 'student__first_name']
        unique_together = ('position', 'student')

    def __str__(self):
        return f"{self.student.first_name} {self.student.last_name} — {self.position.name}"

    @property
    def ballot_photo(self):
        return self.photo or self.student.photo

    def next_status(self):
        if self.status in (self.Status.SHORTLISTED, self.Status.REJECTED):
            return None
        idx = self.PIPELINE.index(self.status)
        return self.PIPELINE[idx + 1]


# ----------------------------------------------------------------------
# 4. Voter codes — the student registry doubles as the voter registry
# ----------------------------------------------------------------------
class VoterCode(ElectionSchoolModel):
    CODE_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'

    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='voter_codes')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='voter_codes')
    code = models.CharField(max_length=10, unique=True, db_index=True)
    is_used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('election', 'student')
        ordering = ['student__grade__sequence', 'student__admission_number']

    def __str__(self):
        return f"{self.student.admission_number} - {self.code}"

    @classmethod
    def generate_code(cls):
        return ''.join(secrets.choice(cls.CODE_ALPHABET) for _ in range(8))


# ----------------------------------------------------------------------
# 5. Digital ballot box — votes are stored without voter identity
# ----------------------------------------------------------------------
class Vote(ElectionSchoolModel):
    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='votes')
    position = models.ForeignKey(ElectionPosition, on_delete=models.CASCADE, related_name='votes')
    candidate = models.ForeignKey(ElectionCandidate, on_delete=models.CASCADE, related_name='votes')
    # Polling station the ballot was cast at (stream, or grade for stream-less grades)
    station_stream = models.ForeignKey(StreamDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    station_grade = models.ForeignKey(GradeDefinition, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['election', 'position']),
            models.Index(fields=['election', 'candidate']),
        ]


# ----------------------------------------------------------------------
# 5b. Voting station links — teacher-gated public voting device
# ----------------------------------------------------------------------
def _voting_token():
    return secrets.token_urlsafe(12)[:16]


class VotingLink(ElectionSchoolModel):
    """A shareable link + personal teacher PIN that unlocks a voting station
    (kiosk mode): the assigned teacher opens the link, enters their PIN once,
    then students walk up and vote with their voter codes one after another."""

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        PAUSED = 'PAUSED', 'Paused'
        CLOSED = 'CLOSED', 'Closed'

    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='voting_links')
    teacher = models.ForeignKey(
        TeacherProfile, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='voting_links',
        help_text="The teacher assigned to preside over this station.",
    )
    label = models.CharField(max_length=100, blank=True)  # e.g. "Main Hall — iPad 1"
    token = models.CharField(max_length=24, unique=True, default=_voting_token)
    teacher_pin_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(
        'portal.User', on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.label or 'Voting station'} → {self.election.title}"

    def set_pin(self, pin):
        import hashlib
        self.teacher_pin_hash = hashlib.sha256(f'{self.pk}:{pin}'.encode()).hexdigest()

    def check_pin(self, pin):
        import hashlib
        if not self.teacher_pin_hash:
            return False
        return self.teacher_pin_hash == hashlib.sha256(f'{self.pk}:{pin}'.encode()).hexdigest()

    @staticmethod
    def new_pin():
        return ''.join(secrets.choice(string.digits) for _ in range(6))

    @property
    def is_usable(self):
        return self.status == self.Status.ACTIVE and self.election.is_open


# ----------------------------------------------------------------------
# 6. Campaign corner — public comments on the candidates
# ----------------------------------------------------------------------
class CampaignComment(ElectionSchoolModel):
    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name='comments')
    candidate = models.ForeignKey(ElectionCandidate, on_delete=models.CASCADE, related_name='comments',
                                  null=True, blank=True)
    author_name = models.CharField(max_length=100)
    body = models.TextField()
    is_hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.author_name}: {self.body[:40]}"
