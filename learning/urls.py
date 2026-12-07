from django.urls import path
from . import views

app_name = 'learning'
urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('learn/', views.learn, name='learn'),
    path('assignments/', views.assignments, name='assignments'),
    path('notes/', views.notes, name='notes'),
    path('academy/', views.academy, name='academy'),
    path('examinations/', views.examinations, name='examinations'),
    path('my-school/', views.my_school, name='my_school'),
    path('saved/', views.saved, name='saved'),
]
