from django.urls import path
from . import views, link_views

app_name = 'elections'

urlpatterns = [
    path('', views.election_list, name='list'),
    path('<int:pk>/', views.election_detail, name='detail'),
    path('<int:pk>/status/', views.election_status, name='status'),
    path('<int:pk>/update/', views.election_update, name='update'),
    path('<int:pk>/delete/', views.election_delete, name='delete'),

    # Positions
    path('<int:pk>/positions/add/', views.position_add, name='position_add'),
    path('<int:pk>/positions/<int:position_id>/delete/', views.position_delete, name='position_delete'),

    # Candidates
    path('<int:pk>/candidates/add/', views.candidate_add, name='candidate_add'),
    path('<int:pk>/candidates/<int:candidate_id>/status/', views.candidate_status, name='candidate_status'),
    path('<int:pk>/candidates/<int:candidate_id>/update/', views.candidate_update, name='candidate_update'),
    path('<int:pk>/candidates/<int:candidate_id>/delete/', views.candidate_delete, name='candidate_delete'),
    path('<int:pk>/candidates/<int:candidate_id>/application/', views.candidate_application, name='candidate_application'),

    # Voter codes
    path('<int:pk>/codes/generate/', views.codes_generate, name='codes_generate'),
    path('<int:pk>/codes/print/', views.codes_print, name='codes_print'),

    # Voting station links (teacher-PIN-gated public device)
    path('<int:pk>/links/create/', link_views.voting_link_create, name='voting_link_create'),
    path('<int:pk>/links/<int:link_id>/action/', link_views.voting_link_action, name='voting_link_action'),
    # Shareable public booth link (enable/disable/regenerate)
    path('<int:pk>/vote-link/', views.vote_link_action, name='vote_link_action'),

    # Public voting booth
    path('<int:pk>/vote/', views.vote_gate, name='vote'),
    path('<int:pk>/ballot/', views.vote_ballot, name='ballot'),
    path('<int:pk>/done/', views.vote_done, name='vote_done'),

    # Campaign corner (public)
    path('<int:pk>/campaign/', views.campaign, name='campaign'),
    path('<int:pk>/comments/<int:comment_id>/toggle/', views.comment_toggle, name='comment_toggle'),

    # Results
    path('<int:pk>/results/', views.results, name='results'),
    path('<int:pk>/results/pdf/', views.results_pdf, name='results_pdf'),
    path('<int:pk>/certificate/<int:position_id>/', views.certificate_pdf, name='certificate_pdf'),
]
