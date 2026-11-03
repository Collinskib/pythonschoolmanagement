from django.contrib import admin
from .models import MealAssignment, MealAttendance, MealPlan


@admin.register(MealPlan)
class MealPlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'plan_type', 'term_fee', 'daily_rate', 'is_active', 'school']
    list_filter = ['is_active', 'plan_type', 'school']


@admin.register(MealAssignment)
class MealAssignmentAdmin(admin.ModelAdmin):
    list_display = ['student', 'plan', 'term', 'has_allergy', 'is_active', 'school']
    list_filter = ['is_active', 'has_allergy', 'school']
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']


@admin.register(MealAttendance)
class MealAttendanceAdmin(admin.ModelAdmin):
    list_display = ['student', 'date', 'meal_type', 'school']
    list_filter = ['date', 'meal_type', 'school']
