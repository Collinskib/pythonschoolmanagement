from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.conf import settings
import time

class RateLimitMiddleware:
    """
    Simple Rate Limiting Middleware.
    Limits requests based on IP address.
    Default: 100 requests per minute.
    """
    def __init__(self, get_response):
        self.get_response = get_response
        self.rate_limit = getattr(settings, 'RATE_LIMIT', 100)  # requests
        self.time_window = getattr(settings, 'RATE_LIMIT_WINDOW', 60)  # seconds

    def __call__(self, request):
        # Only rate limit if not in DEBUG mode (optional, but good for local dev)
        # For this project, let's keep it active even in DEBUG to demonstrate functionality
        
        # Get client IP
        ip = self.get_client_ip(request)
        cache_key = f"ratelimit_{ip}"
        
        # Get current data from cache
        request_data = cache.get(cache_key, {'count': 0, 'start_time': time.time()})
        
        current_time = time.time()
        
        # If time window passed, reset
        if current_time - request_data['start_time'] > self.time_window:
            request_data = {'count': 1, 'start_time': current_time}
        else:
            request_data['count'] += 1
            
        # Update cache
        cache.set(cache_key, request_data, self.time_window)
        
        # Check limit
        if request_data['count'] > self.rate_limit:
            return HttpResponseForbidden("Too many requests. Please try again later. (Rate Limit Exceeded)")
            
        return self.get_response(request)

    def get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
