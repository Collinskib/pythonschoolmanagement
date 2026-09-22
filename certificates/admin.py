from django.contrib import admin
from django.urls import path
from django.shortcuts import render
from .models import CertificateTemplate, GeneratedCertificate, ReceiptsIndex
from .receipts import (
    FIELDS_CONFIG,
    receipt_form,
    receipt_preview,
    receipt_download,
)


@admin.register(CertificateTemplate)
class CertificateTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'layout', 'is_active', 'created_at']
    list_filter = ['layout', 'is_active']
    search_fields = ['name', 'title']
    prepopulated_fields = {'slug': ('name',)}


@admin.register(GeneratedCertificate)
class GeneratedCertificateAdmin(admin.ModelAdmin):
    list_display = ['recipient_name', 'certificate_type', 'template', 'issued_date', 'created_at']
    list_filter = ['template', 'issued_date']
    search_fields = ['recipient_name', 'certificate_type']


@admin.register(ReceiptsIndex)
class ReceiptsIndexAdmin(admin.ModelAdmin):
    change_list_template = 'admin/certificates/receiptsindex/change_list.html'

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['document_types'] = [
            {'key': k, 'title': v['title']} for k, v in FIELDS_CONFIG.items()
        ]
        return super().changelist_view(request, extra_context=extra_context)

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('payment/', self.admin_site.admin_view(receipt_form), {'doc_type': 'payment'}, name='cert_receipt_payment'),
            path('acknowledgment/', self.admin_site.admin_view(receipt_form), {'doc_type': 'acknowledgment'}, name='cert_receipt_acknowledgment'),
            path('license/', self.admin_site.admin_view(receipt_form), {'doc_type': 'license'}, name='cert_receipt_license'),
            path('<str:doc_type>/preview/', self.admin_site.admin_view(receipt_preview), name='cert_receipt_preview'),
            path('<str:doc_type>/download/', self.admin_site.admin_view(receipt_download), name='cert_receipt_download'),
        ]
        return custom_urls + urls
