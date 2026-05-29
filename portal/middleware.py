import time
import logging
from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.conf import settings

logger = logging.getLogger(__name__)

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
        """Extracts the client IP address, handling proxy headers."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
