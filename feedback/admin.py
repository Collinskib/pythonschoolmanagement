"""Django Admin — Testing & Feedback Management.

Workflow: Django Admin → Feedback testers → pick a school → pick a user →
Enable / Disable. Restricted to site superusers (platform administrators);
school admins must never grant themselves or others debugging access.
"""
from django.contrib import admin, messages
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone

from portal.models import School, User

from .models import (
    DeveloperAccess, DeveloperApiToken, FeedbackAccess, FeedbackAttachment,
    FeedbackAuditLog, FeedbackComment, FeedbackDeveloperMetadata,
    FeedbackSubmission,
)


def _superuser(request):
    return request.user.is_active and request.user.is_superuser


class _SuperuserOnlyMixin:
    def has_module_permission(self, request):
        return _superuser(request)

    def has_view_permission(self, request, obj=None):
        return _superuser(request)

    def has_add_permission(self, request):
        return _superuser(request)

    def has_change_permission(self, request, obj=None):
        return _superuser(request)

    def has_delete_permission(self, request, obj=None):
        return _superuser(request)


@admin.register(FeedbackAccess)
class FeedbackAccessAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    """Tester management — the custom 'manage' view implements the
    school → user → enable/disable workflow."""
    list_display = ('user', 'school_name', 'enabled', 'enabled_at',
                    'enabled_by', 'submission_stats')
    list_filter = ('enabled', 'user__school')
    search_fields = ('user__username', 'user__first_name',
                     'user__last_name', 'user__school__name')
    readonly_fields = ('enabled_at', 'enabled_by', 'disabled_at')
    change_list_template = 'admin/feedback/feedbackaccess/change_list.html'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'user', 'user__school', 'enabled_by').annotate(
            _subs=Count('user__feedback_submissions', distinct=True),
            _bugs=Count('user__feedback_submissions', distinct=True,
                        filter=Q(user__feedback_submissions__category='BUG')),
            _open=Count('user__feedback_submissions', distinct=True,
                        filter=~Q(user__feedback_submissions__status__in=(
                            'IMPLEMENTED', 'REJECTED', 'CLOSED'))),
        )

    def school_name(self, obj):
        return obj.user.school.name if obj.user.school else '—'
    school_name.short_description = 'School'
    school_name.admin_order_field = 'user__school__name'

    def submission_stats(self, obj):
        return f'{obj._subs} submitted · {obj._bugs} bugs · {obj._open} open'
    submission_stats.short_description = 'Feedback activity'

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path('manage/', self.admin_site.admin_view(self.manage_view),
                 name='feedback_tester_manage'),
            path('manage/toggle/', self.admin_site.admin_view(self.toggle_view),
                 name='feedback_tester_toggle'),
        ]
        return custom + urls

    def manage_view(self, request):
        """School → user picker with per-user enable/disable."""
        if not _superuser(request):
            return HttpResponseForbidden('Platform administrators only.')
        school_id = request.GET.get('school')
        school = School.objects.filter(pk=school_id).first() if school_id else None
        users = []
        if school:
            users = list(
                User.objects.filter(school=school)
                .exclude(role=User.Role.STUDENT)
                .select_related('feedback_access')
                .annotate(
                    subs_count=Count('feedback_submissions', distinct=True),
                    bugs_count=Count('feedback_submissions', distinct=True,
                                filter=Q(feedback_submissions__category='BUG')),
                    open_count=Count('feedback_submissions', distinct=True,
                                filter=~Q(feedback_submissions__status__in=(
                                    'IMPLEMENTED', 'REJECTED', 'CLOSED'))),
                )
                .order_by('role', 'username'))
            for u in users:
                u.access = getattr(u, 'feedback_access', None)
        return TemplateResponse(
            request, 'admin/feedback/feedbackaccess/manage.html', {
                **self.admin_site.each_context(request),
                'title': 'Enable Visual Feedback for a user',
                'schools': School.objects.order_by('name'),
                'school': school,
                'users': users,
                'opts': self.model._meta,
            })

    def toggle_view(self, request):
        if not _superuser(request):
            return HttpResponseForbidden('Platform administrators only.')
        if request.method != 'POST':
            return redirect('admin:feedback_tester_manage')
        user = User.objects.filter(
            pk=request.POST.get('user_id')).select_related('school').first()
        if not user:
            messages.error(request, 'User not found.')
            return redirect('admin:feedback_tester_manage')

        access, _ = FeedbackAccess.objects.get_or_create(user=user)
        if access.enabled:
            access.enabled = False
            access.disabled_at = timezone.now()
            access.save(update_fields=['enabled', 'disabled_at'])
            FeedbackAuditLog.record(
                school=user.school, actor=request.user,
                action='ACCESS_DISABLED', field='enabled',
                previous='True', new='False')
            messages.success(
                request, f'Visual feedback disabled for {user.username}.')
        else:
            access.enabled = True
            access.enabled_at = timezone.now()
            access.enabled_by = request.user
            access.disabled_at = None
            access.save(update_fields=[
                'enabled', 'enabled_at', 'enabled_by', 'disabled_at'])
            FeedbackAuditLog.record(
                school=user.school, actor=request.user,
                action='ACCESS_ENABLED', field='enabled',
                previous='False', new='True')
            messages.success(
                request, f'Visual feedback enabled for {user.username}.')
        return redirect(
            f"{reverse('admin:feedback_tester_manage')}?school={user.school_id}")


