from django.urls import path
from . import views

app_name = 'health'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('records/', views.records, name='records'),
    path('records/new/', views.record_form, name='record_new'),
    path('records/<int:pk>/', views.record_detail, name='record_detail'),
    path('records/<int:pk>/pdf/', views.record_pdf, name='record_pdf'),
    path('records/<int:pk>/edit/', views.record_form, name='record_edit'),
    path('records/<int:pk>/delete/', views.record_delete, name='record_delete'),
    path('vitals/', views.vitals, name='vitals'),
    path('vitals/new/', views.vital_new, name='vital_new'),
    path('profiles/', views.profiles, name='profiles'),
    path('medications/', views.medications, name='medications'),
    path('medications/new/', views.medication_new, name='medication_new'),
    path('supplies/', views.supplies, name='supplies'),
    path('supplies/save/', views.supply_save, name='supply_new'),
    path('supplies/<int:pk>/save/', views.supply_save, name='supply_edit'),
    path('immunizations/', views.immunizations, name='immunizations'),
    path('immunizations/new/', views.immunization_new, name='immunization_new'),
]
