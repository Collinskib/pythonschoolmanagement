import os
import re
from urllib.parse import quote
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.conf import settings
from django.urls import path, reverse
from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db.models import Count, Q
import openpyxl
from io import BytesIO
from reportlab.lib.pagesizes import landscape, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from .models import (
    User, School, GradeDefinition, StreamDefinition, 
    TeacherProfile, Student, GradeCategory, Assessment,
    Mark, Subject, SchoolBranding, SubjectAssignment,
    Attendance, Book, BookCategory, Borrowing,
    FeeCategory, FeeStructure, StudentFee, Transaction,
    BlogCategory, BlogPost, AcademicTerm, UpgradeRequest,
    Pathway, Track, SchoolEnabledPathway,
    Room, Period, TimetableBatch, TimetableEntry, TeacherAvailability,
    TimetableWeights, ElectiveGroup, ElectiveGroupSubject,
    ParentAccessCode, ParentStudentLink, Referral, ActivityLog, ActivationEvent, SchoolEvent,
    Department, ClearanceSession, DepartmentalClearance, RoleClearance, ClearanceAuditLog,
    Notification,
    PaidFeature, StudentPaymentRequest, StudentPaymentRequestItem, StudentEntitlement,
    CommunicationProfile, CommunicationEvent, MarketingSuppression, PrivacyNoticeVersion,
    RefundRequest,
    PortalAccount, HubMember, HubResource, HubMemberDocument, PlatformUpdateEntry,
)
from .storage_alerts import get_storage_status


class StorageNoticeAdminMixin:
    """Inject the MEDIA_ROOT disk-space / Hub upload-quota status into admin
    changelist and add/change views so upload screens warn superusers when
    storage is running low or too many files have been uploaded.
    Templates: admin/_storage_notice.html."""

    def _storage_context(self, request, extra_context):
        extra_context = dict(extra_context or {})
        extra_context['storage_notice'] = get_storage_status()
        return extra_context

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request, self._storage_context(request, extra_context))

    def add_view(self, request, form_url='', extra_context=None):
        return super().add_view(
            request, form_url,
            self._storage_context(request, extra_context))

    def change_view(self, request, object_id, form_url='', extra_context=None):
        return super().change_view(
            request, object_id, form_url,
            self._storage_context(request, extra_context))

@admin.register(ActivationEvent)
class ActivationEventAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'school', 'event_type', 'actor')
    list_filter = ('event_type', 'created_at', 'school')
    search_fields = ('school__name', 'school__code', 'actor__username')
    readonly_fields = ('school', 'event_type', 'actor', 'metadata', 'created_at')
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'school', 'actor_name', 'category', 'action')
    list_filter = ('school', 'category', 'created_at')
    search_fields = ('actor_name', 'action', 'details', 'path')
    readonly_fields = ('school', 'user', 'actor_name', 'action', 'category', 'method', 'path', 'details', 'ip_address', 'created_at')
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AcademicTerm)
class AcademicTermAdmin(admin.ModelAdmin):
    list_display = ('name', 'year', 'is_active', 'school')
    list_filter = ('school', 'year', 'is_active')


@admin.register(SchoolEvent)
class SchoolEventAdmin(admin.ModelAdmin):
    list_display = ('title', 'event_type', 'start_date', 'end_date', 'school')
    list_filter = ('school', 'event_type', 'start_date')
    search_fields = ('title',)

@admin.register(UpgradeRequest)
class UpgradeRequestAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'personal_email', 'school', 'created_at')
    list_filter = ('school', 'created_at')
    search_fields = ('full_name', 'personal_email', 'school__name', 'school__code')


@admin.register(RefundRequest)
class RefundRequestAdmin(admin.ModelAdmin):
    list_display = ('reference', 'school_name', 'amount', 'payment_date',
                    'payment_method', 'status', 'created_at', 'reviewed_by')
    list_filter = ('status', 'payment_method', 'payment_date', 'created_at')
    search_fields = ('reference', 'full_name', 'email', 'phone', 'school_name',
                     'payment_reference', 'refund_destination')
    readonly_fields = ('reference', 'idempotency_key', 'user', 'school', 'full_name',
                       'email', 'phone', 'school_name', 'payment_reference',
                       'payment_date', 'amount', 'payment_method',
                       'refund_destination', 'reason', 'details',
                       'privacy_acknowledged', 'created_at', 'updated_at',
                       'reviewed_by', 'reviewed_at')
    fields = ('reference', 'status', 'admin_notes', 'reviewed_by', 'reviewed_at',
              'full_name', 'email', 'phone', 'school_name', 'user', 'school',
              'payment_reference', 'payment_date', 'amount', 'payment_method',
              'refund_destination', 'reason', 'details', 'privacy_acknowledged',
              'idempotency_key', 'created_at', 'updated_at')
    actions = ('mark_under_review', 'mark_approved', 'mark_rejected', 'mark_paid')

    def save_model(self, request, obj, form, change):
        if change and obj.status != RefundRequest.Status.SUBMITTED and not obj.reviewed_by_id:
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
        super().save_model(request, obj, form, change)

    def _mark(self, request, queryset, status):
        count = 0
        for refund in queryset:
            refund.status = status
            refund.reviewed_by = request.user
            refund.reviewed_at = timezone.now()
            refund.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'updated_at'])
            count += 1
        self.message_user(request, f'{count} refund application(s) updated.')

    @admin.action(description='Mark selected applications under review')
    def mark_under_review(self, request, queryset):
        self._mark(request, queryset, RefundRequest.Status.UNDER_REVIEW)

    @admin.action(description='Approve selected applications')
    def mark_approved(self, request, queryset):
        self._mark(request, queryset, RefundRequest.Status.APPROVED)

    @admin.action(description='Reject selected applications')
    def mark_rejected(self, request, queryset):
        self._mark(request, queryset, RefundRequest.Status.REJECTED)

    @admin.action(description='Mark selected refunds as paid')
    def mark_paid(self, request, queryset):
        self._mark(request, queryset, RefundRequest.Status.PAID)

@admin.register(BlogCategory)
class BlogCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug')
    prepopulated_fields = {'slug': ('name',)}

@admin.register(BlogPost)
class BlogPostAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'status', 'is_breaking', 'created_at')
    list_editable = ['status', 'is_breaking']
    list_filter = ('status', 'is_breaking', 'category', 'created_at')
    fields = ('title', 'slug', 'category', 'content', 'summary', 'featured_image', 'status', 'is_breaking')
    search_fields = ('title', 'content', 'summary')
    prepopulated_fields = {'slug': ('title',)}
    # date_hierarchy = 'created_at'  # Disabled to avoid MySQL timezone table errors

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('category')

    class Media:
        css = {
            'all': (
                'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.css',
                'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/theme/dracula.min.css',
            )
        }
        js = (
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/xml/xml.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/javascript/javascript.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/css/css.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/htmlmixed/htmlmixed.min.js',
            'js/admin_blog_editor.js',
        )

@admin.register(GradeCategory)
class GradeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')


# Pathway and Track Admin
class TrackInline(admin.TabularInline):
    model = Track
    extra = 1
    fields = ('name', 'code', 'description')


@admin.register(Pathway)
class PathwayAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')
    inlines = [TrackInline]


@admin.register(Track)
class TrackAdmin(admin.ModelAdmin):
    list_display = ('pathway', 'name', 'code')
    list_filter = ('pathway',)


@admin.register(SchoolEnabledPathway)
class SchoolEnabledPathwayAdmin(admin.ModelAdmin):
    list_display = ('school', 'pathway', 'enabled')
    list_filter = ('school', 'pathway', 'enabled')
    list_editable = ('enabled',)


