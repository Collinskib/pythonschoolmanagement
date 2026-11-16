"""Expose tester/developer flags so base templates can mount the widget."""
import logging

from django.db import DatabaseError

from .permissions import get_developer_access, is_tester

logger = logging.getLogger(__name__)

_OFF = {'FEEDBACK_ENABLED': False, 'FEEDBACK_IS_DEVELOPER': False}


def feedback_flags(request):
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated):
        return dict(_OFF)
    cached = getattr(user, '_feedback_flags', None)
    if cached is None:
        try:
            cached = {
                'FEEDBACK_ENABLED': is_tester(user),
                'FEEDBACK_IS_DEVELOPER': bool(get_developer_access(user)),
            }
        except DatabaseError:
            # feedback_* tables absent (pre-migration deploy window) —
            # silently leave the feature off rather than 500 every page.
            logger.warning('feedback tables unavailable; widget disabled')
            cached = dict(_OFF)
        user._feedback_flags = cached
    return cached
