from django.urls import path

from . import api, dev_views, views

app_name = 'feedback'

urlpatterns = [
    # Reporter (tester) surface
    path('feedback/submit/', views.submit, name='submit'),
    path('feedback/my/', views.my_list, name='my_list'),
    path('feedback/my/<str:reference_id>/', views.my_detail, name='my_detail'),
    path('feedback/file/<int:pk>/', views.attachment_file, name='attachment_file'),
    path('feedback/shot/<str:reference_id>/', views.screenshot_file, name='screenshot_file'),

    # Developer dashboard
    path('developer/feedback/', dev_views.dashboard, name='dev_dashboard'),
    path('developer/feedback/tokens/', dev_views.tokens, name='dev_tokens'),
    path('developer/feedback/grant/', dev_views.developer_grant, name='dev_grant'),
    path('developer/feedback/grant/<int:pk>/revoke/', dev_views.developer_revoke, name='dev_revoke'),
    path('developer/feedback/<str:reference_id>/', dev_views.detail, name='dev_detail'),
    path('developer/feedback/<str:reference_id>/task/', dev_views.devin_task, name='devin_task'),

    # Developer API
    path('api/developer/feedback/', api.feedback_list, name='api_list'),
    path('api/developer/feedback/export/', api.feedback_export, name='api_export'),
    path('api/developer/feedback/<str:reference_id>/', api.feedback_detail, name='api_detail'),
    path('api/developer/feedback/<str:reference_id>/comments/', api.feedback_comment, name='api_comment'),
    path('api/developer/feedback/<str:reference_id>/task/', api.feedback_task, name='api_task'),
]
