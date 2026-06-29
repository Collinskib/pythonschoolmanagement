from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase, RequestFactory, override_settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.messages.storage.fallback import FallbackStorage

from portal.middleware import SubscriptionMiddleware, RateLimitMiddleware
from portal.models import School

User = get_user_model()


def add_middleware(request):
    """Add session and message middleware to request for testing."""
    middleware = SessionMiddleware(lambda r: None)
    middleware.process_request(request)
    request.session.save()

    msg_middleware = MessageMiddleware(lambda r: None)
    msg_middleware.process_request(request)
    request._messages = FallbackStorage(request)


class SubscriptionMiddlewareTests(TestCase):
    """Tests for SubscriptionMiddleware."""

    def setUp(self):
        self.factory = RequestFactory()
        self.school = School.objects.create(
            name="Test School", code="TST001", is_paid=True,
            pro_expiry_date=date.today() + timedelta(days=30)
        )
        self.user = User.objects.create_user(
            username="admin", password="pass", school=self.school
        )

    def get_response(self, request):
        return None

    def test_active_subscription_not_modified(self):
        request = self.factory.get('/dashboard/')
        request.user = self.user
        add_middleware(request)

        middleware = SubscriptionMiddleware(lambda r: r)
        middleware(request)

        self.school.refresh_from_db()
        self.assertTrue(self.school.is_paid)

    def test_expired_subscription_deactivated(self):
        self.school.pro_expiry_date = date.today() - timedelta(days=1)
        self.school.save()

        request = self.factory.get('/dashboard/')
        request.user = self.user
        add_middleware(request)

        middleware = SubscriptionMiddleware(lambda r: r)
        middleware(request)

        self.school.refresh_from_db()
        self.assertFalse(self.school.is_paid)

    def test_no_school_does_not_crash(self):
        user_no_school = User.objects.create_user(
            username="noschool", password="pass"
        )
        request = self.factory.get('/dashboard/')
        request.user = user_no_school
        add_middleware(request)

        middleware = SubscriptionMiddleware(lambda r: r)
        # Should not raise
        middleware(request)

    def test_unauthenticated_user_passes_through(self):
        from django.contrib.auth.models import AnonymousUser
        request = self.factory.get('/dashboard/')
        request.user = AnonymousUser()
        add_middleware(request)

        middleware = SubscriptionMiddleware(lambda r: r)
        # Should not raise
        middleware(request)

    def test_unpaid_school_not_modified(self):
        self.school.is_paid = False
        self.school.save()

        request = self.factory.get('/dashboard/')
        request.user = self.user
        add_middleware(request)

        middleware = SubscriptionMiddleware(lambda r: r)
        middleware(request)

        self.school.refresh_from_db()
        self.assertFalse(self.school.is_paid)


@override_settings(RATE_LIMIT=5, RATE_LIMIT_WINDOW=60, STATIC_URL='/static/')
class RateLimitMiddlewareTests(TestCase):
    """Tests for RateLimitMiddleware."""

    def setUp(self):
        self.factory = RequestFactory()

    def test_request_under_limit_passes(self):
        from django.http import HttpResponse

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)

        request = self.factory.get('/dashboard/')
        request.META['REMOTE_ADDR'] = '1.2.3.4'

        response = middleware(request)
        self.assertEqual(response.status_code, 200)

    def test_request_over_limit_blocked(self):
        from django.http import HttpResponse
        from django.core.cache import cache
        cache.clear()

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)
        middleware.rate_limit = 5
        middleware.time_window = 60

        # Make 6 requests from same IP
        for i in range(6):
            request = self.factory.get('/dashboard/')
            request.META['REMOTE_ADDR'] = '10.0.0.1'
            response = middleware(request)

        # 6th request should be blocked (limit is 5)
        self.assertEqual(response.status_code, 403)

    def test_static_assets_skip_rate_limit(self):
        from django.http import HttpResponse

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)

        request = self.factory.get('/static/css/style.css')
        request.META['REMOTE_ADDR'] = '1.2.3.4'

        response = middleware(request)
        self.assertEqual(response.status_code, 200)

    def test_get_client_ip_from_remote_addr(self):
        from django.http import HttpResponse

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)

        request = self.factory.get('/test/')
        request.META['REMOTE_ADDR'] = '203.0.113.50'

        ip = middleware.get_client_ip(request)
        self.assertEqual(ip, '203.0.113.50')

    def test_get_client_ip_from_forwarded_header(self):
        from django.http import HttpResponse

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)

        request = self.factory.get('/test/')
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.50, 10.0.0.1'
        request.META['REMOTE_ADDR'] = '10.0.0.1'

        ip = middleware.get_client_ip(request)
        self.assertEqual(ip, '203.0.113.50')

    def test_is_private_ip(self):
        from django.http import HttpResponse

        def get_response(request):
            return HttpResponse("OK")

        middleware = RateLimitMiddleware(get_response)

        self.assertTrue(middleware.is_private_ip('10.0.0.1'))
        self.assertTrue(middleware.is_private_ip('192.168.1.1'))
        self.assertTrue(middleware.is_private_ip('172.16.0.1'))
        self.assertTrue(middleware.is_private_ip('127.0.0.1'))
        self.assertFalse(middleware.is_private_ip('203.0.113.50'))
        self.assertFalse(middleware.is_private_ip('8.8.8.8'))
