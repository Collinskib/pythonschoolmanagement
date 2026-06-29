from django.urls import include, path, reverse, reverse_lazy
from django.http import HttpResponse
from django.contrib.auth import views as auth_views
from . import views
from django.contrib.sitemaps.views import sitemap
from .views import BlogSitemap, PortalSitemap, CategorySitemap, SwapSitemap

app_name = 'portal'

sitemaps = {
    'blog': BlogSitemap,
    'categories': CategorySitemap,
    'pages': PortalSitemap,
    'swaps': SwapSitemap,
}

urlpatterns = [
    # 1. Public / SEO
    path('', views.landing_page, name='landing'),
    path('about/', views.about_page, name='about'),
    path('support/', views.support_page, name='support'),
    path('contact/', views.contact_page, name='contact'),
    path('privacy/', views.privacy_page, name='privacy'),
    path('terms/', views.terms_page, name='terms'),
    path('pricing/', views.pricing_page, name='pricing'),
    
    # Blogging System
    path('news/', views.BlogHomeView.as_view(), name='blog_home'),
    path('news/category/<slug:slug>/', views.BlogCategoryListView.as_view(), name='blog_category'),
    path('news/<slug:slug>/', views.BlogPostDetailView.as_view(), name='blog_detail'),

    # 2. Authentication
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('setup/', views.school_setup, name='school_setup'),
    path('setup/complete/', views.complete_setup, name='complete_setup'),
    path('setup/download-credentials/', views.download_credentials, name='download_credentials'),
    
    # Password Reset
    path('password-reset/', views.password_reset_request, name='password_reset'),
    path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(template_name='portal/public/password_reset_done.html'), name='password_reset_done'),
    path('password-reset/confirm/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(template_name='portal/public/password_reset_confirm.html', success_url=reverse_lazy('portal:password_reset_complete')), name='password_reset_confirm'),
    path('password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(template_name='portal/public/password_reset_complete.html'), name='password_reset_complete'),

    # 3. Core Dashboards
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('profile/', views.admin_profile, name='admin_profile'),
    path('profile/address/', views.school_address, name='school_address'),
    path('profile/motto/', views.school_motto, name='school_motto'),
    path('structure/', views.structure_view, name='structure'),
    path('structure/save/', views.save_structure, name='save_structure'),
    path('init-structure/', views.initialize_standard_structure, name='init_structure'),
    path('structure/bulk-streams/', views.bulk_manage_streams, name='bulk_streams'),
    path('structure/grade/delete/<int:grade_id>/', views.delete_grade, name='delete_grade'),
    path('structure/stream/add/', views.add_stream, name='add_stream'),
    path('structure/stream/delete/<int:stream_id>/', views.delete_stream, name='delete_stream'),
    
    # 4. Student Management
    path('students/', views.student_list, name='student_list'),
    path('students/add/', views.add_student, name='add_student'),
    path('students/<int:pk>/edit/', views.edit_student, name='edit_student'),
    path('students/<int:pk>/delete/', views.delete_student, name='delete_student'),
    path('students/bulk-upload/', views.bulk_upload_students, name='bulk_upload'),
    path('students/bulk-delete/', views.bulk_delete_students, name='bulk_delete'),
    path('students/template/download/', views.download_student_template, name='download_template'),
    path('students/registry/print/', views.print_student_registry, name='print_registry'),
    
    # Promotions & Alumni
    path('students/promote/', views.promote_students_view, name='promote_students'),
    path('students/revert/', views.revert_promotions_view, name='revert_promotions'),
    path('students/alumni/', views.alumni_list_view, name='alumni_list'),

    # 5. Teacher Management
    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.add_teacher, name='add_teacher'),
    path('teachers/<int:pk>/edit/', views.edit_teacher, name='edit_teacher'),
    path('teachers/<int:pk>/delete/', views.delete_teacher, name='delete_teacher'),
    
    # 6. Academic Setup
    path('academics/subjects/', views.subject_setup, name='subject_setup'),
    path('academics/subjects/delete/<int:subject_id>/', views.delete_subject, name='delete_subject'),
    path('academics/pathway-subjects/', views.pathway_subjects, name='pathway_subjects'),
    path('api/save-pathway-subjects/', views.save_pathway_subjects_api, name='save_pathway_subjects_api'),
    path('api/save-grade-subject-configuration/', views.save_grade_subject_configuration, name='save_grade_subject_configuration'),
    path('academics/assessments/', views.assessment_settings, name='assessment_settings'),
    path('academics/assessments/delete/<int:assessment_id>/', views.delete_assessment, name='delete_assessment'),
    path('api/pathway/create/', views.pathway_create_api, name='pathway_create_api'),
    
    # 7. Marks Entry
    path('marks/entry/', views.marks_entry, name='marks_entry'),
    path('marks/get-students/', views.get_students_for_marks, name='get_students_for_marks'),
    path('marks/bulk-upload/', views.bulk_upload_marks, name='bulk_upload_marks'),
    
    # 8. Reports
    path('reports/', views.reports_home, name='reports_home'),
    path('reports/generate/', views.generate_reports, name='generate_reports'),
    path('reports/check-requirements/', views.check_report_requirements, name='check_report_requirements'),
    path('reports/preview/pdf/', views.preview_report_pdf, name='preview_report_pdf'),
    path('reports/download/pdf/', views.download_report_pdf, name='download_report_pdf'),
    path('reports/generate/html/', views.generate_reports_html, name='generate_reports_html'),
    path('reports/download/xlsx/', views.download_reports_xlsx, name='download_reports_xlsx'),
    path('reports/branding/', views.branding_setup, name='branding_setup'),
    path('reports/broadsheet/', views.broadsheet_view, name='broadsheet'),
    path('reports/view-rankings/', views.view_rankings, name='view_rankings'),
    path('reports/completion/', views.marks_completion_view, name='marks_completion'),
    path('reports/progress/', views.progress_report_view, name='progress_report'),
    path('reports/subject-teachers/', views.subject_teachers_setup, name='subject_teachers_setup'),
    path('reports/subject-teachers/delete/<int:assignment_id>/', views.delete_subject_teacher, name='delete_subject_teacher'),
    path('reports/class-teachers/', views.class_teachers_setup, name='class_teachers_setup'),
    
    # 9. Library
    path('library/', views.library_dashboard, name='library_dashboard'),
    path('library/books/', views.book_list, name='book_list'),
    path('library/books/add/', views.add_book, name='add_book'),
    path('library/books/<int:pk>/edit/', views.edit_book, name='edit_book'),
    path('library/books/delete/<int:pk>/', views.delete_book, name='delete_book'),
    path('library/categories/manage/', views.manage_categories, name='manage_categories'),
    path('library/issue/', views.issue_book, name='issue_book'),
    path('library/borrowings/', views.borrowing_list, name='borrowing_list'),
    path('library/return/<int:pk>/', views.return_book, name='return_book'),
    path('library/ajax/get-filtered-students/', views.get_filtered_students, name='get_filtered_students'),
    
    # 10. Finance
    path('finance/', views.finance_dashboard, name='finance_dashboard'),
    path('finance/categories/', views.fee_categories, name='fee_categories'),
    path('finance/categories/delete/<int:pk>/', views.delete_fee_category, name='delete_fee_category'),
    path('finance/categories/<int:pk>/edit/', views.edit_fee_category, name='edit_fee_category'),
    path('finance/structure/', views.fee_structure, name='fee_structure'),
    path('finance/assign-bulk/', views.assign_fees_bulk, name='assign_fees_bulk'),
    path('finance/stream-view/', views.stream_finance_view, name='stream_finance_view'),
    path('finance/stream-view/download/<int:stream_id>/', views.download_stream_finance_xlsx, name='download_stream_finance_xlsx'),
    path('finance/student/<int:student_id>/', views.student_finance_detail, name='student_finance_detail'),
    path('finance/student/<int:student_id>/assign/', views.assign_fee_individual, name='assign_fee_individual'),
    path('finance/payment/record/', views.record_payment, name='record_payment'),
    path('upgrade/', views.upgrade_page, name='upgrade'),
    path('academics/terms/', views.academic_term_settings, name='academic_term_settings'),
]
