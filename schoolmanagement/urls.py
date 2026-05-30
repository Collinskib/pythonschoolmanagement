"""
URL configuration for schoolmanagement project.
"""
import os
from django.http import HttpResponse
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include, re_path

def google_verify(request):
    """Serve the Google Search Console verification file directly from the project root."""
    # Try multiple possible locations for the file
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

urlpatterns = [
    path('2efa97311afa4f9c861406c7989e3408.txt', indexnow_verify),
    re_path(r'^google9b00928d4752cd62\.html/?$', google_verify),
    path('admin/', admin.site.urls),
    path('swaps/', include('swap.urls')),
    path('', include('portal.urls')), 
    path('accounts/', include('allauth.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)