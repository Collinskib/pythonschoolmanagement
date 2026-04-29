from django.urls import include, path
from django.views.generic import RedirectView
from . import views

app_name = 'portal'

urlpatterns = [
    # Root redirect
    path('', RedirectView.as_view(pattern_name='portal:login', permanent=False)),

    # Auth & Setup
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('setup-school/', views.school_setup, name='school_setup'),
    path('complete-setup/', views.complete_setup, name='complete_setup'),
    path('download-credentials/', views.download_credentials, name='download_credentials'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    
    # Teacher Management
    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.add_teacher, name='add_teacher'),
    
    # Student Management
    path('students/', views.student_list, name='student_list'),
    path('students/add/', views.add_student, name='add_student'),
    
    # Structure (Grades/Streams)
    path('structure/', views.structure_view, name='structure'),
    path('structure/init/', views.initialize_standard_structure, name='init_structure'),
    path('structure/add-stream/', views.add_stream, name='add_stream'),
    path('structure/bulk-streams/', views.bulk_manage_streams, name='bulk_streams'),
    path('structure/delete-stream/<int:stream_id>/', views.delete_stream, name='delete_stream'),
    path('structure/delete-grade/<int:grade_id>/', views.delete_grade, name='delete_grade'),

    # Assessment Settings
    path('assessments/', views.assessment_settings, name='assessment_settings'),
    path('assessments/delete/<int:assessment_id>/', views.delete_assessment, name='delete_assessment'),

    # Admin Profile & Credentials
    path('profile/', views.admin_profile, name='admin_profile'),
]