# 1. User Admin
class CommunicationProfileInline(admin.StackedInline):
    """Read-only communication permission summary on administrator/user records.
    Consent is intentionally not editable here — changes must come from the
    user's own affirmative action or a recorded withdrawal channel."""
    model = CommunicationProfile
    fk_name = 'user'
    extra = 0
    max_num = 1
    can_delete = False
    fields = ('contact_name', 'whatsapp_number', 'phone_authorization_status',
              'phone_authorized_at', 'phone_verified_at', 'phone_verified_by',
              'notice_version', 'notice_acknowledged_at',
              'marketing_consent', 'marketing_consent_at', 'marketing_withdrawn_at')
    readonly_fields = fields
    verbose_name = 'Communication permissions'
    verbose_name_plural = 'Communication permissions'

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'school', 'role', 'is_staff')
    inlines = (CommunicationProfileInline,)
    fieldsets = UserAdmin.fieldsets + (
        ('School Context', {'fields': ('school', 'role')}),
    )

# 2. School Admin
@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_paid', 'approval_status')
    list_filter = ('approval_status', 'is_paid')
    search_fields = ('name', 'code')
    change_list_template = 'admin/portal/school/change_list.html'
    actions = ('approve_schools', 'reject_schools')

    @admin.action(description='Approve selected schools')
    def approve_schools(self, request, queryset):
        from .notifications import notify_school_approved
        newly_approved = list(queryset.filter(approval_status=School.ApprovalStatus.PENDING))
        updated = queryset.update(approval_status=School.ApprovalStatus.APPROVED)
        for school in newly_approved:
            notify_school_approved(school, actor=request.user)
        self.message_user(request, f"{updated} school(s) approved.")

    @admin.action(description='Reject selected schools')
    def reject_schools(self, request, queryset):
        updated = queryset.update(approval_status=School.ApprovalStatus.REJECTED)
        self.message_user(request, f"{updated} school(s) rejected.")

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('master-schools/', self.admin_site.admin_view(self.master_schools_view), name='master_schools'),
            path('pending-schools/', self.admin_site.admin_view(self.pending_schools_view), name='pending_schools'),
            path('activity-logs/', self.admin_site.admin_view(self.school_activity_logs_view), name='school_activity_logs'),
            path('<int:school_id>/approve/', self.admin_site.admin_view(self.approve_school_view), name='school_approve'),
            path('<int:school_id>/reject/', self.admin_site.admin_view(self.reject_school_view), name='school_reject'),
            path('broadcast/', self.admin_site.admin_view(self.broadcast_view), name='school_broadcast'),
            path('<int:school_id>/download-pdf/', self.admin_site.admin_view(self.download_school_pdf), name='school_pdf'),
            path('<int:school_id>/license-pdf/', self.admin_site.admin_view(self.school_license_pdf), name='school_license_pdf'),
            path('<int:school_id>/whatsapp-invoice/', self.admin_site.admin_view(self.whatsapp_invoice_composer), name='school_whatsapp_invoice'),
            path('<int:school_id>/whatsapp-invoice/students.json', self.admin_site.admin_view(self.whatsapp_invoice_students_json), name='school_whatsapp_invoice_students'),
            path('<int:school_id>/invoices/', self.admin_site.admin_view(self.whatsapp_invoice_history), name='school_invoice_history'),
            path('<int:school_id>/invoices/<str:reference>/', self.admin_site.admin_view(self.whatsapp_invoice_detail), name='school_whatsapp_invoice_detail'),
            path('<int:school_id>/invoices/<str:reference>/share/', self.admin_site.admin_view(self.whatsapp_invoice_share), name='school_whatsapp_invoice_share'),
            path('download-pdf/', self.admin_site.admin_view(self.download_all_schools_pdf), name='all_schools_pdf'),
            path('download-excel/', self.admin_site.admin_view(self.download_all_schools_excel), name='all_schools_excel'),
        ]
        return custom_urls + urls

    BROADCAST_AUDIENCES = {
        'admins': ('admins', (User.Role.ADMIN,)),
        'staff': ('staff members', (User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF)),
        'parents': ('parents', (User.Role.PARENT,)),
        'all': ('users', None),
    }

    def broadcast_view(self, request):
        """Push a notification to a chosen audience within selected schools."""
        from .notifications import notify as notify_users

        if request.method == 'POST':
            school_ids = request.POST.getlist('school_ids')
            title = request.POST.get('title', '').strip()
            body = request.POST.get('body', '').strip()
            audience = request.POST.get('audience', 'admins')
            label, roles = self.BROADCAST_AUDIENCES.get(audience, self.BROADCAST_AUDIENCES['admins'])

            if not title or not body or not school_ids:
                self.message_user(
                    request,
                    "A title, a message and at least one school are required.",
                    level=messages.ERROR,
                )
                return redirect('admin:school_broadcast')

            total = 0
            school_count = 0
            for school in School.objects.filter(pk__in=school_ids):
                recipients = User.objects.filter(school=school, is_active=True)
                if roles is not None:
                    recipients = recipients.filter(role__in=roles)
                total += notify_users(
                    school, recipients,
                    title=title, body=body,
                    kind=Notification.Kind.GENERIC,
                    link='/notifications/',
                    actor=request.user,
                )
                school_count += 1

            self.message_user(
                request,
                f"Broadcast delivered to {total} {label} across {school_count} school(s).",
            )
            return redirect('admin:master_schools')

        schools = School.objects.all().order_by('name')
        context = {
            **self.admin_site.each_context(request),
            'title': 'Broadcast to Schools',
            'schools': schools,
            'opts': self.model._meta,
        }
        return render(request, 'admin/portal/school/broadcast.html', context)

    def _approval_redirect(self, request):
        return redirect(request.META.get('HTTP_REFERER') or 'admin:master_schools')

    def approve_school_view(self, request, school_id):
        from .notifications import notify_school_approved
        school = get_object_or_404(School, id=school_id)
        if request.method == 'POST':
            was_pending = school.approval_status != School.ApprovalStatus.APPROVED
            school.approval_status = School.ApprovalStatus.APPROVED
            school.save(update_fields=['approval_status'])
            if was_pending:
                notify_school_approved(school, actor=request.user)
        return self._approval_redirect(request)

    def reject_school_view(self, request, school_id):
        school = get_object_or_404(School, id=school_id)
        if request.method == 'POST':
            school.approval_status = School.ApprovalStatus.REJECTED
            school.save(update_fields=['approval_status'])
        return self._approval_redirect(request)

    # ------------------------------------------------------------------
    # Platform student-licence invoices (superuser-only sales workflow)
    # ------------------------------------------------------------------
    def _invoice_guard(self, request):
        if not _pay_superuser(request):
            return HttpResponseForbidden('Only platform superusers can prepare student licence invoices.')
        return None

    def _invoice_recipient_rows(self, school):
        from portal import communications as comms
        rows = []
        for user in comms.recipient_profiles(school):
            profile = comms.profile_for(user, create=False)
            rows.append({
                'user': user,
                'profile': profile,
                'name': (profile.contact_name if profile and profile.contact_name else
                         user.get_full_name() or user.username),
                'phone': profile.whatsapp_number if profile else '',
                'status': profile.get_phone_authorization_status_display() if profile else 'No profile',
                'ready': comms.administrative_contact_ready(profile),
                'marketing': comms.marketing_allowed(profile),
            })
        return rows

    def whatsapp_invoice_students_json(self, request, school_id):
        deny = self._invoice_guard(request)
        if deny:
            return deny
        from portal import communications as comms
        from portal import payments as payment_svc
        school = get_object_or_404(School, pk=school_id)
        feature = comms.pro_feature()
        if feature is None:
            return JsonResponse({'error': 'Per-learner Pro feature is not configured.'}, status=400)

        qs = (Student.objects.filter(school=school, is_alumni=False, is_removed=False)
              .select_related('grade', 'stream'))
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q)
                           | Q(admission_number__icontains=q))
        if request.GET.get('grade_id'):
            qs = qs.filter(grade_id=request.GET['grade_id'])
        if request.GET.get('stream_id'):
            qs = qs.filter(stream_id=request.GET['stream_id'])

        covered = payment_svc.live_entitlement_ids(school, feature)
        pending = payment_svc.open_request_student_ids(school, feature)
        rows = []
        for student in qs.order_by('first_name', 'last_name', 'admission_number')[:500]:
            state = 'covered' if student.pk in covered else 'pending' if student.pk in pending else 'eligible'
            rows.append({
                'id': student.pk,
                'name': f'{student.first_name} {student.last_name}'.strip(),
                'adm': student.admission_number,
                'cls': f'{student.grade.name if student.grade else ""} {student.stream.name if student.stream else ""}'.strip(),
                'grade_id': student.grade_id,
                'stream_id': student.stream_id,
                'state': state,
            })
        return JsonResponse({'students': rows, 'unit_price': str(feature.unit_price)})

    def whatsapp_invoice_composer(self, request, school_id):
        deny = self._invoice_guard(request)
        if deny:
            return deny
        from portal import communications as comms
        from portal import payments as payment_svc

        school = get_object_or_404(School, pk=school_id)
        feature = comms.pro_feature()
        recipients = self._invoice_recipient_rows(school)

        if request.method == 'POST':
            action = request.POST.get('action', 'create_invoice')
            recipient_user = get_object_or_404(
                User, pk=request.POST.get('recipient_id'), school=school,
                role=User.Role.ADMIN, is_active=True)
            profile = comms.profile_for(recipient_user, create=True)

            if action == 'verify_contact':
                try:
                    comms.verify_contact(
                        profile, request.user,
                        phone_number=request.POST.get('whatsapp_number', ''),
                        evidence_note=request.POST.get('verification_note', ''),
                    )
                except ValidationError as exc:
                    for message in exc.messages:
                        messages.error(request, message)
                else:
                    messages.success(request, 'Recipient contact verified for service communications. Marketing consent was not changed.')
                return redirect(reverse('admin:school_whatsapp_invoice', args=[school.pk]) + f'?recipient={recipient_user.pk}')

            quotation_requested = bool(request.POST.get('quotation_requested'))
            quotation_note = request.POST.get('quotation_request_note', '').strip()
            if not quotation_requested:
                messages.error(request, 'Confirm that the school requested this quotation or invoice before preparing it.')
            elif not quotation_note:
                messages.error(request, 'Record how the school requested the quotation (for example: WhatsApp request, call or email).')
            else:
                problems = comms.invoice_readiness(profile, quotation_requested=True)
                if problems:
                    for problem in problems:
                        messages.error(request, problem)
                else:
                    try:
                        invoice = comms.create_platform_invoice(
                            school, request.user, request.POST.getlist('students'),
                            recipient_user=recipient_user,
                            quotation_requested=quotation_requested,
                            quotation_request_note=quotation_note,
                            select_all_eligible=bool(request.POST.get('select_all_eligible')),
                        )
                    except ValidationError as exc:
                        for message in exc.messages:
                            messages.error(request, message)
                    else:
                        messages.success(request, f'Invoice {invoice.reference} prepared. Review it before opening WhatsApp.')
                        return redirect('admin:school_whatsapp_invoice_detail', school_id=school.pk, reference=invoice.reference)

        selected_id = int(request.GET.get('recipient') or request.POST.get('recipient_id') or 0)
        if not selected_id and recipients:
            best = comms.best_recipient(school)
            selected_id = best.pk if best else recipients[0]['user'].pk
        summary = payment_svc.coverage_summary(school, feature) if feature else {
            'total': 0, 'covered': 0, 'pending': 0, 'eligible': 0}
        context = {
            **self.admin_site.each_context(request),
            'title': f'WhatsApp invoice — {school.name}',
            'opts': self.model._meta,
            'school': school,
            'feature': feature,
            'recipients': recipients,
            'selected_recipient_id': selected_id,
            'summary': summary,
            'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
            'streams': StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'),
            'maintenance_note': 'Student licences are one-time purchases. School-wide maintenance remains separate: Year 1 waived, then KSh 5,000/year from Year 2 under current pricing.',
        }
        return render(request, 'admin/portal/school/whatsapp_invoice_composer.html', context)

    def whatsapp_invoice_history(self, request, school_id):
        deny = self._invoice_guard(request)
        if deny:
            return deny
        school = get_object_or_404(School, pk=school_id)
        invoices = (StudentPaymentRequest.objects
                    .filter(school=school, initiated_by=StudentPaymentRequest.Initiator.PLATFORM)
                    .select_related('feature', 'requested_by').order_by('-created_at'))
        context = {
            **self.admin_site.each_context(request),
            'title': f'Invoices — {school.name}',
            'opts': self.model._meta,
            'school': school,
            'invoices': invoices,
        }
        return render(request, 'admin/portal/school/whatsapp_invoice_history.html', context)

    def _platform_invoice_or_404(self, school, reference):
        return get_object_or_404(
            StudentPaymentRequest.objects.select_related('school', 'feature', 'requested_by'),
            school=school, reference=reference,
            initiated_by=StudentPaymentRequest.Initiator.PLATFORM)

    def whatsapp_invoice_detail(self, request, school_id, reference):
        deny = self._invoice_guard(request)
        if deny:
            return deny
        from portal import communications as comms
        school = get_object_or_404(School, pk=school_id)
        invoice = self._platform_invoice_or_404(school, reference)
        profile = comms.invoice_recipient_profile(invoice)
        live_marketing = comms.current_invoice_marketing_permission(invoice)
        try:
            message = comms.build_invoice_message(invoice, include_marketing=live_marketing)
            whatsapp_url = comms.build_invoice_whatsapp_url(invoice, include_marketing=live_marketing)
            message_error = ''
        except ValidationError as exc:
            message = ''
            whatsapp_url = ''
            message_error = '; '.join(exc.messages)
        items = invoice.items.select_related('student__grade', 'student__stream').order_by('student_name')
        events = [event for event in CommunicationEvent.objects.filter(
            school=school, purpose=CommunicationEvent.Purpose.INVOICE).order_by('-created_at')[:50]
            if event.metadata.get('reference') == invoice.reference]
        shareable = invoice.status in ('PENDING', 'AWAITING_VERIFICATION') and bool(whatsapp_url)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Invoice {invoice.reference}',
            'opts': self.model._meta,
            'school': school,
            'invoice': invoice,
            'items': items,
            'message': message,
            'message_error': message_error,
            'whatsapp_url': whatsapp_url,
            'shareable': shareable,
            'recipient_profile': profile,
            'live_marketing': live_marketing,
            'events': events,
        }
        return render(request, 'admin/portal/school/whatsapp_invoice_detail.html', context)

    def whatsapp_invoice_share(self, request, school_id, reference):
        deny = self._invoice_guard(request)
        if deny:
            return deny
        from portal import communications as comms
        if request.method != 'POST':
            return JsonResponse({'error': 'POST required.'}, status=405)
        school = get_object_or_404(School, pk=school_id)
        invoice = self._platform_invoice_or_404(school, reference)
        if invoice.status not in ('PENDING', 'AWAITING_VERIFICATION'):
            return JsonResponse({'error': 'Only open invoices can be shared or resent.'}, status=400)
        profile = comms.invoice_recipient_profile(invoice)
        problems = []
        if not invoice.quotation_requested:
            problems.append('The invoice has no recorded school quotation request.')
        if not comms.administrative_contact_ready(profile):
            problems.append('The recipient number is not currently authorized/verified for service communication.')
        if problems:
            return JsonResponse({'error': ' '.join(problems)}, status=400)
        live_marketing = comms.current_invoice_marketing_permission(invoice)
        try:
            url = comms.build_invoice_whatsapp_url(invoice, include_marketing=live_marketing)
        except ValidationError as exc:
            return JsonResponse({'error': '; '.join(exc.messages)}, status=400)
        comms.mark_invoice_shared(invoice, request.user, resend=bool(invoice.share_count))
        return JsonResponse({'ok': True, 'url': url})

    def _whatsapp_number(self, phone):
        digits = re.sub(r'[^\d]', '', phone or '')
        if not digits:
            return ''
        if digits.startswith('254'):
            return digits
        if digits.startswith('0'):
            rest = digits.lstrip('0')
            if not rest:
                return ''
            if rest.startswith('254'):
                return rest
            return '254' + rest
        return digits

    def _master_data(self, school):
        from .activation import school_onboarding_health
        admin_user = User.objects.filter(school=school, role=User.Role.ADMIN).first()
        phone_clean = re.sub(r'[^\d+]', '', school.phone or '')
        phone_wa = self._whatsapp_number(school.phone)
        parent_count = User.objects.filter(school=school, role=User.Role.PARENT).count()
        student_count = Student.objects.filter(school=school, is_alumni=False, is_removed=False).count()
        teacher_count = TeacherProfile.objects.filter(school=school).count()
        mark_count = Mark.objects.filter(school=school).count()
        referral = Referral.objects.filter(referred_school=school).select_related('referrer').first()

        admin_display = admin_user.get_full_name() or admin_user.username if admin_user else 'there'
        welcome_msg = (
            f"Hello {admin_display} 🎉 Welcome to Mwalimu Ease.\n\n"
            f"Great news: {school.name} has been approved.\n\n"
            f"Continue setup directly here:\n"
            f"https://mwalimuease.com/onboarding/continue/\n\n"
            f"Use the admin credentials you received during signup. If you forgot "
            f"your password, reply to this message or email support@mwalimuease.com "
            f"and we'll help you reset it.\n\n"
            f"If you'd like help adding teachers or importing learners, we can walk "
            f"you through it."
        )

        return {
            'school': school,
            'approval_status': school.approval_status,
            'onboarding': school_onboarding_health(school),
            'welcome_wa': f"https://wa.me/{phone_wa}?text={quote(welcome_msg)}" if phone_wa else '',
            'phone_clean': phone_clean,
            'phone_wa': phone_wa,
            'admin_user': admin_user,
            'admin_name': admin_user.get_full_name() or admin_user.username if admin_user else '-',
            'admin_email': admin_user.email if admin_user and admin_user.email else '-',
            'school_phone': school.phone or '-',
            'registration_date': school.created_at,
            'student_count': student_count,
            'teacher_count': teacher_count,
            'parent_count': parent_count,
            'mark_count': mark_count,
            'last_activity': admin_user.last_login if admin_user and admin_user.last_login else None,
            'paid_status': 'Paid' if school.is_paid else 'Free',
            'expiry_date': school.pro_expiry_date,
            'referral_code': referral.referrer.referral_code if referral and referral.referrer and referral.referrer.referral_code else '-',
            'referrer': referral.referrer.get_full_name() or referral.referrer.username if referral and referral.referrer else '-',
        }

    def master_schools_view(self, request):
        from .activation import activation_metrics
        schools = School.objects.all().order_by('-created_at')
        approval_filter = request.GET.get('approval')
        if approval_filter in ('PENDING', 'APPROVED', 'REJECTED'):
            schools = schools.filter(approval_status=approval_filter)
        rows = [self._master_data(school) for school in schools]
        health_filter = request.GET.get('health')
        health_filter_labels = {
            'never_returned': 'Approved — never returned',
            'setup_incomplete': 'Configuration incomplete',
            'needs_teacher': 'Needs first teacher',
            'needs_student': 'Needs first learner',
            'inactive_after_7d': 'Inactive after 7 days',
            'activated': 'Activated',
        }
        if health_filter == 'inactive_after_7d':
            rows = [row for row in rows if row['onboarding']['inactive_after_7d']]
        elif health_filter in health_filter_labels:
            rows = [row for row in rows if row['onboarding']['key'] == health_filter]

        sort = request.GET.get('sort', 'created_at')
        direction = request.GET.get('dir', 'desc')
        reverse = direction == 'desc'

        if sort == 'students':
            rows.sort(key=lambda x: x['student_count'], reverse=reverse)
        elif sort == 'teachers':
            rows.sort(key=lambda x: x['teacher_count'], reverse=reverse)
        elif sort == 'parents':
            rows.sort(key=lambda x: x['parent_count'], reverse=reverse)
        elif sort == 'marks':
            rows.sort(key=lambda x: x['mark_count'], reverse=reverse)
        elif sort == 'school':
            rows.sort(key=lambda x: x['school'].name.lower(), reverse=reverse)
        else:
            rows.sort(key=lambda x: x['school'].created_at or timezone.now(), reverse=reverse)

        context = {
            **self.admin_site.each_context(request),
            'title': 'Master Schools Table',
            'rows': rows,
            'opts': self.model._meta,
            'sort': sort,
            'dir': direction,
            'approval_filter': approval_filter,
            'health_filter': health_filter,
            'health_filter_labels': health_filter_labels,
            'pending_count': School.objects.filter(approval_status=School.ApprovalStatus.PENDING).count(),
            'activation_metrics': activation_metrics(),
        }
        return render(request, 'admin/portal/school/master_schools.html', context)

    def pending_schools_view(self, request):
        """Focused queue of schools awaiting approval, styled like master schools."""
        schools = School.objects.filter(approval_status=School.ApprovalStatus.PENDING).order_by('-created_at')
        rows = [self._master_data(school) for school in schools]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Pending School Approvals',
            'rows': rows,
            'opts': self.model._meta,
        }
        return render(request, 'admin/portal/school/pending_schools.html', context)

    def school_activity_logs_view(self, request):
        """Site-wide audit trail: what members of every school are doing."""
        from django.core.paginator import Paginator

        logs = ActivityLog.objects.select_related('school', 'user').all()

        school_id = request.GET.get('school', '').strip()
        category = request.GET.get('category', '').strip().upper()
        q = request.GET.get('q', '').strip()

        if school_id.isdigit():
            logs = logs.filter(school_id=int(school_id))
        if category in ('CREATE', 'UPDATE', 'DELETE', 'OTHER'):
            logs = logs.filter(category=category)
        if q:
            logs = logs.filter(
                Q(action__icontains=q) |
                Q(actor_name__icontains=q) |
                Q(details__icontains=q) |
                Q(school__name__icontains=q)
            )

        paginator = Paginator(logs, 50)
        page_obj = paginator.get_page(request.GET.get('page'))

        context = {
            **self.admin_site.each_context(request),
            'title': 'School Activity Logs',
            'page_obj': page_obj,
            'schools': School.objects.order_by('name'),
            'school_id': school_id,
            'category': category,
            'q': q,
        }
        return render(request, 'admin/portal/school/activity_logs.html', context)

    # Official Mwalimu Ease letterhead artwork used as PDF page backgrounds.
    _LETTERHEAD = os.path.join(settings.BASE_DIR, 'static', 'receipts', 'letterhead.jpg')
    _LETTERHEAD_TOP = os.path.join(settings.BASE_DIR, 'static', 'receipts', 'letterhead_top.jpg')
    _LETTERHEAD_BOTTOM = os.path.join(settings.BASE_DIR, 'static', 'receipts', 'letterhead_bottom.jpg')

    def _letterhead_page(self, canvas, doc):
        """Paint the full official letterhead behind an A4 portrait page."""
        try:
            canvas.drawImage(self._LETTERHEAD, 0, 0, width=A4[0], height=A4[1])
        except Exception:
            pass

    def _letterhead_bands(self, canvas, doc):
        """Paint the letterhead's top/bottom bands on a landscape A4 page."""
        w, h = landscape(A4)
        try:
            top_h = w * 240 / 904
            bot_h = w * 90 / 904
            canvas.drawImage(self._LETTERHEAD_TOP, 0, h - top_h, width=w, height=top_h)
            canvas.drawImage(self._LETTERHEAD_BOTTOM, 0, 0, width=w, height=bot_h)
        except Exception:
            pass

    def _pdf_response(self, filename, build_fn, portrait=False, on_page=None,
                      margins=(30, 30, 30, 30)):
        buffer = BytesIO()
        if portrait:
            # Margins keep content inside the letterhead's white body zone.
            doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=55, leftMargin=55, topMargin=178, bottomMargin=205)
        else:
            right, left, top, bottom = margins
            doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), rightMargin=right, leftMargin=left, topMargin=top, bottomMargin=bottom)
        elements = build_fn()
        if on_page is not None:
            doc.build(elements, onFirstPage=on_page, onLaterPages=on_page)
        else:
            doc.build(elements)
        buffer.seek(0)
        return HttpResponse(buffer.getvalue(), content_type='application/pdf', headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    def download_school_pdf(self, request, school_id):
        school = get_object_or_404(School, id=school_id)
        data = self._master_data(school)

        def build():
            styles = getSampleStyleSheet()
            title = ParagraphStyle('title', fontSize=16, textColor=colors.HexColor('#0f172a'), spaceAfter=10, fontName='Helvetica-Bold')
            label = ParagraphStyle('label', fontSize=10, textColor=colors.HexColor('#475569'), fontName='Helvetica-Bold')
            value = ParagraphStyle('value', fontSize=10, textColor=colors.HexColor('#0f172a'), fontName='Helvetica')
            rows = [
                [Paragraph('Field', label), Paragraph('Value', label)],
                ['School Name', data['school'].name],
                ['School Code', data['school'].code],
                ['Admin Name', data['admin_name']],
                ['Admin Email', data['admin_email']],
                ['Registration Date', data['registration_date'].strftime('%b %d, %Y') if data['registration_date'] else '-'],
                ['Students', str(data['student_count'])],
                ['Teachers', str(data['teacher_count'])],
                ['Parents', str(data['parent_count'])],
                ['Marks Entered', str(data['mark_count'])],
                ['Recent Activity', data['last_activity'].strftime('%b %d, %Y %H:%M') if data['last_activity'] else 'No recent activity'],
                ['Paid / Free', data['paid_status']],
                ['Expiry Date', data['expiry_date'].strftime('%b %d, %Y') if data['expiry_date'] else '-'],
                ['Referral Code', data['referral_code']],
                ['Referred By', data['referrer']],
            ]
            t = Table(rows, colWidths=[1.8 * inch, 4.9 * inch])
            t.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0e6bd3')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 11),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                ('BACKGROUND', (0, 1), (-1, -1), colors.whitesmoke),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('LEFTPADDING', (0, 0), (-1, -1), 12),
                ('RIGHTPADDING', (0, 0), (-1, -1), 12),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
            ]))
            return [Paragraph(f"{data['school'].name} — School Report", title), Spacer(1, 0.2 * inch), t]

        return self._pdf_response(f"{data['school'].code}_school_report.pdf", build,
                                  portrait=True, on_page=self._letterhead_page)

    def school_license_pdf(self, request, school_id):
        """Certificate of License PDF for a school — official letterhead."""
        school = get_object_or_404(School, id=school_id)
        from certificates.receipts import generate_document_pdf, record_issued_document
        from .views import _license_certificate_data
        pdf = generate_document_pdf('license', _license_certificate_data(school))
        pdf_bytes = pdf.getvalue()
        record_issued_document(
            'license', school.code,
            f'{school.name} — Certificate of License', pdf_bytes,
            school=school, user=request.user)
        resp = HttpResponse(pdf_bytes, content_type='application/pdf')
        resp['Content-Disposition'] = (
            f'attachment; filename="{school.code}_certificate_of_license.pdf"')
        return resp

    def download_all_schools_pdf(self, request):
        schools = School.objects.all().order_by('-created_at')

        def build():
            styles = getSampleStyleSheet()
            title = ParagraphStyle('title', fontSize=16, textColor=colors.HexColor('#0f172a'), spaceAfter=14, fontName='Helvetica-Bold')
            header = ParagraphStyle('header', fontSize=7, textColor=colors.white, fontName='Helvetica-Bold', alignment=1)
            cell = ParagraphStyle('cell', fontSize=7, fontName='Helvetica', leading=10)
            rows = [[
                Paragraph('School', header), Paragraph('Code', header), Paragraph('Admin', header),
                Paragraph('Email', header), Paragraph('Reg. Date', header), Paragraph('Students', header),
                Paragraph('Teachers', header), Paragraph('Parents', header), Paragraph('Marks', header),
                Paragraph('Activity', header), Paragraph('Status', header), Paragraph('Expiry', header),
                Paragraph('Ref. Code', header), Paragraph('Referrer', header)
            ]]
            for school in schools:
                d = self._master_data(school)
                rows.append([
                    Paragraph(d['school'].name, cell), Paragraph(d['school'].code, cell),
                    Paragraph(d['admin_name'], cell), Paragraph(d['admin_email'], cell),
                    Paragraph(d['registration_date'].strftime('%b %d, %Y') if d['registration_date'] else '-', cell),
                    Paragraph(str(d['student_count']), cell), Paragraph(str(d['teacher_count']), cell),
                    Paragraph(str(d['parent_count']), cell), Paragraph(str(d['mark_count']), cell),
                    Paragraph(d['last_activity'].strftime('%b %d, %Y') if d['last_activity'] else '—', cell),
                    Paragraph(d['paid_status'], cell), Paragraph(d['expiry_date'].strftime('%b %d, %Y') if d['expiry_date'] else '—', cell),
                    Paragraph(d['referral_code'], cell), Paragraph(d['referrer'], cell),
                ])
            t = Table(rows, repeatRows=1, colWidths=[1.4*inch, 0.9*inch, 1.1*inch, 1.2*inch, 0.75*inch, 0.55*inch, 0.55*inch, 0.55*inch, 0.55*inch, 0.75*inch, 0.55*inch, 0.75*inch, 0.75*inch, 0.9*inch])
            t.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0e6bd3')),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                ('TOPPADDING', (0, 0), (-1, 0), 8),
                ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
            ]))
            return [Paragraph('Mwalimu Ease — Master Schools Report', title), Spacer(1, 0.2 * inch), t]

        return self._pdf_response('master_schools_report.pdf', build,
                                  on_page=self._letterhead_bands,
                                  margins=(30, 30, 232, 95))

    def download_all_schools_excel(self, request):
        schools = School.objects.all().order_by('-created_at')

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Master Schools"

        headers = [
            'School', 'Code', 'Phone', 'Admin Name', 'Admin Email',
            'Registration Date', 'Students', 'Teachers', 'Parents', 'Marks',
            'Recent Activity', 'Status', 'Expiry', 'Ref. Code', 'Referrer'
        ]
        ws.append(headers)

        header_fill = openpyxl.styles.PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
        for col_num, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_num)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

        for school in schools:
            d = self._master_data(school)
            ws.append([
                d['school'].name,
                d['school'].code,
                d['school_phone'],
                d['admin_name'],
                d['admin_email'],
                d['registration_date'].strftime('%b %d, %Y') if d['registration_date'] else '-',
                d['student_count'],
                d['teacher_count'],
                d['parent_count'],
                d['mark_count'],
                d['last_activity'].strftime('%b %d, %Y %H:%M') if d['last_activity'] else 'No recent activity',
                d['paid_status'],
                d['expiry_date'].strftime('%b %d, %Y') if d['expiry_date'] else '-',
                d['referral_code'],
                d['referrer'],
            ])

        for column in ws.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            adjusted_width = min(max_length + 2, 60)
            ws.column_dimensions[column_letter].width = adjusted_width

        buffer = BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        return HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition': 'attachment; filename="master_schools_report.xlsx"'}
        )

