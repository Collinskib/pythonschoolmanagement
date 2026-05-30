from django.db import models
from django.contrib.auth.hashers import make_password, check_password
from django.core.validators import RegexValidator

phone_validator = RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")

class SwapperUser(models.Model):
    """Isolated user table for teacher-swap feature. Stores hashed password in raw_password.
    No ForeignKeys to other project tables to keep this fully decoupled.
    """
    full_name = models.CharField(max_length=255)
    email = models.EmailField(unique=True, db_index=True)
    phone = models.CharField(max_length=20, validators=[phone_validator], blank=True)
    raw_password = models.CharField(max_length=128)  # stores Django-style hashed password
    
    # Registration details for the swap
    current_region = models.CharField(max_length=128, blank=True)
    current_county = models.CharField(max_length=128, blank=True)
    current_sub_county = models.CharField(max_length=128, blank=True)
    
    preferred_region = models.CharField(max_length=128, blank=True)
    preferred_county = models.CharField(max_length=128, blank=True)
    preferred_sub_county = models.CharField(max_length=128, blank=True)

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

    current_region = models.CharField(max_length=128, db_index=True, blank=True)
    current_county = models.CharField(max_length=128, db_index=True)
    current_sub_county = models.CharField(max_length=128, db_index=True)
    current_school_name = models.CharField(max_length=255, blank=True)

    preferred_region = models.CharField(max_length=128, db_index=True, blank=True)
    preferred_county = models.CharField(max_length=128, db_index=True)
    preferred_sub_county = models.CharField(max_length=128, db_index=True)

    subjects = models.CharField(max_length=255, blank=True) # Subject combination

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
