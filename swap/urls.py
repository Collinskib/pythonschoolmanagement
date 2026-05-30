from django.urls import path
from .views import (
    swap_api_login, 
    swap_api_register, 
    swap_api_locations, 
    swap_api_requests, 
    swap_api_messages,
    swap_index, 
    swap_profile
)

urlpatterns = [
    path('', swap_index, name='swap_index'),
    path('api/login/', swap_api_login, name='swap_api_login'),
    path('api/register/', swap_api_register, name='swap_api_register'),
    path('api/locations/', swap_api_locations, name='swap_api_locations'),
    path('api/requests/', swap_api_requests, name='swap_api_requests'),
    path('api/messages/', swap_api_messages, name='swap_api_messages'),
    path('api/profile/', swap_profile, name='swap_api_profile'),
]