# 3. Grade Admin
class StreamInline(admin.TabularInline):
    model = StreamDefinition
    extra = 1

@admin.register(GradeDefinition)
class GradeDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'sequence')
    search_fields = ('name',)
    list_filter = ('school',)
    inlines = [StreamInline]

# 4. Stream Admin
@admin.register(StreamDefinition)
class StreamDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'grade', 'school')
    search_fields = ('name',)
    list_filter = ('grade', 'school')

# 5. Teacher Admin
@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ('first_name', 'last_name', 'school', 'is_class_teacher', 'assigned_stream')
    search_fields = ('first_name', 'last_name')
    list_filter = ('school', 'is_class_teacher')

# 6. Student Admin
@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('admission_number', 'first_name', 'last_name', 'grade', 'stream', 'is_alumni')
    search_fields = ('first_name', 'last_name', 'admission_number')
    list_filter = ('school', 'grade', 'is_alumni', 'graduation_year')
    autocomplete_fields = ['grade', 'stream']

@admin.register(Assessment)
class AssessmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'academic_year', 'type', 'is_active', 'school')
    list_filter = ('school', 'academic_year', 'type', 'is_active')

@admin.register(Mark)
class MarkAdmin(admin.ModelAdmin):
    list_display = ('student', 'subject', 'assessment', 'score', 'max_score')
    list_filter = ('assessment', 'subject', 'school')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')

