from django.urls import path
from .views import (
    swap_api_login, 
    swap_api_register, 
    swap_api_locations, 
    swap_api_requests, 
    swap_api_messages,
    swap_api_like,
    swap_index, 
    swap_profile,
    swap_standards,
    swap_api_heartbeat,
    swap_api_toggle_block,
    swap_api_toggle_pin,
    swap_api_typing_status,
    swap_api_report,
    opportunities_home
)

app_name = 'swap'

urlpatterns = [
    path('', opportunities_home, name='opportunities_home'),
    path('classic/', swap_index, name='swap_index'),
    path('standards/', swap_standards, name='swap_standards'),
    path('api/login/', swap_api_login, name='swap_api_login'),
    path('api/register/', swap_api_register, name='swap_api_register'),
    path('api/locations/', swap_api_locations, name='swap_api_locations'),
    path('api/requests/', swap_api_requests, name='swap_api_requests'),
    path('api/messages/', swap_api_messages, name='swap_api_messages'),
    path('api/like/', swap_api_like, name='swap_api_like'),
    path('api/profile/', swap_profile, name='swap_api_profile'),
    path('api/heartbeat/', swap_api_heartbeat, name='swap_api_heartbeat'),
    path('api/block/', swap_api_toggle_block, name='swap_api_block'),
    path('api/pin/', swap_api_toggle_pin, name='swap_api_pin'),
    path('api/typing/', swap_api_typing_status, name='swap_api_typing'),
    path('api/report/', swap_api_report, name='swap_api_report'),
]
