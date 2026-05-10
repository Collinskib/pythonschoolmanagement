from django.urls import include, path
from django.http import HttpResponse
from django.views.generic import RedirectView
from . import views

app_name = 'portal'

urlpatterns = [
    # Public Pages
    path('', views.landing_page, name='landing'),
    path('about/', views.about_page, name='about'),

    # Auth & Setup
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('setup-school/', views.school_setup, name='school_setup'),
    path('complete-setup/', views.complete_setup, name='complete_setup'),
    path('download-credentials/', views.download_credentials, name='download_credentials'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    
    # Staff / Teacher Management
    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.add_teacher, name='add_teacher'),
    path('teachers/<int:pk>/edit/', views.edit_teacher, name='edit_teacher'),
    path('teachers/<int:pk>/delete/', views.delete_teacher, name='delete_teacher'),

    
    # Student Management
    path('students/', views.student_list, name='student_list'),
    path('students/add/', views.add_student, name='add_student'),
    path('students/<int:pk>/edit/', views.edit_student, name='edit_student'),
    path('students/<int:pk>/delete/', views.delete_student, name='delete_student'),
    path('students/bulk-upload/', views.bulk_upload_students, name='bulk_upload'),
    path('students/download-template/', views.download_student_template, name='download_template'),
    path('students/print-registry/', views.print_student_registry, name='print_registry'),
    
    # Structure (Grades/Streams)
    path('structure/', views.structure_view, name='structure'),
    path('structure/init/', views.initialize_standard_structure, name='init_structure'),
    path('structure/add-stream/', views.add_stream, name='add_stream'),
    path('structure/bulk-streams/', views.bulk_manage_streams, name='bulk_streams'),
    path('structure/delete-stream/<int:stream_id>/', views.delete_stream, name='delete_stream'),
    path('structure/delete-grade/<int:grade_id>/', views.delete_grade, name='delete_grade'),
    path('structure/subjects/', views.subject_setup, name='subject_setup'),
    path('structure/subjects/delete/<int:subject_id>/', views.delete_subject, name='delete_subject'),
    path('structure/subjects/toggle-lab/<int:subject_id>/', views.toggle_subject_lab, name='toggle_subject_lab'),

    # Assessment Settings
    path('assessments/', views.assessment_settings, name='assessment_settings'),
    path('assessments/delete/<int:assessment_id>/', views.delete_assessment, name='delete_assessment'),

    # Marks Entry
    path('marks/entry/', views.marks_entry, name='marks_entry'),
    path('marks/get-students/', views.get_students_for_marks, name='get_students_for_marks'),

    # Admin Profile & Credentials
    path('profile/', views.admin_profile, name='admin_profile'),

    # Reports Section
    path('reports/', views.reports_home, name='reports_home'),
    path('reports/branding/', views.branding_setup, name='branding_setup'),
    path('reports/teachers/', views.class_teachers_setup, name='class_teachers_setup'),
    path('reports/subject-teachers/', views.subject_teachers_setup, name='subject_teachers_setup'),
    path('reports/subject-teachers/delete/<int:assignment_id>/', views.delete_subject_teacher, name='delete_subject_teacher'),
    path('reports/completion/', views.marks_completion_view, name='marks_completion'),
    path('reports/generate/', views.generate_reports, name='generate_reports'),
    path('reports/rankings/', views.view_rankings, name='view_rankings'),
    path('reports/broadsheet/', views.broadsheet_view, name='broadsheet'),
    path('reports/download-pdf/', views.download_report_pdf, name='download_report_pdf'),
    path('reports/preview-pdf/', views.preview_report_pdf, name='preview_report_pdf'),
    path('reports/download-xlsx/', views.download_reports_xlsx, name='download_reports_xlsx'),

    # Library Management
    path('library/', views.library_dashboard, name='library_dashboard'),
    path('library/books/', views.book_list, name='book_list'),
    path('library/books/add/', views.add_book, name='add_book'),
    path('library/books/<int:pk>/edit/', views.edit_book, name='edit_book'),
    path('library/books/<int:pk>/delete/', views.delete_book, name='delete_book'),
    path('library/categories/', views.manage_categories, name='manage_categories'),
    path('library/issue/', views.issue_book, name='issue_book'),
    path('library/borrowings/', views.borrowing_list, name='borrowing_list'),
    path('library/borrowings/<int:pk>/return/', views.return_book, name='return_book'),
    path('library/ajax/filtered-students/', views.get_filtered_students, name='get_filtered_students'),

    # Financial Management
    path('finance/', views.finance_dashboard, name='finance_dashboard'),
    path('finance/categories/', views.fee_categories, name='fee_categories'),
    path('finance/structure/', views.fee_structure, name='fee_structure'),
    path('finance/assign-bulk/', views.assign_fees_bulk, name='assign_fees_bulk'),
    path('finance/student/<int:student_id>/', views.student_finance_detail, name='student_finance_detail'),
    path('finance/payment/record/', views.record_payment, name='record_payment'),

    # Timetabling
    path('timetable/', views.timetable_dashboard, name='timetable_dashboard'),
    path('timetable/periods/', views.timetable_periods, name='timetable_periods'),
    path('timetable/periods/delete/<int:period_id>/', views.delete_timetable_period, name='delete_period'),
    path('timetable/assignments/', views.timetable_assignments, name='timetable_assignments'),
    path('timetable/assignments/edit-inline/<int:assignment_id>/', views.edit_assignment_inline, name='edit_assignment_inline'),
    path('timetable/edit/<int:stream_id>/', views.timetable_edit, name='timetable_edit'),
    path('timetable/auto-generate/<int:stream_id>/', views.auto_generate_timetable, name='auto_generate_timetable'),
    path('timetable/clear/<int:stream_id>/', views.delete_all_timetable_entries, name='delete_all_timetable_entries'),
    path('timetable/export-pdf/<int:stream_id>/', views.export_timetable_pdf, name='export_timetable_pdf'),
    path('timetable/locations/', views.manage_locations, name='manage_locations'),
    path('timetable/locations/delete/<int:location_id>/', views.delete_location, name='delete_location'),
    path('timetable/view/location/<int:location_id>/', views.view_location_timetable, name='view_location_timetable'),
    path('timetable/save-entry/', views.save_timetable_entry, name='save_timetable_entry'),
    path('timetable/delete-entry/', views.delete_timetable_entry, name='delete_timetable_entry'),
    path('timetable/view/class/<int:stream_id>/', views.view_class_timetable, name='view_class_timetable'),
    path('timetable/view/teacher/<int:teacher_id>/', views.view_teacher_timetable, name='view_teacher_timetable'),
    path('timetable/teacher-availability/<int:teacher_id>/', views.manage_teacher_availability, name='teacher_availability'),

    # SEO
    path('sitemap.xml', views.sitemap, name='sitemap'),
    path('robots.txt', lambda r: HttpResponse("User-agent: *\nAllow: /\nDisallow: /admin/\nSitemap: " + r.build_absolute_uri('/sitemap.xml'), content_type="text/plain")),
    ]