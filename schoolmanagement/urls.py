"""
URL configuration for schoolmanagement project.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView, TemplateView

urlpatterns = [
    path('google9b00928d4752cd62.html', TemplateView.as_view(template_name='google9b00928d4752cd62.html', content_type='text/html')),
    path('admin/', admin.site.urls),
    path('', include('portal.urls')), 
    path('accounts/', include('allauth.urls')),  # ← allauth handles Google callback
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)