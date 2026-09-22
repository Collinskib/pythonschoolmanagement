from django.urls import path
from . import views

app_name = 'certificates'

urlpatterns = [
    path('', views.certificate_list, name='list'),
    path('generate/simple/', views.generate_simple, name='generate_simple'),
    path('generate/bulk/', views.generate_bulk, name='generate_bulk'),
    path('<int:cert_id>/download/', views.download_certificate, name='download'),
    path('<int:cert_id>/preview/', views.preview_certificate, name='preview'),
    path('templates/<int:template_id>/', views.template_detail, name='template_detail'),
]
