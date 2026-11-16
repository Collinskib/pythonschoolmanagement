from django.urls import path
from . import views

app_name = 'meals'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('plans/', views.plans, name='plans'),
    path('plans/save/', views.plan_save, name='plan_new'),
    path('plans/<int:pk>/save/', views.plan_save, name='plan_edit'),
    path('plans/<int:pk>/delete/', views.plan_delete, name='plan_delete'),
    path('assignments/', views.assignments, name='assignments'),
    path('assignments/save/', views.assignment_save, name='assignment_new'),
    path('assignments/<int:pk>/save/', views.assignment_save, name='assignment_edit'),
    path('assignments/<int:pk>/delete/', views.assignment_delete, name='assignment_delete'),
    path('daily/', views.daily, name='daily'),
    path('daily/save/', views.daily_save, name='daily_save'),
    path('kitchen/', views.kitchen_report, name='kitchen_report'),
    path('pdf/<str:kind>/', views.pdf_export, name='pdf_export'),
    path('export/', views.export, name='export'),
]
