from django.urls import path
from . import views, exam_views, download_views, analytics_views, link_views

app_name = 'assessments'

urlpatterns = [
    path('', views.library, name='library'),
    path('library/<str:tab>/', views.library, name='library_tab'),

    # Question bank
    path('questions/new/', views.question_create, name='question_create'),
    path('questions/<int:pk>/edit/', views.question_edit, name='question_edit'),
    path('questions/<int:pk>/delete/', views.question_delete, name='question_delete'),

    # Paper builder
    path('papers/new/', views.paper_create, name='paper_create'),
    path('papers/<int:pk>/', views.paper_detail, name='paper_detail'),
    path('papers/<int:pk>/edit/', views.paper_edit, name='paper_edit'),
    path('papers/<int:pk>/delete/', views.paper_delete, name='paper_delete'),
    path('papers/<int:pk>/preview/', views.paper_preview, name='paper_preview'),
    path('papers/<int:pk>/duplicate/', views.paper_duplicate, name='paper_duplicate'),
    path('papers/<int:pk>/status/', views.paper_status, name='paper_status'),
    path('papers/<int:pk>/assign/', views.paper_assign, name='paper_assign'),

    path('papers/<int:pk>/sections/add/', views.section_add, name='section_add'),
    path('papers/<int:pk>/sections/<int:section_id>/delete/', views.section_delete, name='section_delete'),
    path('papers/<int:pk>/items/add/', views.paper_add_questions, name='paper_add_questions'),
    path('papers/<int:pk>/items/scratch/', views.scratch_question_add, name='scratch_question_add'),
    path('papers/<int:pk>/items/<int:item_id>/remove/', views.item_remove, name='item_remove'),
    path('papers/<int:pk>/items/<int:item_id>/move/', views.item_move, name='item_move'),
    path('papers/<int:pk>/items/<int:item_id>/update/', views.item_update, name='item_update'),
    path('papers/<int:pk>/assignments/<int:assignment_id>/delete/', views.assignment_delete, name='assignment_delete'),

    # Learner exam PINs
    path('pins/', views.learner_pins, name='learner_pins'),
    path('pins/print/', views.pins_print, name='pins_print'),

    # Exam Links (upgrade blueprint §1): secret link + unique PIN per learner
    path('links/', link_views.exam_links, name='exam_links'),
    path('links/new/', link_views.exam_link_new, name='exam_link_new'),
    path('links/<int:pk>/', link_views.exam_link_detail, name='exam_link_detail'),
    path('links/<int:pk>/action/', link_views.exam_link_action, name='exam_link_action'),
    path('links/<int:pk>/pins/data/', link_views.link_pin_data, name='link_pin_data'),
    path('links/<int:pk>/pins/save/', link_views.link_pin_save, name='link_pin_save'),
    path('links/<int:pk>/pins/print/', link_views.link_pins_print, name='link_pins_print'),
    path('links/<int:pk>/pins/<int:pin_id>/reset/', link_views.link_pin_reset, name='link_pin_reset'),

    # Learner exam-link portal (link + PIN only — no account)
    path('exam-link/<str:token>/', link_views.link_entry, name='link_entry'),
    path('exam-link/<str:token>/briefing/', link_views.link_briefing, name='link_briefing'),
    path('exam-link/<str:token>/start/', link_views.link_start, name='link_start'),
    path('exam/attempt/<int:attempt_id>/work/', link_views.exam_work_upload, name='exam_work_upload'),

    # Moderation (HOD) management — admin only
    path('moderators/', views.moderators, name='moderators'),
    path('moderators/<int:user_id>/toggle/', views.moderator_toggle, name='moderator_toggle'),

    # Learner exam portal (admission no + PIN)
    path('exam/login/', exam_views.learner_login, name='learner_login'),
    path('exam/logout/', exam_views.learner_logout, name='learner_logout'),
    path('exam/', exam_views.learner_dashboard, name='learner_dashboard'),
    path('exam/<int:assignment_id>/briefing/', exam_views.exam_briefing, name='exam_briefing'),
    path('exam/<int:assignment_id>/start/', exam_views.exam_start, name='exam_start'),
    path('exam/attempt/<int:attempt_id>/', exam_views.exam_take, name='exam_take'),
    path('exam/attempt/<int:attempt_id>/save/', exam_views.exam_save, name='exam_save'),
    path('exam/attempt/<int:attempt_id>/submit/', exam_views.exam_submit, name='exam_submit'),
    path('exam/attempt/<int:attempt_id>/result/', exam_views.exam_result, name='exam_result'),

    # Teacher marking queue & results
    path('marking/', exam_views.marking_queue, name='marking_queue'),
    path('marking/<int:assignment_id>/', exam_views.assignment_results, name='assignment_results'),
    path('marking/<int:assignment_id>/grant/', exam_views.grant_save, name='grant_save'),
    path('marking/<int:assignment_id>/release-all/', exam_views.assignment_release_all, name='assignment_release_all'),
    path('marking/attempt/<int:attempt_id>/', exam_views.attempt_mark, name='attempt_mark'),
    path('marking/attempt/<int:attempt_id>/release/', exam_views.attempt_release, name='attempt_release'),

    # Analytics + marks export
    path('marking/<int:assignment_id>/analytics/', analytics_views.assignment_analytics, name='assignment_analytics'),
    path('marking/<int:assignment_id>/export-marks/', analytics_views.export_to_marks, name='export_to_marks'),

    # Paper & scheme downloads + public QR verification
    path('papers/<int:pk>/download/', download_views.paper_download_options, name='paper_download'),
    path('papers/<int:pk>/download/go/', download_views.paper_download, name='paper_download_go'),
    path('downloads/', download_views.download_log, name='download_log'),
    path('usage/', download_views.usage_report, name='usage_report'),
    path('verify/<str:school_code>/<str:paper_code>/', download_views.verify_paper, name='verify_paper'),
]