@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ('name', 'system', 'school', 'requires_lab')
    list_filter = ('system', 'school', 'requires_lab')

@admin.register(SchoolBranding)
class SchoolBrandingAdmin(admin.ModelAdmin):
    list_display = ('school', 'head_name', 'head_designation')

@admin.register(SubjectAssignment)
class SubjectAssignmentAdmin(admin.ModelAdmin):
    list_display = ('teacher', 'subject', 'grade', 'stream', 'lessons_per_week', 'double_lessons_per_week', 'school')
    list_filter = ('school', 'subject')

@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'date', 'status', 'stream')
    list_filter = ('date', 'status', 'school')

@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ('title', 'author', 'category', 'available_copies', 'school')
    list_filter = ('school', 'category')
    search_fields = ('title', 'author')

@admin.register(BookCategory)
class BookCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'school')

@admin.register(Borrowing)
class BorrowingAdmin(admin.ModelAdmin):
    list_display = ('book', 'student', 'teacher', 'issue_date', 'due_date', 'status')
    list_filter = ('status', 'school')

@admin.register(FeeCategory)
class FeeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'school')

@admin.register(FeeStructure)
class FeeStructureAdmin(admin.ModelAdmin):
    list_display = ('category', 'grade', 'amount', 'term', 'school')
    list_filter = ('term', 'school', 'grade')

