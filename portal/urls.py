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
    path('dashboard/', views.dashboard_view, name='dashboard'),
    
    # Teacher Management
    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.add_teacher, name='add_teacher'),
    
    # Student Management
    path('students/', views.student_list, name='student_list'),
    path('students/add/', views.add_student, name='add_student'),
    
    # Structure (Grades/Streams)
    path('structure/', views.structure_view, name='structure'),

    # REMOVED: path('accounts/', include('allauth.urls')),  ← DELETE THIS LINE
]