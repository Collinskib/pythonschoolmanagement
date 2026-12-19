import time
import logging
from django.core.cache import cache
from django.http import HttpResponseForbidden, JsonResponse
from django.conf import settings
from django.shortcuts import redirect


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def log_activity(request, action, details='', category='OTHER'):
    """Write a human-readable audit entry for the current request's actor."""
    from portal.models import ActivityLog
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated and getattr(user, 'school', None)):
        return
    request._activity_logged = True
    actor = f"{user.get_full_name() or user.username} ({user.role})"
    ActivityLog.objects.create(
        school=user.school,
        user=user,
        actor_name=actor,
        action=action[:255],
        category=category,
        method=request.method,
        path=request.path[:500],
        details=details,
        ip_address=_client_ip(request),
    )

logger = logging.getLogger(__name__)

from django.utils import timezone
from django.contrib import messages

class SubscriptionMiddleware:
    """
    Checks if the school's Pro subscription has expired and updates its status.
    This ensures that any user activity triggers the expiry check if it hasn't happened yet.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and getattr(request.user, 'school', None):
            school = request.user.school
            if school.is_paid and school.pro_expiry_date:
                if school.pro_expiry_date < timezone.now().date():
                    school.is_paid = False
                    school.save(update_fields=['is_paid'])
                    messages.warning(request, "Your Pro subscription has expired. Please upgrade to continue enjoying premium features.")
        
        return self.get_response(request)


class SchoolApprovalMiddleware:
    """
    Blocks every portal view for users whose school is not yet approved.
    New schools start as PENDING and stay on a holding page until a site
    admin approves them — prevents spam signups from getting a working copy
    of the system.
    """
    EXEMPT_URL_NAMES = {
        'pending_approval', 'logout', 'login', 'parent_login_redirect',
        'api_login', 'api_logout', 'password_reset', 'password_reset_done',
        'password_reset_confirm', 'password_reset_complete',
        'download_credentials', 'download_template', 'download_teacher_template',
    }
    EXEMPT_NAMESPACES = {'admin', 'account'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return None

        school = getattr(user, 'school', None)
        if not school or school.approval_status == 'APPROVED':
            return None

        match = getattr(request, 'resolver_match', None)
        if match:
            if match.namespace in self.EXEMPT_NAMESPACES:
                return None
            if match.url_name in self.EXEMPT_URL_NAMES:
                return None

        if '/api/' in request.path or request.path.startswith('/api/'):
            return JsonResponse({'error': 'School account is pending approval.'}, status=403)
        if request.path.startswith(settings.MEDIA_URL):
            return None

        return redirect('portal:pending_approval')


class ActivityLogMiddleware:
    """
    Audit trail: logs every successful mutating request (POST/PUT/PATCH/DELETE)
    made by a school member, so admins can see who changed or deleted what.
    Views can write richer entries via log_activity() — those suppress the
    generic entry for the same request.
    """
    SKIP_NAME_PARTS = ('heartbeat', 'typing', 'presence', 'online')
    SKIP_EXACT_NAMES = {'login', 'logout', 'api_login', 'api_logout', 'pending_approval'}
    SENSITIVE_KEYS = {'password', 'csrfmiddlewaretoken', 'token', 'secret',
                      'old_password', 'new_password', 'new_password1', 'new_password2'}
    MUTATING_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        try:
            self._maybe_log(request, response)
        except Exception as e:
            logger.error(f"ActivityLog error: {e}")

        return response

    def _maybe_log(self, request, response):
        if request.method not in self.MUTATING_METHODS:
            return
        if response.status_code >= 400:
            return
        if getattr(request, '_activity_logged', False):
            return

        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated and getattr(user, 'school', None)):
            return

        if request.path.startswith((settings.STATIC_URL, settings.MEDIA_URL, '/admin/', '/api/')) \
                or '/api/' in request.path:
            return

        match = getattr(request, 'resolver_match', None)
        url_name = match.url_name if match else ''
        if url_name in self.SKIP_EXACT_NAMES:
            return
        if any(part in url_name for part in self.SKIP_NAME_PARTS):
            return

        # Summarize submitted fields, redacting secrets
        try:
            params = []
            for key, values in request.POST.lists():
                if key.lower() in self.SENSITIVE_KEYS or 'password' in key.lower():
                    params.append(f"{key}=***")
                else:
                    vals = ', '.join(str(v)[:60] for v in values[:4])
                    params.append(f"{key}={vals}")
            details = '; '.join(params)[:900]
        except Exception:
            details = ''

        lowered = f"{request.method} {url_name} {request.path}".lower()
        if request.method == 'DELETE' or 'delete' in lowered or 'remove' in lowered:
            category = 'DELETE'
        elif 'create' in lowered or 'add' in lowered or 'register' in lowered:
            category = 'CREATE'
        else:
            category = 'UPDATE'

        log_activity(
            request,
            action=f"{request.method} {request.path}",
            details=details,
            category=category,
        )


class RateLimitMiddleware:
    """
    Robust Rate Limiting Middleware using Django's Cache.
    Configured for multi-process isolation by recommending DatabaseCache for production.
    """
    def __init__(self, get_response):
        self.get_response = get_response
        # Default: 100 requests per minute
        self.rate_limit = getattr(settings, 'RATE_LIMIT', 100)
        self.time_window = getattr(settings, 'RATE_LIMIT_WINDOW', 60)

    def __call__(self, request):
        # We only apply rate limiting to the portal or specific paths if needed
        # but here we apply it globally as requested.
        
        # Skip rate limiting for static assets
        if request.path.startswith(settings.STATIC_URL):
            return self.get_response(request)

        ip = self.get_client_ip(request)
        cache_key = f"ratelimit_{ip}"
        
        try:
            # Atomic operation if using Redis/Memcached, but for DB cache we manage the state
            request_data = cache.get(cache_key)
            current_time = time.time()

            if request_data is None:
                # First request or cache expired
                request_data = {'count': 1, 'start_time': current_time}
            else:
                # Check if window has expired
                if current_time - request_data['start_time'] > self.time_window:
                    request_data = {'count': 1, 'start_time': current_time}
                else:
                    request_data['count'] += 1
            
            # Save back to cache
            cache.set(cache_key, request_data, self.time_window)

            # Check if threshold exceeded
            if request_data['count'] > self.rate_limit:
                logger.warning(f"Rate limit exceeded for IP: {ip}")
                return HttpResponseForbidden("Too many requests. Please try again later.")

        except Exception as e:
            # Fallback behavior: if cache is down, we allow the request but log the error
            # This prevents a cache failure from taking down the whole site.
            logger.error(f"RateLimit Cache Error: {e}")
            # Optional: Implement a secondary fallback or just pass through
            pass

        return self.get_response(request)

    def get_client_ip(self, request):
        """Extracts the client IP address, handling proxy headers securely."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            # We trust the immediate sender (rightmost IP) or the one before it if configured.
            # In a typical setup, the client controls the leftmost IPs.
            # For simplicity and general safety, we'll take the first IP but note it can be spoofed.
            # A better approach is to use django-ipware or check against a list of trusted proxies.
            ips = [ip.strip() for ip in x_forwarded_for.split(',')]
            # Reverse and find the first non-private IP from the right if possible
            for ip in reversed(ips):
                if not self.is_private_ip(ip):
                    return ip
            return ips[0]
        return request.META.get('REMOTE_ADDR')

    def is_private_ip(self, ip):
        """Rudimentary check for private IP ranges."""
        private_prefixes = ('10.', '172.16.', '172.17.', '172.18.', '172.19.', 
                            '172.20.', '172.21.', '172.22.', '172.23.', '172.24.', 
                            '172.25.', '172.26.', '172.27.', '172.28.', '172.29.', 
                            '172.30.', '172.31.', '192.168.', '127.')
        return any(ip.startswith(prefix) for prefix in private_prefixes)


