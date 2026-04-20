"""
URL configuration for schoolmanagement project.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView
from portal.urls import edit_school_modal, update_school

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('portal.urls')),
    # Redirect root to dashboard (this will be overridden by the include above if not careful)
    path('', RedirectView.as_view(url='/dashboard/', permanent=False), name='root'),
    path('dashboard/edit-school/modal/', edit_school_modal, name='edit_school_modal'),
    path('dashboard/update-school/', update_school, name='update_school'),
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)