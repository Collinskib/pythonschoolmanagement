"""
URL configuration for schoolmanagement project.
"""
import os
from django.http import HttpResponse
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include, re_path

# --- SITEMAP FRAMEWORK IMPORTS ---
from django.contrib.sitemaps.views import sitemap
from assessments import link_views
from elections import link_views as elink_views
from elections import views as views_elections
from portal.views import BlogSitemap, PortalSitemap, CategorySitemap, SwapSitemap

sitemaps = {
    'blog': BlogSitemap,
    'categories': CategorySitemap,
    'pages': PortalSitemap,
    'swaps': SwapSitemap,
}

def google_verify(request):
    """Serve the Google Search Console verification file directly from the project root."""
    possible_paths = [
        os.path.join(settings.BASE_DIR, 'google9b00928d4752cd62.html'),
        '/media/collins/1d8e5071-ffd1-47e8-9c53-b786df44697b/pythonschoolmanagement/google9b00928d4752cd62.html',
    ]
    
    for file_path in possible_paths:
        if os.path.exists(file_path):
            try:
                with open(file_path, 'rb') as f:
                    return HttpResponse(f.read(), content_type="text/html")
            except Exception:
                continue
                
    return HttpResponse("Verification file not found on server. Checked: " + str(possible_paths), status=404)

def indexnow_verify(request):
    """Serve the IndexNow verification key."""
    return HttpResponse("2efa97311afa4f9c861406c7989e3408", content_type="text/plain")

def favicon(request):
    """Serve the real favicon.ico at the web root — crawlers fetch it directly."""
    icon_path = os.path.join(settings.BASE_DIR, 'static', 'icons', 'favicon.ico')
    try:
        with open(icon_path, 'rb') as f:
            return HttpResponse(f.read(), content_type='image/x-icon')
    except OSError:
        return HttpResponse(status=404)

def robots_txt(request):
    """Serve the robots.txt file dynamically."""
    content = (
        "User-agent: *\n\n"
        "# Block access to authenticated system portals and application panels\n"
        "Disallow: /dashboard/\n"
        "Disallow: /marks/\n"
        "Disallow: /library/\n"
        "Disallow: /finance/\n"
        "Disallow: /analytics/\n"
        "Disallow: /admin/\n"
        "Disallow: /manage/\n"
        "Disallow: /api/\n"
        "Disallow: /docs/\n\n"
        "# Block access to user-specific setup, workflows, and search query noise\n"
        "Disallow: /setup-school/\n"
        "Disallow: /password-reset/\n"
        "Disallow: /search/\n"
        "Disallow: /filter/\n\n"
        "# Allow access to public landing, information, and marketing pages\n"
        "Allow: /\n"
        "Allow: /about/\n"
        "Allow: /support/\n"
        "Allow: /contact/\n"
        "Allow: /upgrade/\n"
        "Allow: /pricing/\n"
        "Allow: /brochure/\n"
        "Allow: /swap/\n"
        "Allow: /swap/standards/\n"
        "Allow: /news/\n"
        "Allow: /cbe-points-calculator/\n"
        "Allow: /cbe-analyzer/\n"
        "Allow: /tools/\n"
        "Allow: /privacy/\n"
        "Allow: /terms/\n\n"
        "# Host and Sitemap integration\n"
        "Host: https://mwalimuease.com\n"
        "Sitemap: https://mwalimuease.com/sitemap.xml\n"
    )
    return HttpResponse(content, content_type="text/plain")

urlpatterns = [
    # Search Engine & Index Verification Files
    path('2efa97311afa4f9c861406c7989e3408.txt', indexnow_verify),
    re_path(r'^google9b00928d4752cd62\.html/?$', google_verify),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('favicon.ico', favicon, name='favicon'),
    
    # SEO & Discoverability Maps
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='sitemap'),

    # Application System Core Paths
    path('admin/', admin.site.urls),
    path('swap/', include('swap.urls')),
    path('certificates/', include('certificates.urls')),
    path('payroll/', include('payroll.urls')),
    path('elections/', include('elections.urls')),
    path('assessments/', include('assessments.urls')),
    path('health/', include('health.urls')),
    path('meals/', include('meals.urls')),
    path('ops/', include('staffops.urls')),
    path('darasa/', include('darasa.urls')),
    path('learning/', include('learning.urls')),
    path('', include('feedback.urls')),
    # Public exam-link gate: /exam/<token>/ (upgrade blueprint §1)
    path('exam/<str:token>/', link_views.link_entry, name='exam_link_entry'),
    # Public voting-station gate: /vote/<token>/ (teacher PIN → kiosk)
    path('vote/<str:token>/', elink_views.voting_station, name='voting_station'),
    # Public shareable election booth: /v/<token>/ (voter code only, no login)
    path('v/<str:token>/', views_elections.vote_booth, name='vote_booth'),
    path('', include('portal.urls')),
    path('accounts/', include('allauth.urls')),
    path('passkeys/', include('passkeys.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
