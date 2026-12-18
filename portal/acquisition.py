"""First-touch acquisition attribution for public acquisition experiments."""
from urllib.parse import urlparse

from django.conf import settings
from django.core import signing
from django.utils import timezone

COOKIE_NAME = 'me_acquisition'
COOKIE_MAX_AGE = 60 * 60 * 24 * 180
SIGNING_SALT = 'portal.acquisition'
TRACKED_QUERY_PARAMS = (
    'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
    'acq_source', 'acq_medium', 'acq_campaign', 'ref',
)


def _bounded_ascii(value, max_bytes):
    return str(value).encode('ascii', 'ignore')[:max_bytes].decode('ascii', 'ignore')


def _referrer_host(request):
    referrer = request.META.get('HTTP_REFERER', '')
    if not referrer:
        return ''
    try:
        return urlparse(referrer).netloc.lower()
    except Exception:
        return ''


def get_acquisition(request):
    raw = request.COOKIES.get(COOKIE_NAME)
    if not raw:
        return None
    try:
        data = signing.loads(raw, salt=SIGNING_SALT, max_age=COOKIE_MAX_AGE)
    except signing.BadSignature:
        return None
    return data if isinstance(data, dict) else None


def capture_acquisition(request):
    """Remember the first public page/visit context for a prospective school.

    The signed cookie is deliberately small and contains no personal data. It
    avoids a database session write for high-volume anonymous content traffic,
    while still letting registration analysis connect activated schools back to
    the resource or article that first brought the administrator to the site.
    """
    user = getattr(request, 'user', None)
    if user and user.is_authenticated and getattr(user, 'school_id', None):
        return
    if get_acquisition(request) or getattr(request, '_acquisition_attribution', None):
        return

    query = {
        key: _bounded_ascii(request.GET.get(key, ''), 100)
        for key in TRACKED_QUERY_PARAMS if request.GET.get(key)
    }
    referrer_host = _referrer_host(request)
    host = request.get_host().lower()
    source = query.get('utm_source') or query.get('acq_source') or ''
    if not source:
        if referrer_host and referrer_host != host:
            source = referrer_host
        elif referrer_host == host:
            source = 'internal'
        else:
            source = 'direct'

    request._acquisition_attribution = {
        'landing_path': _bounded_ascii(request.path, 240),
        'source': _bounded_ascii(source, 120),
        'medium': _bounded_ascii(query.get('utm_medium') or query.get('acq_medium') or '', 120),
        'campaign': _bounded_ascii(query.get('utm_campaign') or query.get('acq_campaign') or '', 120),
        'referrer_host': _bounded_ascii(referrer_host, 120),
        'captured_at': timezone.now().isoformat(),
        **query,
    }


class AcquisitionAttributionMiddleware:
    """Write first-touch attribution without creating anonymous DB sessions."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        data = getattr(request, '_acquisition_attribution', None)
        if data:
            response.set_cookie(
                COOKIE_NAME,
                signing.dumps(data, salt=SIGNING_SALT),
                max_age=COOKIE_MAX_AGE,
                path='/',
                secure=not settings.DEBUG,
                httponly=True,
                samesite='Lax',
            )
        return response