@admin.register(StudentFee)
class StudentFeeAdmin(admin.ModelAdmin):
    list_display = ('student', 'fee_structure', 'amount_due', 'amount_paid', 'status')
    list_filter = ('status', 'school')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')

@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ('student_fee', 'amount', 'date', 'method', 'reference')
    list_filter = ('method', 'date', 'student_fee__school')

    def save_model(self, request, obj, form, change):
        from django.db import transaction
        with transaction.atomic():
            super().save_model(request, obj, form, change)


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ('name', 'capacity', 'is_lab', 'school')
    list_filter = ('school', 'is_lab')
    search_fields = ('name',)


@admin.register(Period)
class PeriodAdmin(admin.ModelAdmin):
    list_display = ('name', 'start_time', 'end_time', 'is_break', 'sequence', 'school')
    list_filter = ('school', 'is_break')
    ordering = ('sequence', 'start_time')


@admin.register(TimetableBatch)
class TimetableBatchAdmin(admin.ModelAdmin):
    list_display = ('academic_term', 'status', 'generated_at', 'published_at', 'school')
    list_filter = ('school', 'status', 'academic_term__year')
    ordering = ('-generated_at',)


@admin.register(TimetableEntry)
class TimetableEntryAdmin(admin.ModelAdmin):
    list_display = ('batch', 'day', 'period', 'stream', 'assignment', 'room')
    list_filter = ('school', 'day', 'batch', 'period')
    ordering = ('day', 'period__sequence')


