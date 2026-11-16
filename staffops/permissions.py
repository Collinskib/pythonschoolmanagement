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


def can_clinic(user):
    return has_ops_role(user, OpsRole.NURSE)


def can_farm(user):
    return has_ops_role(user, OpsRole.FARM_MANAGER)


def can_student_list(user):
    """View-only student directory — several ops roles get it per the
    login-update blueprint (adding students stays admin-only)."""
    return has_ops_role(
        user, OpsRole.BURSAR, OpsRole.SECRETARY, OpsRole.FARM_MANAGER,
        OpsRole.NURSE, OpsRole.STOREKEEPER, OpsRole.COOK, OpsRole.WATCHMAN,
        OpsRole.LIBRARIAN)


def health_required(view_func):
    """Clinic: admin/teacher (staff_required set) or a NURSE ops member."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role in (User.Role.ADMIN, User.Role.TEACHER) or can_clinic(request.user):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Access Denied: clinic access requires the Nurse role.")
        return redirect(_home_for(request.user))
    return _wrapped


def meals_required(view_func):
    """Kitchen: admin/teacher, or COOK/STOREKEEPER ops members."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if (request.user.role in (User.Role.ADMIN, User.Role.TEACHER)
                or has_ops_role(request.user, OpsRole.COOK, OpsRole.STOREKEEPER)):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Access Denied: kitchen access requires the Cook or Storekeeper role.")
        return redirect(_home_for(request.user))
    return _wrapped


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
