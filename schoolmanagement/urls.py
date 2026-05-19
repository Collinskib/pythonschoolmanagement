"""
URL configuration for schoolmanagement project.
"""
import os
from django.http import HttpResponse
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include

def google_verify(request):
    """Serve the Google Search Console verification file directly from the project root."""
    file_path = os.path.join(settings.BASE_DIR, 'google9b00928d4752cd62.html')
    try:
        with open(file_path, 'r') as f:
            content = f.read()
        return HttpResponse(content, content_type="text/html")
    except FileNotFoundError:
        return HttpResponse("Verification file not found on server.", status=404)

urlpatterns = [
    path('google9b00928d4752cd62.html', google_verify),
    path('admin/', admin.site.urls),
    path('', include('portal.urls')), 
    path('accounts/', include('allauth.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)