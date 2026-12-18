from django.apps import AppConfig


class PortalConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'portal'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        def _flag_nav_intro(sender, request, user, **kwargs):
            request.session['nav_intro'] = True

        user_logged_in.connect(_flag_nav_intro, dispatch_uid='portal_nav_intro')

        # Importing this module registers onboarding milestone receivers.
        from . import activation  # noqa: F401
