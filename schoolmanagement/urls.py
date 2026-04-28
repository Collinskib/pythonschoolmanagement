"""
URL configuration for schoolmanagement project.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('portal.urls')), 
    path('accounts/', include('allauth.urls')),  # ← allauth handles Google callback
 # or however you're including portal
    path('', RedirectView.as_view(url='/login/', permanent=False)),  # ← add this
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)