class _AttachmentInline(admin.TabularInline):
    model = FeedbackAttachment
    extra = 0
    readonly_fields = ('original_filename', 'content_type', 'size',
                       'uploaded_by', 'uploaded_at')
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class _CommentInline(admin.TabularInline):
    model = FeedbackComment
    extra = 0
    readonly_fields = ('author', 'body', 'is_internal', 'created_at')
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(FeedbackSubmission)
class FeedbackSubmissionAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('reference_id', 'title', 'school', 'submitted_by',
                    'category', 'status', 'suggested_priority', 'created_at')
    list_filter = ('status', 'category', 'school', 'submitted_by',
                   'created_at')
    search_fields = ('reference_id', 'title', 'description',
                     'submitted_by__username', 'school__name', 'page_url')
    readonly_fields = ('reference_id', 'school', 'submitted_by', 'category',
                       'title', 'description', 'suggested_priority',
                       'page_url', 'page_title', 'element_type',
                       'element_text', 'element_selector',
                       'element_identifier', 'element_metadata',
                       'client_metadata', 'screenshot', 'created_at',
                       'updated_at')
    inlines = (_AttachmentInline, _CommentInline)

    def has_add_permission(self, request):
        return False


@admin.register(FeedbackDeveloperMetadata)
class FeedbackDeveloperMetadataAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('feedback', 'priority', 'assigned_to',
                    'estimated_complexity', 'updated_at')
    list_filter = ('priority', 'estimated_complexity')
    search_fields = ('feedback__reference_id', 'internal_title',
                     'developer_notes')


@admin.register(FeedbackAuditLog)
class FeedbackAuditLogAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('created_at', 'school', 'feedback', 'actor', 'action',
                    'field')
    list_filter = ('action', 'school', 'created_at')
    search_fields = ('feedback__reference_id', 'actor__username',
                     'previous_value', 'new_value')
    readonly_fields = ('feedback', 'school', 'actor', 'action', 'field',
                       'previous_value', 'new_value', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(DeveloperAccess)
class DeveloperAccessAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('user', 'can_read', 'can_write', 'granted_by',
                    'granted_at', 'revoked_at', 'is_active')
    list_filter = ('can_write',)
    search_fields = ('user__username',)


@admin.register(DeveloperApiToken)
class DeveloperApiTokenAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('name', 'user', 'prefix', 'can_read', 'can_write',
                    'expires_at', 'revoked_at', 'last_used_at', 'is_active')
    readonly_fields = ('prefix', 'token_hash', 'created_at', 'last_used_at')

    def has_add_permission(self, request):
        # Tokens must be minted via the dashboard so the plaintext is shown.
        return False
