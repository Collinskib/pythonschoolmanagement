from django.contrib import admin
from django.urls import path
from django.shortcuts import render
from .models import (
    AssessmentCohort, AssessmentRecord, Certificate, CertificateBatch,
    CertificateTemplate, Discrepancy, GeneratedCertificate,
    IssuedDocument,
    LeavingCertificate, LeavingCertPrintLog, LeavingCertSetting,
    LeavingCertTemplate, OfficialTemplate, ReceiptsIndex, Signatory,
)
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


@admin.register(IssuedDocument)
class IssuedDocumentAdmin(admin.ModelAdmin):
    """Saved copies of every receipt / note / license the system issues."""
    list_display = ('label', 'doc_type', 'reference', 'school',
                    'issued_by', 'created_at', 'file_link')
    list_filter = ('doc_type', 'created_at')
    search_fields = ('label', 'reference', 'school__name')
    readonly_fields = ('school', 'doc_type', 'reference', 'label', 'file',
                     'issued_by', 'created_at', 'updated_at')
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    @admin.display(description='Copy', ordering='file')
    def file_link(self, obj):
        if obj.file:
            from django.utils.html import format_html
            return format_html(
                '<a href="{}" target="_blank">Open PDF</a>', obj.file.url)
        return '-'


@admin.register(Signatory)
class SignatoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'title', 'school', 'active']
    list_filter = ['active', 'school']


@admin.register(OfficialTemplate)
class OfficialTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'school', 'category', 'code', 'palette', 'is_active']
    list_filter = ['category', 'is_active', 'school']
    filter_horizontal = ['signatories']


@admin.register(Certificate)
class CertificateAdmin(admin.ModelAdmin):
    list_display = ['number', 'recipient_name', 'school', 'category', 'status', 'issue_date']
    list_filter = ['status', 'category', 'school']
    search_fields = ['number', 'recipient_name', 'admission_no']
    readonly_fields = ['qr_token']


@admin.register(CertificateBatch)
class CertificateBatchAdmin(admin.ModelAdmin):
    list_display = ['id', 'school', 'template', 'status', 'created_by', 'created_at']
    list_filter = ['status', 'school']


@admin.register(AssessmentCohort)
class AssessmentCohortAdmin(admin.ModelAdmin):
    list_display = ['level', 'year', 'school', 'grade']
    list_filter = ['level', 'year', 'school']


@admin.register(AssessmentRecord)
class AssessmentRecordAdmin(admin.ModelAdmin):
    list_display = ['learner_name', 'cohort', 'index_no', 'status', 'collector_name']
    list_filter = ['status', 'cohort__level', 'school']
    search_fields = ['learner_name', 'index_no', 'admission_no']


@admin.register(Discrepancy)
class DiscrepancyAdmin(admin.ModelAdmin):
    list_display = ['record', 'status', 'description', 'created_at']
    list_filter = ['status', 'school']


@admin.register(LeavingCertTemplate)
class LeavingCertTemplateAdmin(admin.ModelAdmin):
    list_display = ['kind', 'version', 'school', 'active', 'checksum', 'uploaded_by', 'created_at']
    list_filter = ['kind', 'active', 'school']
    search_fields = ['version', 'checksum']


@admin.register(LeavingCertificate)
class LeavingCertificateAdmin(admin.ModelAdmin):
    list_display = ['serial_no', 'student', 'kind', 'status', 'school', 'issue_date', 'print_count']
    list_filter = ['kind', 'status', 'school']
    search_fields = ['serial_no', 'student__first_name', 'student__last_name',
                     'student__admission_number', 'assessment_no', 'upi']
    readonly_fields = ['sha256', 'issued_at', 'revoked_at', 'print_count', 'created_at']


@admin.register(LeavingCertSetting)
class LeavingCertSettingAdmin(admin.ModelAdmin):
    list_display = ['school', 'use_signature_image', 'use_stamp_image', 'letter_to_a4', 'updated_at']


@admin.register(LeavingCertPrintLog)
class LeavingCertPrintLogAdmin(admin.ModelAdmin):
    list_display = ['certificate', 'user', 'printed_at', 'copies', 'reason']
    list_filter = ['certificate__school']
