from django.urls import path

from . import gate_views, inventory_views, kitchen_views, views

app_name = 'staffops'

urlpatterns = [
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('admin/', views.admin_dashboard, name='admin_dashboard'),
    path('students/search/', views.student_search, name='student_search'),

    # Secretary — leave-out sheets + student lookup
    path('leave-out/', views.leaveout_list, name='leaveout_list'),
    path('leave-out/new/', views.leaveout_form, name='leaveout_new'),
    path('leave-out/<int:pk>/edit/', views.leaveout_form, name='leaveout_edit'),
    path('leave-out/<int:pk>/', views.leaveout_detail, name='leaveout_detail'),
    path('leave-out/<int:pk>/action/', views.leaveout_action, name='leaveout_action'),
    path('students/', views.secretary_students, name='secretary_students'),

    # Watchman — gate register
    path('gate/visitors/', gate_views.visitor_list, name='gate_visitors'),
    path('gate/visitors/check-in/', gate_views.visitor_checkin, name='visitor_checkin'),
    path('gate/visitors/<int:pk>/check-out/', gate_views.visitor_checkout, name='visitor_checkout'),
    path('gate/movement/', gate_views.movement_register, name='gate_movement'),
    path('gate/history/', gate_views.movement_history, name='movement_history'),
    path('gate/present/', gate_views.movement_present, name='movement_present'),
    path('gate/print/', gate_views.movement_print, name='movement_print'),
    path('gate/movement/<int:pk>/correct/', gate_views.movement_correct, name='movement_correct'),

    # Storekeeper — inventory
    path('inventory/', inventory_views.item_list, name='inv_items'),
    path('inventory/items/new/', inventory_views.item_form, name='inv_item_new'),
    path('inventory/items/<int:pk>/edit/', inventory_views.item_form, name='inv_item_edit'),
    path('inventory/items/<int:pk>/delete/', inventory_views.item_delete, name='inv_item_delete'),
    path('inventory/receive/', inventory_views.stock_receive, name='inv_receive'),
    path('inventory/issue/', inventory_views.stock_issue, name='inv_issue'),
    path('inventory/adjust/', inventory_views.stock_adjust, name='inv_adjust'),
    path('inventory/history/', inventory_views.stock_history, name='inv_history'),
    path('inventory/reports/', inventory_views.stock_reports, name='inv_reports'),
    path('inventory/departments/add/', inventory_views.department_add, name='inv_department_add'),
    path('inventory/shortages/', inventory_views.shortage_queue, name='shortage_queue'),
    path('inventory/shortages/<int:pk>/', inventory_views.shortage_review, name='shortage_review'),

    # Cook — kitchen shortage reports
    path('kitchen/report/', kitchen_views.shortage_new, name='kitchen_new'),
    path('kitchen/requests/', kitchen_views.my_requests, name='kitchen_requests'),
    path('kitchen/requests/<int:pk>/', kitchen_views.request_detail, name='kitchen_detail'),
]
