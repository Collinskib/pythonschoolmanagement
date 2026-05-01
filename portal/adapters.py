# portal/adapters.py

from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialApp


class SafeSocialAccountAdapter(DefaultSocialAccountAdapter):

    def get_app(self, request, provider, client_id=None, config=None):
        try:
            from django.contrib.sites.models import Site
            site = Site.objects.get_current(request)
            qs = SocialApp.objects.filter(provider=provider, sites=site)
            if client_id:
                qs = qs.filter(client_id=client_id)
            app = qs.first()
            if app:
                return app
        except Exception:
            pass
        qs = SocialApp.objects.filter(provider=provider)
        if client_id:
            qs = qs.filter(client_id=client_id)
        app = qs.first()
        if app:
            return app
        return super().get_app(request, provider, client_id=client_id, config=config)

    def pre_social_login(self, request, sociallogin):
        """
        Called right after Google authenticates but before Django logs them in.
        """
        email = sociallogin.account.extra_data.get('email', '').lower()

        from django.contrib.auth import get_user_model
        User = get_user_model()

        # 1. If this social account already exists
        if sociallogin.is_existing:
            user = sociallogin.user
            # Ensure email is synced to User model
            if email and not user.email:
                user.email = email
                user.save(update_fields=['email'])

            # If they don't have a school, try to find one by email fallback
            if not user.school_id and email:
                linked_user = User.objects.filter(email__iexact=email, school__isnull=False).first()
                if linked_user:
                    user.school = linked_user.school
                    user.role = 'ADMIN'
                    user.has_completed_setup = True
                    user.save(update_fields=['school', 'role', 'has_completed_setup'])

            self._ensure_setup_complete(user)
            return

        if not email:
            return

        # 2. Try to find an existing user by email
        existing_user = User.objects.filter(email__iexact=email).order_by('date_joined').first()

        if existing_user:
            # Sync email if it was missing
            if not existing_user.email:
                existing_user.email = email
                existing_user.save(update_fields=['email'])

            self._ensure_setup_complete(existing_user)
            sociallogin.connect(request, existing_user)
        else:
            # Even if no user matches the email EXACTLY, check if we should link to a school
            # This handles cases where local users might have been created without an email
            # but we want this new social user to eventually find that school.
            # (We'll handle the actual school search in dashboard_view for new social users)
            pass
    def _ensure_setup_complete(self, user):
        """
        A Google/social user who has a school is always done with setup.
        """
        if user and user.pk and user.school_id:
            # If they have a school, they should be an ADMIN by default if they were the one who set it up
            if not user.role:
                user.role = 'ADMIN'

            if not user.has_completed_setup:
                user.has_completed_setup = True
                user.save(update_fields=['has_completed_setup', 'role'])

    def get_login_redirect_url(self, request):
        """Send Google users straight to dashboard after login."""
        from django.urls import reverse
        return reverse('portal:dashboard')