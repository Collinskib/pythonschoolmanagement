"""Canonical-URL helpers shared by templates and middleware.

Production serves one canonical host (``CANONICAL_HOST``, default
``mwalimuease.com``); every other host variant (www, http) is either
redirected by ``CanonicalHostMiddleware`` or pointed at the canonical
URL by the ``canonical_url`` context variable.
"""
from django.conf import settings


def canonical_host(request=None):
    if getattr(settings, 'DEBUG', False):
        if request is not None:
            return request.get_host()
        return 'localhost'
    return getattr(settings, 'CANONICAL_HOST', 'mwalimuease.com')


def canonical_url(request):
    """Absolute canonical URL for this request: canonical host + path.

    Query strings are dropped — they almost never change the substance of
    the page on this site (``?next=``, tracking params, etc.) — except
    ``page`` so paginated listings keep distinct canonicals.
    """
    scheme = request.scheme if getattr(settings, 'DEBUG', False) else 'https'
    url = f'{scheme}://{canonical_host(request)}{request.path}'
    page = request.GET.get('page', '')
    if page.isdigit() and page != '1':
        url = f'{url}?page={int(page)}'
    return url


def canonical_context(request):
    """Context processor exposing ``canonical_url`` to every template."""
    return {'canonical_url': canonical_url(request)}
