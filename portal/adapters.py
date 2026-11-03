import logging
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.contrib import messages

User = get_user_model()
logger = logging.getLogger(__name__)

class SafeSocialAccountAdapter(DefaultSocialAccountAdapter):
    """
    Custom adapter to safely handle social login and account linking.
    Prevents account hijacking by ensuring unique email matches.
    """

    def pre_social_login(self, request, sociallogin):
        """
        Called after social authentication but before the user is logged in.
        """
        # Skip if the account is already connected
        if sociallogin.is_existing:
            return

        # Extract email from social account extra_data
        email = sociallogin.account.extra_data.get('email', '').lower()
        if not email:
            return

        try:
            # Query for existing users with this email (case-insensitive)
            user_qs = User.objects.filter(email__iexact=email)
            user_count = user_qs.count()

            if user_count > 1:
                # CRITICAL: Collision detected. Blindly linking could hijack the wrong account.
                error_msg = f"Multiple accounts associated with email {email}. Security policy prevents automatic linking."
                logger.error(f"Social Login Collision: {error_msg}")
                # Raise ValidationError which allauth handles by showing an error page/message
                raise ValidationError(error_msg)

            elif user_count == 1:
                # Exactly one user found - safe to link
                existing_user = user_qs.first()
                
                # Perform the connection
                sociallogin.connect(request, existing_user)
                logger.info(f"Successfully linked social account for {email} to existing user ID {existing_user.pk}")
            
            else:
                # No existing user found, allauth will proceed to create a new one
                pass

        except ValidationError:
            # Re-raise validation errors for allauth to handle
            raise
        except Exception as e:
            # Log unexpected errors and prevent silent failure of security logic
            logger.exception(f"Unexpected error during social account linking for {email}: {e}")
            # In case of system error, we prefer to fail safe (reject login) than to fail open
            raise ValidationError("An internal error occurred during social login. Please try again or use manual login.")

    def get_login_redirect_url(self, request):
        """Send users straight to dashboard after login."""
        from django.urls import reverse
        return reverse('portal:dashboard')

    def _ensure_setup_complete(self, user):
        """Helper to ensure user profile state is consistent."""
        if user and user.pk and user.school_id:
            if not user.role:
                user.role = 'ADMIN'
            if not user.has_completed_setup:
                user.has_completed_setup = True
                user.save(update_fields=['has_completed_setup', 'role'])
