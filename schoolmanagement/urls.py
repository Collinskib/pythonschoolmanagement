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
from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap

# Self-contained Static Sitemap that uses direct hardcoded paths to avoid NoReverseMatch errors
class ProductionStaticSitemap(Sitemap):
    priority = 0.8
    changefreq = 'weekly'

    def items(self):
        # Explicit path routing relative to your domain root
        return [
            '/',                  # Core Landing Page
            '/about/',            # About Us
            '/support/',          # Support / Contact Hub
            '/upgrade/',          # Upgrade / Pricing
            '/privacy/',          # Privacy Statement
            '/terms/',            # Terms of Service
            '/login/',            # User Login
            '/swap/',             # Swap Hub
            '/swap/standards/',   # Swap Standards
        ]

    def location(self, item):
        # Simply return the string paths defined above directly to the XML schema
        return item

sitemaps = {
    'static': ProductionStaticSitemap,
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
        "Disallow: /api/\n\n"
        "# Block access to user-specific setup, workflows, and search query noise\n"
        "Disallow: /setup-school/\n"
        "Disallow: /password-reset/\n"
        "Disallow: /search/\n"
        "Disallow: /filter/\n\n"
        "# Allow access to public landing, information, and marketing pages\n"
        "Allow: /\n"
        "Allow: /about/\n"
        "Allow: /support/\n"
        "Allow: /upgrade/\n"
        "Allow: /swap/\n"
        "Allow: /swap/standards/\n"
        "Allow: /blog/\n"
        "Allow: /privacy/\n"
        "Allow: /terms/\n"
        "Allow: /login/\n\n"
        "# Host and Sitemap integration\n"
        "Host: https://mwalimuease.comn"
        "Sitemap: https://mwalimuease.com/sitemap.xmln"
    )
    return HttpResponse(content, content_type="text/plain")

urlpatterns = [
    # Search Engine & Index Verification Files
    path('2efa97311afa4f9c861406c7989e3408.txt', indexnow_verify),
    re_path(r'^google9b00928d4752cd62\.html/?$', google_verify),
    path('robots.txt', robots_txt, name='robots_txt'),
    
    # SEO & Discoverability Maps
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='django.contrib.sitemaps.views.sitemap'),

    # Application System Core Paths
    path('admin/', admin.site.urls),
    path('swap/', include('swap.urls')),
    path('', include('portal.urls')), 
    path('accounts/', include('allauth.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
