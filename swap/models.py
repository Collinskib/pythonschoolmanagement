from django.db import models
from django.contrib.auth.hashers import make_password, check_password
from django.core.validators import RegexValidator

phone_validator = RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")

class SwapperUser(models.Model):
    """Isolated user table for teacher-swap feature. Stores hashed password in raw_password.
    No ForeignKeys to other project tables to keep this fully decoupled.
    """
    class SchoolLevel(models.TextChoices):
        PRIMARY = "PRIMARY", "Primary School"
        JUNIOR = "JUNIOR", "Junior Secondary (JSS)"
        SENIOR = "SENIOR", "Senior Secondary (High School)"

    full_name = models.CharField(max_length=255)
    email = models.EmailField(unique=True, db_index=True)
    phone = models.CharField(max_length=20, validators=[phone_validator], blank=True)
    raw_password = models.CharField(max_length=128)  # stores Django-style hashed password
    
    school_level = models.CharField(max_length=20, choices=SchoolLevel.choices, default=SchoolLevel.PRIMARY)
    
    # Registration details for the swap
    current_region = models.CharField(max_length=128, blank=True)
    current_county = models.CharField(max_length=128, blank=True)
    current_sub_county = models.CharField(max_length=128, blank=True)
    
    preferred_region = models.CharField(max_length=128, blank=True)
    preferred_county = models.CharField(max_length=128, blank=True)
    preferred_sub_county = models.CharField(max_length=128, blank=True)

    # Activity and Preferences
    last_seen = models.DateTimeField(null=True, blank=True)
    blocked_users = models.ManyToManyField('self', symmetrical=False, related_name='blocked_by', blank=True)
    pinned_peers = models.ManyToManyField('self', symmetrical=False, related_name='pinned_by', blank=True)
    
    # Safety and Terms
    terms_accepted = models.BooleanField(default=False)
    is_suspended = models.BooleanField(default=False)
    suspension_reason = models.TextField(blank=True)
    scam_warning_count = models.PositiveIntegerField(default=0)

    # Transient typing status (since we poll, we store it briefly)
    typing_to = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='typers')
    last_typing_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def set_password(self, raw_password: str) -> None:
        self.raw_password = make_password(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password(raw_password, self.raw_password)

    def clean(self):
        # basic sanitization
        if self.full_name:
            self.full_name = self.full_name.strip()
        if self.email:
            self.email = self.email.strip().lower()

    def __str__(self):
        return f"SwapperUser({self.email})"


class SwapRequest(models.Model):
    """Standalone swap request model. Indexes added for efficient lookups by locations.
    """
    swapper = models.ForeignKey('swap.SwapperUser', on_delete=models.CASCADE, related_name='swap_requests')

    school_level = models.CharField(max_length=20, choices=SwapperUser.SchoolLevel.choices, default=SwapperUser.SchoolLevel.PRIMARY)

    current_region = models.CharField(max_length=128, db_index=True, blank=True)
    current_county = models.CharField(max_length=128, db_index=True)
    current_sub_county = models.CharField(max_length=128, db_index=True)
    current_school_name = models.CharField(max_length=255, blank=True)

    preferred_region = models.CharField(max_length=128, db_index=True, blank=True)
    preferred_county = models.CharField(max_length=128, db_index=True)
    preferred_sub_county = models.CharField(max_length=128, db_index=True)

    subjects = models.CharField(max_length=255, blank=True) # Subject combination

    likes = models.ManyToManyField('swap.SwapperUser', related_name='liked_requests', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['current_region', 'current_county', 'current_sub_county']),
            models.Index(fields=['preferred_region', 'preferred_county', 'preferred_sub_county']),
        ]

    def __str__(self):
        return f"SwapRequest({self.swapper_id}: {self.current_county}->{self.preferred_county})"


class SwapMessage(models.Model):
    """Lightweight peer-to-peer messaging between SwapperUser instances.
    Only references SwapperUser (isolated)."""
    sender = models.ForeignKey('swap.SwapperUser', related_name='sent_messages', on_delete=models.CASCADE)
    recipient = models.ForeignKey('swap.SwapperUser', related_name='received_messages', on_delete=models.CASCADE)
    body = models.TextField()
    sent_at = models.DateTimeField(auto_now_add=True)
    read = models.BooleanField(default=False)

    def __str__(self):
        return f"SwapMessage({self.sender_id}->{self.recipient_id} at {self.sent_at})"


class ReportedMessage(models.Model):
    """Stores reports from users about specific messages."""
    message = models.ForeignKey(SwapMessage, on_delete=models.CASCADE, related_name='reports')
    reporter = models.ForeignKey(SwapperUser, on_delete=models.CASCADE, related_name='filed_reports')
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Report({self.reporter_id} reported {self.message_id})"


class OpportunityVacancy(models.Model):
    """School opportunity listing shown beside teacher swaps."""
    class Category(models.TextChoices):
        TEACHING = 'TEACHING', 'Teaching staff'
        BOM = 'BOM', 'BOM teacher vacancies'

    category = models.CharField(max_length=20, choices=Category.choices, default=Category.TEACHING, db_index=True)
    title = models.CharField(max_length=180)
    subjects = models.CharField(max_length=180, blank=True)
    school_name = models.CharField(max_length=180)
    county = models.CharField(max_length=120, blank=True)
    posted_by = models.CharField(max_length=160)
    contact = models.CharField(max_length=160, blank=True)
    requirements = models.TextField(blank=True)
    closing_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title
