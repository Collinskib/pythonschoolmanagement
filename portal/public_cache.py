"""Small server-side cache for high-volume anonymous public pages."""

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse

NEWS_PAGE_CACHE_TIMEOUT = 300


def _is_cacheable_public_request(request):
    if request.method != 'GET':
        return False
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        return False
    session_cookie = getattr(settings, 'SESSION_COOKIE_NAME', 'sessionid')
    return not request.COOKIES.get(session_cookie)


def _news_cache_key(request, label):
    key = f'public-news:v1:{label}:{request.path}'
    page = request.GET.get('page', '')
    if page:
        key += f':page:{page[:12]}'
    return key


def cached_public_page(request, label, produce, timeout=NEWS_PAGE_CACHE_TIMEOUT):
    if not getattr(settings, 'PUBLIC_PAGE_CACHE_ENABLED', True):
        return produce()
    if not _is_cacheable_public_request(request):
        return produce()

    key = _news_cache_key(request, label)
    payload = cache.get(key)
    if payload is not None:
        return HttpResponse(payload['content'], content_type=payload['content_type'])

    response = produce()
    if hasattr(response, 'render') and not response.is_rendered:
        response.render()
    if response.status_code == 200 and not response.streaming:
        cache.set(key, {
            'content': response.content,
            'content_type': response.get('Content-Type', 'text/html; charset=utf-8'),
        }, timeout)
    return response
