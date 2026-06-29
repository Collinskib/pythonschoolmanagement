import time
import logging
from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.conf import settings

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
