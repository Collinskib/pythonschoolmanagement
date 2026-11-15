from django.urls import path
from . import views

app_name = 'payroll'

urlpatterns = [
    path('', views.payroll_home, name='payroll_home'),

    # Staff directory & employment
    path('staff/', views.staff_directory, name='staff_directory'),
    path('staff/<int:pk>/employment/', views.employment_edit, name='employment_edit'),

    # Departments
    path('departments/', views.departments, name='departments'),
    path('departments/<int:pk>/delete/', views.department_delete, name='department_delete'),

    # Attendance
    path('attendance/', views.attendance_history, name='attendance_history'),
    path('attendance/mark/', views.attendance_mark, name='attendance_mark'),

    # Self-service time clock
    path('clock/', views.time_clock, name='time_clock'),
    path('clock/unlock/', views.clock_unlock_fallback, name='clock_unlock_fallback'),
    path('clock/punch/', views.clock_punch, name='clock_punch'),
    path('clock/face/enroll/', views.face_enroll, name='face_enroll'),
    path('clock/face/verify/', views.face_verify, name='face_verify'),
    path('clock/face/punch/', views.face_punch, name='face_punch'),

    # Leave
    path('leaves/', views.leave_list, name='leave_list'),
    path('leaves/apply/', views.leave_apply, name='leave_apply'),
    path('leaves/<int:pk>/decide/', views.leave_decide, name='leave_decide'),
    path('leaves/<int:pk>/cancel/', views.leave_cancel, name='leave_cancel'),
    path('leaves/<int:pk>/letter/', views.leave_letter_pdf, name='leave_letter'),

    # Designated approvers
    path('approvers/', views.approvers, name='approvers'),
    path('approvers/<int:pk>/delete/', views.approver_delete, name='approver_delete'),

    # Payroll records & workflow
    path('records/', views.payroll_records, name='payroll_records'),
    path('records/generate/', views.payroll_generate, name='payroll_generate'),
    path('records/bulk-generate/', views.payroll_bulk_generate, name='payroll_bulk_generate'),
    path('records/export/', views.payroll_export, name='payroll_export'),
    path('records/<int:pk>/edit/', views.payroll_edit, name='payroll_edit'),
    path('records/<int:pk>/<str:action>/', views.payroll_transition, name='payroll_transition'),
    path('records/<int:pk>/delete/', views.payroll_delete, name='payroll_delete'),

    # Payslips
    path('payslip/<int:pk>/', views.payslip, name='payslip'),
    path('my-payslips/', views.my_payslips, name='my_payslips'),

    # Notifications
    path('notifications/', views.notifications, name='notifications'),
]
