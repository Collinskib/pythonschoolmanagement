"""Centralized role-based authorization for support-staff operations.

A SUPPORT_STAFF user gets capabilities through ``SupportStaffProfile.ops_role``
(assigned per school by an admin). ``revoked_at`` on the profile — or a
deactivated user — removes every capability immediately.

Admins (``User.Role.ADMIN``) always pass every capability check.
"""
from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect

from portal.models import OpsRole, User


def get_ops_profile(user):
    """The user's active SupportStaffProfile, or None (revoked/missing)."""
    if not getattr(user, 'is_authenticated', False):
        return None
    profile = getattr(user, 'support_staff_profile', None)
    if profile is None or profile.revoked_at is not None or not user.is_active:
        return None
    return profile


def ops_role(user):
    """Assigned OpsRole value for a support-staff user, '' otherwise."""
    profile = get_ops_profile(user)
    return profile.ops_role if profile else ''


def has_ops_role(user, *roles):
    """True for ADMIN, or a support-staff member holding one of ``roles``."""
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.role == User.Role.ADMIN:
        return True
    if user.role != User.Role.SUPPORT_STAFF:
        return False
    return ops_role(user) in roles


# Capability shorthands used by decorators, views and templates.
def can_finance(user):
    return has_ops_role(user, OpsRole.BURSAR)


def can_library(user):
    return has_ops_role(user, OpsRole.LIBRARIAN)


def can_newsletters(user):
    return has_ops_role(user, OpsRole.SECRETARY)


def can_leaveout(user):
    return has_ops_role(user, OpsRole.SECRETARY)


def can_gate(user):
    return has_ops_role(user, OpsRole.WATCHMAN)


def can_inventory(user):
    return has_ops_role(user, OpsRole.STOREKEEPER)


def can_kitchen(user):
    return has_ops_role(user, OpsRole.COOK)


def can_kitchen_review(user):
    return has_ops_role(user, OpsRole.STOREKEEPER)


def ops_required(*roles):
    """View decorator: ADMIN or a support-staff member holding one of ``roles``.

    Anonymous users are sent to login; everyone else gets an access-denied
    redirect to their own dashboard."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('portal:login')
            if has_ops_role(request.user, *roles):
                return view_func(request, *args, **kwargs)
            messages.error(request, "Access Denied: you do not have permission for this section.")
            return redirect(_home_for(request.user))
        return _wrapped
    return decorator


def _home_for(user):
    """The dashboard a user belongs on — used for access-denied redirects."""
    if user.role == User.Role.SUPPORT_STAFF and ops_role(user):
        return 'staffops:home'
    if user.role == User.Role.SUPPORT_STAFF:
        return 'portal:support_staff_home'
    return 'portal:dashboard'