@admin.register(TeacherAvailability)
class TeacherAvailabilityAdmin(admin.ModelAdmin):
    list_display = ('teacher', 'day', 'period', 'school')
    list_filter = ('school', 'day', 'teacher')


@admin.register(TimetableWeights)
class TimetableWeightsAdmin(admin.ModelAdmin):
    list_display = ('school', 'teacher_gap_weight', 'same_subject_repetition_weight', 'even_spread_weight')
    list_filter = ('school',)


@admin.register(ParentAccessCode)
class ParentAccessCodeAdmin(admin.ModelAdmin):
    list_display = ('student', 'code', 'is_used', 'school', 'created_at')
    list_filter = ('is_used', 'school', 'created_at')
    search_fields = ('student__first_name', 'student__admission_number', 'code')


@admin.register(ParentStudentLink)
class ParentStudentLinkAdmin(admin.ModelAdmin):
    list_display = ('parent', 'student', 'relationship', 'is_verified', 'school')
    list_filter = ('relationship', 'is_verified', 'school')
    search_fields = ('parent__username', 'parent__first_name', 'parent__last_name', 'student__first_name', 'student__admission_number')


class ElectiveGroupSubjectInline(admin.TabularInline):
    model = ElectiveGroupSubject
    extra = 1

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if not request.user.is_superuser and request.user.school:
            if db_field.name in ('subject', 'teacher', 'room', 'double_room'):
                kwargs['queryset'] = db_field.remote_field.model.objects.filter(school=request.user.school)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(ElectiveGroup)
class ElectiveGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'learning_stage', 'sessions_per_week', 'double_sessions_per_week', 'is_active', 'school')
    list_filter = ('school', 'learning_stage', 'is_active')
    search_fields = ('name',)
    filter_horizontal = ('streams',)
    inlines = [ElectiveGroupSubjectInline]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not request.user.is_superuser and request.user.school:
            return qs.filter(school=request.user.school)
        return qs

    def save_model(self, request, obj, form, change):
        if not obj.school_id and not request.user.is_superuser and request.user.school:
            obj.school = request.user.school
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if not request.user.is_superuser and request.user.school:
            for formset in formsets:
                for instance in formset.save(commit=False):
                    if not instance.school_id:
                        instance.school = request.user.school
                        instance.save()

    def formfield_for_manytomanyfield(self, db_field, request, **kwargs):
        if not request.user.is_superuser and request.user.school and db_field.name == 'streams':
            kwargs['queryset'] = StreamDefinition.objects.filter(school=request.user.school)
        return super().formfield_for_manytomanyfield(db_field, request, **kwargs)