class CanonicalHostMiddleware:
    """301-redirect host variants (www, or any subdomain of the canonical
    host) onto the single canonical host so search engines index exactly
    one copy of every page. Inert in DEBUG and for unrelated hosts (local
    IPs used in testing)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, 'DEBUG', False):
            canonical = getattr(settings, 'CANONICAL_HOST', 'mwalimuease.com').lower()
            host = request.get_host().split(':')[0].lower()
            if host != canonical and (host == f'www.{canonical}' or host.endswith(f'.{canonical}')):
                return redirect(f'https://{canonical}{request.get_full_path()}', permanent=True)
        return self.get_response(request)


class PrivacyNoticeMiddleware:
    """Prompt migrated users to review the active privacy notice.

    Profiles are created by the existing-user migration. Accounts created after
    registration capture already carry an acknowledgement, while test/legacy
    accounts without a profile are not unexpectedly locked out. Dismissing the
    prompt only defers it for the current browser session.
    """
    EXEMPT_URL_NAMES = {
        'privacy_review', 'privacy_review_later', 'communication_settings',
        'logout', 'login', 'parent_login_redirect', 'password_reset',
        'password_reset_done', 'password_reset_confirm', 'password_reset_complete',
        'marketing_stop', 'privacy', 'communication_policy', 'pending_approval',
        'download_credentials', 'api_login', 'api_logout',
    }
    EXEMPT_NAMESPACES = {'admin', 'account'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated and getattr(user, 'school', None)):
            return None
        if user.is_superuser:
            return None

        match = getattr(request, 'resolver_match', None)
        if match:
            if match.namespace in self.EXEMPT_NAMESPACES or match.url_name in self.EXEMPT_URL_NAMES:
                return None
        if request.path.startswith((settings.STATIC_URL, settings.MEDIA_URL)) or '/api/' in request.path:
            return None

        from portal.communications import active_notice, profile_for
        notice = active_notice()
        if notice is None:
            return None
        profile = profile_for(user, create=False)
        if profile is None:
            return None
        current = (profile.notice_version_id == notice.id and profile.notice_acknowledged_at)
        if current or request.session.get('privacy_notice_later') == notice.version:
            return None
        return redirect('portal:privacy_review')
