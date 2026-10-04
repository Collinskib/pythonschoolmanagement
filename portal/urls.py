from django.urls import include, path, reverse, reverse_lazy
from django.http import HttpResponse
from django.conf import settings
from django.views.static import serve
from django.views.generic.base import RedirectView
from django.contrib.auth import views as auth_views
from . import api, mobile_api, pathway_selector, views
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
    path('manifest.json', views.pwa_manifest, name='pwa_manifest'),
    path('about/', views.about_page, name='about'),
    path('support/', views.support_page, name='support'),
    path('contact/', views.contact_page, name='contact'),
    path('privacy/', views.privacy_page, name='privacy'),
    path('terms/', views.terms_page, name='terms'),
    path('affiliate-terms/', views.affiliate_terms_page, name='affiliate_terms'),
    path('pricing/', views.pricing_page, name='pricing'),
    path('hub/', views.mwalimu_hub, name='mwalimu_hub'),
    path('hub/static/<path:path>', serve, {'document_root': str(settings.BASE_DIR / 'mwalimu-hub' / 'static')}),
    path('api/products/', views.mwalimu_hub_products, name='mwalimu_hub_products'),
    path('uploads/<path:path>', serve, {'document_root': str(settings.BASE_DIR / 'uploads')}),

    # Blogging System
    path('news/', views.BlogHomeView.as_view(), name='blog_home'),
    path('news/category/<slug:slug>/', views.BlogCategoryListView.as_view(), name='blog_category'),
    path('news/<slug:slug>/', views.BlogPostDetailView.as_view(), name='blog_detail'),
    path('api/blog/create/', api.blog_api_create, name='blog_api_create'),

    # API for the Next.js frontend
    path('api/auth/login/', api.api_login, name='api_login'),
    path('api/auth/logout/', api.api_logout, name='api_logout'),
    path('api/dashboard/', api.api_dashboard, name='api_dashboard'),

    # API for the offline-first Expo mobile app (mobile/)
    path('api/mobile/register/', mobile_api.mobile_register, name='mobile_register'),
    path('api/mobile/login/', mobile_api.mobile_login, name='mobile_login'),
    path('api/mobile/logout/', mobile_api.mobile_logout, name='mobile_logout'),
    path('api/mobile/me/', mobile_api.mobile_me, name='mobile_me'),
    path('api/mobile/sync/', mobile_api.mobile_sync, name='mobile_sync'),
    path('api/mobile/push/', mobile_api.mobile_push, name='mobile_push'),
    path('api/mobile/teachers/create/', mobile_api.mobile_teacher_create, name='mobile_teacher_create'),
    path('api/mobile/teachers/<int:pk>/update/', mobile_api.mobile_teacher_update, name='mobile_teacher_update'),
    path('api/mobile/teachers/<int:pk>/delete/', mobile_api.mobile_teacher_delete, name='mobile_teacher_delete'),
    path('api/mobile/assessments/<int:pk>/delete/', mobile_api.mobile_assessment_delete, name='mobile_assessment_delete'),
    path('api/mobile/reports/report-card/', mobile_api.mobile_report_card, name='mobile_report_card'),

    # 2. Authentication
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('login/parent/', views.parent_login_redirect, name='parent_login_redirect'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('setup/', views.setup_wizard, name='school_setup'),
    path('setup/complete/', views.complete_setup, name='complete_setup'),
    path('pending-approval/', views.pending_approval, name='pending_approval'),
    path('activity-logs/', views.activity_logs, name='activity_logs'),
    path('setup/download-credentials/', views.download_credentials, name='download_credentials'),
    
    # Password Reset
    path('password-reset/', views.password_reset_request, name='password_reset'),
    path('passkey-login/', views.passkey_login, name='passkey_login'),
    path('account/security/', views.biometric_settings, name='biometric_settings'),
    path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(template_name='portal/public/password_reset_done.html'), name='password_reset_done'),
    path('password-reset/confirm/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(template_name='portal/public/password_reset_confirm.html', success_url=reverse_lazy('portal:password_reset_complete')), name='password_reset_confirm'),
    path('password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(template_name='portal/public/password_reset_complete.html'), name='password_reset_complete'),

    # 3. Core Dashboards
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('refer-and-earn/', views.refer_and_earn, name='refer_and_earn'),
    path('refer-and-earn/accept-terms/', views.accept_affiliate_terms, name='accept_affiliate_terms'),
    path('refer-and-earn/record-payment/', views.record_referral_payment, name='record_referral_payment'),
    path('profile/', views.admin_profile, name='admin_profile'),
    path('profile/address/', views.school_address, name='school_address'),
    path('profile/motto/', views.school_motto, name='school_motto'),
    path('structure/', views.structure_view, name='structure'),
    path('structure/save/', views.save_structure, name='save_structure'),
    path('init-structure/', views.initialize_standard_structure, name='init_structure'),
    path('setup-wizard/', views.setup_wizard, name='setup_wizard'),  # alias of /setup/
    path('structure/bulk-streams/', views.bulk_manage_streams, name='bulk_streams'),
    path('structure/grade/delete/<int:grade_id>/', views.delete_grade, name='delete_grade'),
    path('structure/stream/add/', views.add_stream, name='add_stream'),
    path('structure/stream/delete/<int:stream_id>/', views.delete_stream, name='delete_stream'),
    
    # 4. Student Management
    path('students/', views.student_list, name='student_list'),
    path('students/add/', views.add_student, name='add_student'),
    path('students/scan-register/', views.scan_student_register, name='scan_student_register'),
    path('students/<int:pk>/edit/', views.edit_student, name='edit_student'),
    path('students/<int:pk>/delete/', views.delete_student, name='delete_student'),
    path('students/<int:pk>/update-pathway/', views.update_student_pathway, name='update_student_pathway'),
    path('students/bulk-upload/', views.bulk_upload_students, name='bulk_upload'),
    path('students/bulk-upload/lookup-data/', views.bulk_upload_students_lookup, name='bulk_upload_students_lookup'),
    path('students/bulk-delete/', views.bulk_delete_students, name='bulk_delete'),
    path('students/template/download/', views.download_student_template, name='download_template'),
    path('students/registry/print/', views.print_student_registry, name='print_registry'),
    path('students/registry/download-excel/', views.download_student_registry_excel, name='download_student_registry_excel'),
    
    # Promotions & Alumni
    path('students/id-cards/', views.student_id_cards, name='student_id_cards'),
    path('students/<int:pk>/id-photo/', views.student_id_photo, name='student_id_photo'),
    path('students/promote/', views.promote_students_view, name='promote_students'),
    path('students/revert/', views.revert_promotions_view, name='revert_promotions'),
    path('students/alumni/', views.alumni_list_view, name='alumni_list'),

    # 5. Teacher Management
    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.add_teacher, name='add_teacher'),
    path('teachers/<int:pk>/edit/', views.edit_teacher, name='edit_teacher'),
    path('teachers/<int:pk>/delete/', views.delete_teacher, name='delete_teacher'),
    path('teachers/bulk-upload/', views.bulk_upload_teachers, name='bulk_upload_teachers'),
    path('teachers/password-resets/', views.password_reset_requests, name='password_reset_requests'),
    path('teachers/password-resets/<int:pk>/approve/', views.approve_password_reset, name='approve_password_reset'),
    path('teachers/password-resets/<int:pk>/deny/', views.deny_password_reset, name='deny_password_reset'),
    path('teachers/bulk-upload/ai/', views.bulk_upload_teachers_ai, name='bulk_upload_teachers_ai'),
    path('teachers/signatures/', views.teacher_signatures, name='teacher_signatures'),

    # 5.5 Parent Management
    path('parents/', views.parent_list, name='parent_list'),
    path('parents/<int:pk>/edit/', views.edit_parent, name='edit_parent'),
    path('parents/<int:pk>/delete/', views.delete_parent, name='delete_parent'),
    
    # 6. Academic Setup
    path('academics/subjects/', views.subject_setup, name='subject_setup'),
    path('academics/subjects/delete/<int:subject_id>/', views.delete_subject, name='delete_subject'),
    path('academics/subjects/autosave/', views.autosave_subject_selections, name='autosave_subject_selections'),
    path('academics/pathway-subjects/', views.pathway_subjects, name='pathway_subjects'),
    path('academics/senior-school-pathway-selector/', pathway_selector.senior_school_pathway_selector, name='senior_school_pathway_selector'),
    path('api/load-pathway-configuration/', pathway_selector.load_pathway_configuration, name='load_pathway_configuration'),
    path('api/save-pathway-configuration/', pathway_selector.save_pathway_configuration, name='save_pathway_configuration'),
    path('api/save-pathway-subjects/', views.save_pathway_subjects_api, name='save_pathway_subjects_api'),
    path('api/save-grade-subject-configuration/', views.save_grade_subject_configuration, name='save_grade_subject_configuration'),
    path('academics/assessments/', views.assessment_settings, name='assessment_settings'),
    path('academics/assessments/delete/<int:assessment_id>/', views.delete_assessment, name='delete_assessment'),
    path('academics/assessments/update-deadline/<int:assessment_id>/', views.update_assessment_deadline, name='update_assessment_deadline'),
    path('api/pathway/create/', views.pathway_create_api, name='pathway_create_api'),
    
    # 7. Marks Entry
    path('marks/entry/', views.marks_entry, name='marks_entry'),
    path('marks/get-students/', views.get_students_for_marks, name='get_students_for_marks'),
    path('marks/get-max-score/', views.get_subject_max_score_ajax, name='get_subject_max_score_ajax'),
    path('marks/bulk-upload/', views.bulk_upload_marks, name='bulk_upload_marks'),
    path('marks/bulk-upload/lookup-data/', views.bulk_upload_marks_lookup, name='bulk_upload_marks_lookup'),

    
    # 8. Reports
    path('reports/', views.reports_home, name='reports_home'),
    path('reports/raw-marks/', views.raw_marks, name='raw_marks'),
    path('reports/newsletters/', views.newsletter_list, name='newsletter_list'),
    path('reports/newsletters/create/', views.newsletter_create, name='newsletter_create'),
    path('reports/newsletters/edit/<int:pk>/', views.newsletter_edit, name='newsletter_edit'),
    path('reports/newsletters/publish/<int:pk>/', views.newsletter_publish, name='newsletter_publish'),
    path('reports/newsletters/delete/<int:pk>/', views.newsletter_delete, name='newsletter_delete'),
    path('reports/newsletters/view/<int:pk>/', views.newsletter_detail, name='newsletter_detail'),
    path('reports/newsletters/preview/<int:pk>/', views.newsletter_preview, name='newsletter_preview'),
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
    path('reports/transcripts/', views.transcripts_view, name='transcripts'),
    path('reports/transcripts/html/', views.transcripts_html_view, name='transcripts_html'),
    path('reports/subject-teachers/', views.subject_teachers_setup, name='subject_teachers_setup'),
    path('reports/subject-teachers/bulk-upload/', views.bulk_upload_subject_teachers, name='bulk_upload_subject_teachers'),
    path('reports/subject-teachers/delete/<int:assignment_id>/', views.delete_subject_teacher, name='delete_subject_teacher'),
    path('api/subject-teachers/save/', views.save_subject_assignment_async, name='save_subject_assignment_async'),
    path('api/subject-teachers/delete/<int:assignment_id>/', views.delete_subject_assignment_async, name='delete_subject_assignment_async'),
    path('reports/class-teachers/', views.class_teachers_setup, name='class_teachers_setup'),
    path('api/class-teachers/save/', views.save_class_teacher_async, name='save_class_teacher_async'),
    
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
    path('library/borrowings/<int:pk>/letter/', views.borrowing_letter, name='borrowing_letter'),
    path('library/ajax/get-filtered-students/', views.get_filtered_students, name='get_filtered_students'),
    
    # 10. Finance
    path('finance/', views.finance_dashboard, name='finance_dashboard'),
    path('finance/export/', views.finance_dashboard_export, name='finance_dashboard_export'),
    path('finance/reminders/send/', views.finance_send_reminders, name='finance_send_reminders'),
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

    # Academic Calendar & Sessions
    path('academics/calendar/', views.academic_calendar, name='academic_calendar'),
    path('academics/calendar/event/save/', views.calendar_event_save, name='calendar_event_save'),
    path('academics/calendar/event/<int:pk>/delete/', views.calendar_event_delete, name='calendar_event_delete'),
    path('academics/calendar/holidays/seed/', views.calendar_seed_holidays, name='calendar_seed_holidays'),
    path('academics/calendar/export/', views.calendar_export_pdf, name='calendar_export_pdf'),
    
    # Timetable Configuration
    path('timetable/', RedirectView.as_view(pattern_name='portal:timetable_generate', permanent=False), name='timetable_home'),
    path('timetable/settings/', views.timetable_settings, name='timetable_settings'),
    path('elective-groups/', views.elective_group_settings, name='elective_group_settings'),
    path('elective-groups/suggest/', views.suggest_elective_config, name='suggest_elective_config'),
    path('elective-groups/suggest-all/', views.suggest_elective_all, name='suggest_elective_all'),
    path('timetable/time-allocations/', views.time_allocations, name='time_allocations'),
    path('timetable/time-allocations/save-room/', views.save_assignment_room, name='save_assignment_room'),
    path('timetable/time-allocations/save/', views.save_time_allocation, name='save_time_allocation'),
    path('timetable/rooms/add/', views.add_room, name='add_room'),
    path('timetable/rooms/bulk-delete/', views.bulk_delete_rooms, name='bulk_delete_rooms'),
    path('timetable/rooms/<int:pk>/edit/', views.edit_room, name='edit_room'),
    path('timetable/rooms/<int:pk>/delete/', views.delete_room, name='delete_room'),
    path('timetable/rooms/generate/', views.generate_rooms, name='generate_rooms'),
    path('timetable/periods/add/', views.add_period, name='add_period'),
    path('timetable/periods/<int:pk>/edit/', views.edit_period, name='edit_period'),
    path('timetable/periods/<int:pk>/rename/', views.rename_period, name='rename_period'),
    path('timetable/periods/save-names/', views.save_period_names, name='save_period_names'),
    path('timetable/periods/<int:pk>/delete/', views.delete_period, name='delete_period'),
    path('timetable/periods/seed-defaults/', views.seed_default_periods_view, name='seed_default_periods'),
    path('timetable/periods/quick-generate/', views.quick_generate_periods, name='quick_generate_periods'),
    path('timetable/periods/reorder/', views.reorder_period, name='reorder_period'),
    path('timetable/periods/delete-level/', views.delete_periods_for_level, name='delete_periods_for_level'),
    path('timetable/periods/delete-group/', views.delete_period_group, name='delete_period_group'),
    path('timetable/teacher-availability/add/', views.add_teacher_availability, name='add_teacher_availability'),
    path('timetable/teacher-availability/<int:pk>/delete/', views.delete_teacher_availability, name='delete_teacher_availability'),
    path('timetable/subject-constraints/add/', views.add_subject_constraint, name='add_subject_constraint'),
    path('timetable/subject-constraints/<int:pk>/delete/', views.delete_subject_constraint, name='delete_subject_constraint'),

    # Timetable Generation & Review
    path('timetable/generate/', views.timetable_generate, name='timetable_generate'),
    path('timetable/data/', views.timetable_data, name='timetable_data'),
    path('timetable/save/', views.save_generated_timetable, name='save_generated_timetable'),
    path('timetable/review/<int:batch_id>/', views.timetable_review, name='timetable_review'),
    path('timetable/review/<int:batch_id>/pdf/', views.download_timetable_pdf, name='download_timetable_pdf'),
    path('timetable/public/<int:batch_id>/all-pdf/', views.download_all_streams_timetable_pdf, name='download_all_streams_timetable_pdf'),
    path('timetable/publish/<int:batch_id>/', views.publish_timetable, name='publish_timetable'),
    path('timetable/unpublish/<int:batch_id>/', views.unpublish_timetable, name='unpublish_timetable'),
    path('timetable/public/', views.timetable_public, name='timetable_public'),
    path('timetable/master/', views.timetable_master, name='timetable_master'),
    path('timetable/master/pdf/', views.download_master_timetable_pdf, name='download_master_timetable_pdf'),
    path('timetable/teachers/', views.timetable_teachers, name='timetable_teachers'),
    path('timetable/stream/<int:stream_id>/', views.timetable_stream, name='timetable_stream'),
    path('timetable/teacher/<int:teacher_id>/', views.timetable_teacher, name='timetable_teacher'),
    path('timetable/teacher/<int:teacher_id>/pdf/', views.download_teacher_timetable_pdf, name='download_teacher_timetable_pdf'),
    path('timetable/teachers/pdf/', views.download_all_teachers_timetable_pdf, name='download_all_teachers_timetable_pdf'),
    path('timetable/delete/<int:batch_id>/', views.delete_timetable_batch, name='delete_timetable_batch'),
    
    # 11. Support Staff Management
    path('support-staff/', views.support_staff_dashboard, name='support_staff_dashboard'),
    path('support-staff/home/', views.support_staff_home, name='support_staff_home'),
    path('support-staff/add/', views.add_support_staff, name='add_support_staff'),
    path('support-staff/list/', views.list_support_staff, name='support_staff_list'),
    path('support-staff/list/download/', views.download_support_staff_list_excel, name='download_support_staff_list'),
    path('support-staff/edit/<int:pk>/', views.edit_support_staff, name='edit_support_staff'),
    path('support-staff/delete/<int:pk>/', views.delete_support_staff, name='delete_support_staff'),
    path('support-staff/bulk-upload/', views.bulk_upload_support_staff, name='bulk_upload_support_staff'),
    path('support-staff/template/download/', views.download_support_staff_template, name='download_support_staff_template'),
    path('support-staff/announcements/', views.manage_announcements, name='manage_announcements'),
    path('support-staff/messages/', views.staff_messages, name='staff_messages'),
    path('support-staff/messages/send/', views.send_staff_message, name='send_staff_message'),

    # 12. Parent Portal
    path('parent/activate/', views.parent_activate, name='parent_activate'),
    path('parent/', views.parent_dashboard, name='parent_dashboard'),
    path('parent/<int:student_id>/performance/', views.parent_student_performance, name='parent_student_performance'),
    path('parent/<int:student_id>/fees/', views.parent_student_fees, name='parent_student_fees'),

    # 13. Student Clearance Workflow
    path('clearance/', views.clearance_dashboard, name='clearance_dashboard'),
    path('clearance/initiate/', views.initiate_clearance, name='clearance_initiate'),
    path('clearance/worklist/', views.clearance_worklist, name='clearance_worklist'),
    path('clearance/departments/', views.clearance_departments, name='clearance_departments'),
    path('clearance/export/', views.clearance_export, name='clearance_export'),
    path('clearance/print-list/', views.clearance_print_list, name='clearance_print_list'),
    path('clearance/pdf/', views.clearance_pdf, name='clearance_pdf'),
    path('clearance/session/<int:pk>/', views.clearance_session_detail, name='clearance_session_detail'),
    path('clearance/session/<int:pk>/add-item/', views.clearance_add_item, name='clearance_add_item'),
    path('clearance/session/<int:pk>/delete/', views.clearance_session_delete, name='clearance_session_delete'),
    path('clearance/session/<int:pk>/reject/', views.clearance_session_reject, name='clearance_session_reject'),
    path('clearance/session/<int:pk>/reopen/', views.clearance_session_reopen, name='clearance_session_reopen'),
    path('clearance/session/<int:pk>/print/', views.clearance_print, name='clearance_print'),
    path('clearance/item/<str:kind>/<int:pk>/update/', views.clearance_update_item, name='clearance_update_item'),
    path('clearance/bulk-update/', views.clearance_bulk_update, name='clearance_bulk_update'),
    path('clearance/student/<int:student_id>/', views.student_clearance_status, name='student_clearance_status'),

    # Notifications
    path('notifications/', views.notifications_list, name='notifications'),
    path('notifications/<int:pk>/open/', views.notification_open, name='notification_open'),
    path('notifications/read-all/', views.notifications_mark_all, name='notifications_mark_all'),
]