@admin.register(ElectiveGroupSubject)
class ElectiveGroupSubjectAdmin(admin.ModelAdmin):
    list_display = ('group', 'subject', 'teacher', 'room', 'double_room', 'school')
    list_filter = ('school', 'group', 'subject')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not request.user.is_superuser and request.user.school:
            return qs.filter(school=request.user.school)
        return qs

    def save_model(self, request, obj, form, change):
        if not obj.school_id and not request.user.is_superuser and request.user.school:
            obj.school = request.user.school
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if not request.user.is_superuser and request.user.school:
            if db_field.name in ('group', 'subject', 'teacher', 'room', 'double_room'):
                kwargs['queryset'] = db_field.remote_field.model.objects.filter(school=request.user.school)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

# ----------------------------------------------------------------------
# Student Clearance Workflow
# ----------------------------------------------------------------------
@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'dept_type', 'is_active', 'head_of_department', 'school')
    list_filter = ('school', 'dept_type', 'is_active')
    search_fields = ('name', 'code')
    filter_horizontal = ('subjects',)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not request.user.is_superuser and request.user.school:
            return qs.filter(school=request.user.school)
        return qs


class DepartmentalClearanceInline(admin.TabularInline):
    model = DepartmentalClearance
    extra = 0
    readonly_fields = ('updated_at', 'cleared_at')


class RoleClearanceInline(admin.TabularInline):
    model = RoleClearance
    extra = 0
    readonly_fields = ('updated_at', 'cleared_at')


@admin.register(ClearanceSession)
class ClearanceSessionAdmin(admin.ModelAdmin):
    list_display = ('student', 'school', 'academic_year', 'term', 'reason', 'status', 'initiated_by', 'initiated_at', 'completed_at', 'is_deleted')
    list_filter = ('school', 'status', 'reason', 'academic_year')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')
    inlines = [DepartmentalClearanceInline, RoleClearanceInline]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not request.user.is_superuser and request.user.school:
            return qs.filter(school=request.user.school)
        return qs


@admin.register(DepartmentalClearance)
class DepartmentalClearanceAdmin(admin.ModelAdmin):
    list_display = ('session', 'department', 'status', 'cleared_by', 'updated_at')
    list_filter = ('school', 'status', 'department')


@admin.register(RoleClearance)
class RoleClearanceAdmin(admin.ModelAdmin):
    list_display = ('session', 'role', 'status', 'cleared_by', 'updated_at')
    list_filter = ('school', 'status', 'role')


@admin.register(ClearanceAuditLog)
class ClearanceAuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'session', 'item_label', 'actor_name', 'action', 'ip_address')
    list_filter = ('school', 'action', 'created_at')
    readonly_fields = ('school', 'session', 'item_label', 'user', 'actor_name', 'action', 'remarks', 'ip_address', 'created_at')
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'recipient', 'kind', 'title', 'is_read')
    list_filter = ('school', 'kind', 'is_read', 'created_at')
    readonly_fields = ('school', 'recipient', 'actor', 'kind', 'title', 'body',
                       'link', 'dedupe_key', 'is_read', 'created_at')
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False


# ----------------------------------------------------------------------
# Selective student payments — platform-level billing (superuser only)
# ----------------------------------------------------------------------
def _pay_superuser(request):
    return request.user.is_active and request.user.is_superuser


class _PayAdminMixin:
    def has_module_permission(self, request):
        return _pay_superuser(request)

    def has_view_permission(self, request, obj=None):
        return _pay_superuser(request)

    def has_add_permission(self, request):
        return _pay_superuser(request)

    def has_change_permission(self, request, obj=None):
        return _pay_superuser(request)

    def has_delete_permission(self, request, obj=None):
        return _pay_superuser(request)


@admin.register(PrivacyNoticeVersion)
class PrivacyNoticeVersionAdmin(_PayAdminMixin, admin.ModelAdmin):
    list_display = ('version', 'title', 'effective_at', 'is_active', 'created_at')
    list_filter = ('is_active', 'effective_at')
    search_fields = ('version', 'title')
    readonly_fields = ('created_at',)


@admin.register(CommunicationProfile)
class CommunicationProfileAdmin(_PayAdminMixin, admin.ModelAdmin):
    """Platform-level consent/contact administration. Preferences are read-only
    because marketing consent must come from the data subject's affirmative
    action; the invoice workflow can record independent contact verification."""
    list_display = ('user', 'school', 'whatsapp_number', 'phone_authorization_status',
                    'marketing_consent', 'notice_version', 'updated_at')
    list_filter = ('phone_authorization_status', 'marketing_consent', 'school', 'notice_version')
    search_fields = ('user__username', 'user__first_name', 'user__last_name',
                     'contact_name', 'whatsapp_number', 'school__name', 'school__code')
    readonly_fields = ('user', 'school', 'contact_name', 'whatsapp_number',
                       'phone_authorization_status', 'phone_authorized_at',
                       'phone_verified_at', 'phone_verified_by', 'notice_version',
                       'notice_acknowledged_at', 'marketing_consent',
                       'marketing_consent_at', 'marketing_withdrawn_at',
                       'created_at', 'updated_at')
    actions = ('record_whatsapp_withdrawal', 'record_email_withdrawal')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def _withdraw(self, request, queryset, source, label):
        from portal import communications as comms
        count = 0
        for profile in queryset:
            if not profile.whatsapp_number:
                self.message_user(request, f'{profile.user}: no WhatsApp number recorded.', level=messages.ERROR)
                continue
            comms.withdraw_marketing(
                profile, source=source, actor=request.user,
                reason=f'Withdrawal received through {label} and recorded by platform staff.')
            count += 1
        if count:
            self.message_user(request, f'{count} marketing withdrawal(s) recorded. Service communication permissions were not changed.')

    @admin.action(description='Record marketing withdrawal received by WhatsApp')
    def record_whatsapp_withdrawal(self, request, queryset):
        self._withdraw(request, queryset, MarketingSuppression.Source.WHATSAPP, 'WhatsApp')

    @admin.action(description='Record marketing withdrawal received by email')
    def record_email_withdrawal(self, request, queryset):
        self._withdraw(request, queryset, MarketingSuppression.Source.EMAIL, 'email')


@admin.register(CommunicationEvent)
class CommunicationEventAdmin(_PayAdminMixin, admin.ModelAdmin):
    list_display = ('created_at', 'school', 'user', 'phone_number', 'purpose',
                    'action', 'collection_method', 'actor')
    list_filter = ('purpose', 'action', 'collection_method', 'school', 'created_at')
    search_fields = ('user__username', 'phone_number', 'evidence_text',
                     'school__name', 'school__code')
    readonly_fields = ('user', 'school', 'phone_number', 'purpose', 'action',
                       'notice_version', 'wording_version', 'collection_method',
                       'actor', 'evidence_text', 'metadata', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MarketingSuppression)
class MarketingSuppressionAdmin(_PayAdminMixin, admin.ModelAdmin):
    list_display = ('phone_number', 'school', 'user', 'source', 'active',
                    'created_at', 'lifted_at')
    list_filter = ('active', 'source', 'school', 'created_at')
    search_fields = ('phone_number', 'school__name', 'user__username', 'reason')
    readonly_fields = ('phone_number', 'user', 'school', 'source', 'reason',
                       'created_at', 'lifted_at', 'lifted_by')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaidFeature)
