"""Access control for the feedback system.

Three distinct gates:
- tester:        FeedbackAccess.enabled — may use the widget & teacher pages
- developer:     superuser or active DeveloperAccess — /developer/feedback/
- api developer: DeveloperApiToken bearer, or a session developer (GET only)
"""
from functools import wraps

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect

from .models import DeveloperAccess, DeveloperApiToken, FeedbackAccess


def is_tester(user) -> bool:
    return FeedbackAccess.is_enabled(user)


def tester_required(view_func):
    """Gate for the widget submission endpoint and the reporter dashboard."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if request.path.startswith('/api/'):
                return JsonResponse({'error': 'Authentication required.'}, status=401)
            return redirect('portal:login')
        if not is_tester(request.user):
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or \
                    request.content_type == 'multipart/form-data':
                return JsonResponse(
                    {'error': 'Visual feedback is not enabled for this account.'},
                    status=403)
            messages.error(
                request,
                'Visual feedback mode is not enabled for this account.')
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def get_developer_access(user):
    """Return ('full' | 'read' | 'write'|'none') style capabilities, or None."""
    if not (user and user.is_authenticated):
        return None
    if user.is_superuser:
        return {'read': True, 'write': True, 'superuser': True}
    try:
        access = user.developer_access
    except DeveloperAccess.DoesNotExist:
        return None
    if not access.is_active:
        return None
    return {'read': access.can_read, 'write': access.can_write,
            'superuser': False}


def is_developer(user) -> bool:
    return bool(get_developer_access(user))


def developer_required(view_func):
    """Gate for the developer dashboard. Read access suffices to view."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        caps = get_developer_access(request.user)
        if not caps or not caps['read']:
            messages.error(request, 'Access denied: developer area.')
            return redirect('portal:dashboard')
        request.developer_caps = caps
        return view_func(request, *args, **kwargs)
    return _wrapped


def developer_write_required(view_func):
    """Gate for mutating developer actions (status, metadata, comments)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        caps = getattr(request, 'developer_caps', None) \
            or get_developer_access(request.user)
        if not caps or not caps['write']:
            messages.error(request, 'You have read-only developer access.')
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


# ----------------------------------------------------------------------
# API authentication
# ----------------------------------------------------------------------
def api_credentials(request):
    """Resolve API caller identity.

    Returns (user, can_write, auth_label) or None. Bearer tokens are checked
    first; a logged-in session developer may perform reads (writes via the
    session go through the HTML dashboard, which is CSRF-protected).
    """
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        token = DeveloperApiToken.resolve(header[7:].strip())
        if not token:
            return None
        return token.user, token.can_write, f'token:{token.name}'
    if request.user.is_authenticated:
        caps = get_developer_access(request.user)
        if caps and caps['read']:
            return request.user, False, 'session'
    return None
