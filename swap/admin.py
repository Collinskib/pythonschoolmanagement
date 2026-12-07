from django.contrib import admin
from .models import SwapperUser, SwapRequest, SwapMessage, OpportunityVacancy

@admin.register(SwapperUser)
class SwapperUserAdmin(admin.ModelAdmin):
    list_display = ('email', 'full_name', 'phone', 'created_at')
    search_fields = ('email', 'full_name', 'phone')

@admin.register(SwapRequest)
class SwapRequestAdmin(admin.ModelAdmin):
    list_display = ('swapper', 'current_county', 'preferred_county', 'created_at')
    search_fields = ('current_school_name', 'current_county', 'preferred_county')

@admin.register(SwapMessage)
class SwapMessageAdmin(admin.ModelAdmin):
    list_display = ('sender', 'recipient', 'sent_at', 'read')
    search_fields = ('sender__email', 'recipient__email', 'body')


@admin.register(OpportunityVacancy)
class OpportunityVacancyAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'school_name', 'county', 'posted_by', 'closing_date', 'is_active')
    list_filter = ('category', 'is_active', 'county')
    search_fields = ('title', 'subjects', 'school_name', 'posted_by', 'county')