class PaidFeatureAdmin(_PayAdminMixin, admin.ModelAdmin):
    """Platform pricing configuration — not tenant data."""
    list_display = ('name', 'code', 'scope', 'unit_price', 'billing_days',
                    'is_active', 'enforce_paywall')
    list_filter = ('scope', 'is_active', 'enforce_paywall')
    search_fields = ('name', 'code')


class _RequestItemInline(admin.TabularInline):
    model = StudentPaymentRequestItem
    extra = 0
    can_delete = False
    readonly_fields = ('student', 'student_name', 'admission_number')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(StudentPaymentRequest)
class StudentPaymentRequestAdmin(_PayAdminMixin, admin.ModelAdmin):
    """Verification desk for selective student payments. `mark_paid` runs
    the atomic entitlement activation in portal.payments.verify_payment."""
    list_display = ('reference', 'school', 'feature', 'initiated_by', 'student_count',
                    'total_amount', 'status', 'share_count', 'created_at', 'verified_by')
    list_filter = ('status', 'initiated_by', 'feature', 'school', 'created_at')
    search_fields = ('reference', 'school__name', 'school__code',
                     'items__student_name', 'items__admission_number')
    readonly_fields = ('reference', 'school', 'feature', 'requested_by',
                       'student_count', 'unit_price', 'total_amount',
                       'whatsapp_opened_at', 'verified_by', 'verified_at',
                       'initiated_by', 'recipient_name', 'recipient_phone',
                       'quotation_requested', 'quotation_request_note',
                       'marketing_allowed', 'shared_at', 'share_count', 'created_at')
    inlines = [_RequestItemInline]
    actions = ('mark_paid', 'mark_rejected')

    @admin.action(description='Mark selected requests as PAID (activates access)')
    def mark_paid(self, request, queryset):
        from portal import payments as svc
        ok = 0
        for req in queryset:
            try:
                svc.verify_payment(req, request.user,
                                   payment_note=req.payment_note,
                                   admin_notes=req.admin_notes)
                ok += 1
            except Exception as exc:
                self.message_user(request, f'{req.reference}: {exc}',
                                  level=messages.ERROR)
        if ok:
            self.message_user(request, f'{ok} request(s) marked paid and access activated.')

    @admin.action(description='Reject selected requests')
    def mark_rejected(self, request, queryset):
        from portal import payments as svc
        ok = 0
        for req in queryset:
            try:
                svc.reject_payment(req, request.user)
                ok += 1
            except Exception as exc:
                self.message_user(request, f'{req.reference}: {exc}',
                                  level=messages.ERROR)
        if ok:
            self.message_user(request, f'{ok} request(s) rejected.')


@admin.register(StudentEntitlement)
class StudentEntitlementAdmin(_PayAdminMixin, admin.ModelAdmin):
    list_display = ('student', 'feature', 'school', 'status', 'starts_on',
                    'expires_on', 'source_request')
    list_filter = ('status', 'feature', 'school', 'expires_on')
    search_fields = ('student__first_name', 'student__last_name',
                     'student__admission_number', 'school__name')
    readonly_fields = ('student', 'feature', 'school', 'source_request',
                       'granted_by', 'created_at')


@admin.register(HubMember)
class HubMemberAdmin(admin.ModelAdmin):
    list_display = ('name', 'email', 'phone', 'status', 'paid_at', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('name', 'email', 'phone')
    readonly_fields = ('created_at', 'approved_at', 'approved_by')
    actions = ('approve_members', 'suspend_members', 'mark_pending',
               'confirm_payments')

    @admin.action(description='Confirm payment received')
    def confirm_payments(self, request, queryset):
        updated = queryset.filter(
            status=HubMember.Status.APPROVED, paid_at__isnull=True).update(
                paid_at=timezone.now(), amount=HubMember.FEE)
        self.message_user(request, f"{updated} payment(s) confirmed.")

    @admin.action(description='Approve selected members')
    def approve_members(self, request, queryset):
        updated = queryset.update(
            status=HubMember.Status.APPROVED,
            approved_by=request.user,
            approved_at=timezone.now())
        self.message_user(request, f"{updated} member(s) approved.")

    @admin.action(description='Suspend selected members')
    def suspend_members(self, request, queryset):
        updated = queryset.update(status=HubMember.Status.SUSPENDED)
        self.message_user(request, f"{updated} member(s) suspended.")

    @admin.action(description='Return selected members to pending')
    def mark_pending(self, request, queryset):
        updated = queryset.update(status=HubMember.Status.PENDING,
                                  approved_by=None, approved_at=None)
        self.message_user(request, f"{updated} member(s) set to pending.")


@admin.register(PortalAccount)
class PortalAccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'portal_role', 'school', 'status', 'created_at')
    list_filter = ('portal_role', 'status', 'school')
    search_fields = ('user__username', 'school__name', 'school__code')
    readonly_fields = ('created_at',)


@admin.register(HubResource)
class HubResourceAdmin(StorageNoticeAdminMixin, admin.ModelAdmin):
    list_display = ('title', 'category', 'subject', 'grade', 'stream', 'source', 'published_at')
    list_filter = ('category', 'source', 'subject', 'grade')
    search_fields = ('title', 'description', 'subject', 'grade', 'stream')
    raw_id_fields = ('assessment', 'published_by', 'school')
    fieldsets = (
        (None, {'fields': ('title', 'description', 'category')}),
        ('Audience', {'fields': ('subject', 'grade', 'stream'),
                      'description': 'Tag who this resource is for — leave blank for all.'}),
        ('Content', {'fields': ('source', 'document', 'url', 'assessment'),
                     'description': 'Upload a file, paste an external link, or attach an assessment.'}),
        ('Meta', {'fields': ('school', 'published_by'), 'classes': ('collapse',)}),
    )

    def save_model(self, request, obj, form, change):
        if not obj.published_by_id:
            obj.published_by = request.user
        if not obj.school_id:
            obj.school = getattr(request.user, 'school', None)
        super().save_model(request, obj, form, change)


@admin.register(HubMemberDocument)
class HubMemberDocumentAdmin(StorageNoticeAdminMixin, admin.ModelAdmin):
    """Upload a file straight onto a member's Hub account — it appears on
    their Hub home under 'My documents'."""
    list_display = ('title', 'member', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('title', 'member__name', 'member__email')
    autocomplete_fields = ('member',)
    raw_id_fields = ('uploaded_by',)

    def save_model(self, request, obj, form, change):
        if not obj.uploaded_by_id:
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(PlatformUpdateEntry)
class PlatformUpdateEntryAdmin(admin.ModelAdmin):
    list_display = ('release_date', 'title', 'module', 'category', 'status', 'published_at')
    list_filter = ('status', 'category', 'release_date')
    search_fields = ('title', 'summary', 'module', 'auto_key')
    readonly_fields = ('created_at', 'updated_at', 'published_at', 'published_by')
    actions = ('publish_entries', 'mark_draft')

    @admin.action(description='Publish selected updates')
    def publish_entries(self, request, queryset):
        count = 0
        for entry in queryset.exclude(status=PlatformUpdateEntry.Status.PUBLISHED):
            entry.publish(request.user)
            count += 1
        self.message_user(request, f'{count} update(s) published.')

    @admin.action(description='Return selected updates to draft')
    def mark_draft(self, request, queryset):
        count = queryset.update(status=PlatformUpdateEntry.Status.DRAFT, published_by=None, published_at=None)
        self.message_user(request, f'{count} update(s) returned to draft.')
