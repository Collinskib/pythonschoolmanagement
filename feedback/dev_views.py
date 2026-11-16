"""Developer-facing dashboard, triage actions, Devin task export and API
token management — all behind developer_required / write gates."""
import json as jsonlib
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.models import School, User
from portal.notifications import notify

from .devin import build_task_markdown, build_task_payload
from .forms import DeveloperMetadataForm, FeedbackCommentForm
from .models import (
    DeveloperAccess, DeveloperApiToken, FeedbackAuditLog, FeedbackComment,
    FeedbackDeveloperMetadata, FeedbackSubmission,
)
from .permissions import developer_required, developer_write_required


def _filtered_submissions(request):
    qs = (FeedbackSubmission.objects
          .select_related('school', 'submitted_by', 'dev_metadata',
                          'dev_metadata__assigned_to')
          .prefetch_related(Prefetch(
              'comments',
              queryset=FeedbackComment.objects.select_related('author')
                                              .order_by('-created_at'),
              to_attr='recent_comments'))
          .annotate(comment_count=Count('comments')))

    school = request.GET.get('school')
    teacher = request.GET.get('teacher')
    category = request.GET.get('category')
    status = request.GET.get('status')
    priority = request.GET.get('priority')
    date_from = request.GET.get('from')
    date_to = request.GET.get('to')
    q = (request.GET.get('q') or '').strip()

    if school:
        qs = qs.filter(school_id=school)
    if teacher:
        qs = qs.filter(submitted_by_id=teacher)
    if category in FeedbackSubmission.Category.values:
        qs = qs.filter(category=category)
    if status in FeedbackSubmission.Status.values:
        qs = qs.filter(status=status)
    if priority in FeedbackSubmission.Priority.values:
        qs = qs.filter(dev_metadata__priority=priority)
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)
    if q:
        qs = qs.filter(
            Q(title__icontains=q) | Q(description__icontains=q) |
            Q(reference_id__icontains=q) | Q(school__name__icontains=q) |
            Q(submitted_by__username__icontains=q) |
            Q(submitted_by__first_name__icontains=q) |
            Q(submitted_by__last_name__icontains=q))
    return qs


@developer_required
def dashboard(request):
    qs = _filtered_submissions(request)
    all_qs = FeedbackSubmission.objects.all()
    stats = {
        'total': all_qs.count(),
        'new': all_qs.filter(status=FeedbackSubmission.Status.SUBMITTED).count(),
        'bugs': all_qs.filter(category=FeedbackSubmission.Category.BUG).count(),
        'features': all_qs.filter(
            category=FeedbackSubmission.Category.FEATURE).count(),
        'under_review': all_qs.filter(
            status=FeedbackSubmission.Status.UNDER_REVIEW).count(),
        'in_progress': all_qs.filter(
            status=FeedbackSubmission.Status.IN_PROGRESS).count(),
        'implemented': all_qs.filter(
            status=FeedbackSubmission.Status.IMPLEMENTED).count(),
        'critical': all_qs.filter(
            dev_metadata__priority=FeedbackSubmission.Priority.CRITICAL,
            status__in=(
                FeedbackSubmission.Status.SUBMITTED,
                FeedbackSubmission.Status.UNDER_REVIEW,
                FeedbackSubmission.Status.ACCEPTED,
                FeedbackSubmission.Status.IN_PROGRESS,
                FeedbackSubmission.Status.AWAITING_CLARIFICATION)).count(),
    }
    return render(request, 'feedback/dev/dashboard.html', {
        'submissions': qs[:500],
        'stats': stats,
        'schools': School.objects.order_by('name'),
        'teachers': User.objects.filter(
            feedback_submissions__isnull=False).distinct().order_by('username'),
        'categories': FeedbackSubmission.Category.choices,
        'statuses': FeedbackSubmission.Status.choices,
        'priorities': FeedbackSubmission.Priority.choices,
        'filters': request.GET,
    })


def _get_feedback(reference_id):
    return get_object_or_404(
        FeedbackSubmission.objects
        .select_related('school', 'submitted_by', 'dev_metadata',
                        'dev_metadata__assigned_to')
        .prefetch_related('attachments', 'attachments__uploaded_by'),
        reference_id=reference_id)


AUDITED_META_FIELDS = (
    ('priority', 'priority'), ('assigned_to', 'assigned_to'),
    ('internal_title', 'internal_title'),
    ('internal_description', 'internal_description'),
    ('developer_notes', 'developer_notes'), ('tags', 'tags'),
    ('estimated_complexity', 'estimated_complexity'),
    ('resolution_notes', 'resolution_notes'),
)


@developer_required
def detail(request, reference_id):
    feedback = _get_feedback(reference_id)
    meta, _ = FeedbackDeveloperMetadata.objects.get_or_create(
        feedback=feedback)
    developers = User.objects.filter(
        Q(is_superuser=True) |
        (Q(developer_access__isnull=False) &
         Q(developer_access__revoked_at__isnull=True))).distinct()

    if request.method == 'POST':
        caps = request.developer_caps
        if not caps['write']:
            messages.error(request, 'You have read-only developer access.')
            return redirect('feedback:dev_detail', reference_id)

        action = request.POST.get('action')
        if action == 'comment':
            form = FeedbackCommentForm(request.POST)
            if form.is_valid():
                internal = bool(
                    form.cleaned_data['is_internal']) and caps['write']
                FeedbackComment.objects.create(
                    feedback=feedback, author=request.user,
                    body=form.cleaned_data['body'], is_internal=internal)
                feedback.save(update_fields=['updated_at'])
                if not internal:
                    _notify_reporter(
                        feedback,
                        f'Developer replied on {feedback.reference_id}',
                        request.user)
                messages.success(request, 'Comment added.')
            return redirect('feedback:dev_detail', reference_id)

        if action == 'update':
            form = DeveloperMetadataForm(request.POST)
            if form.is_valid():
                data = form.cleaned_data

                new_status = data.pop('status')
                if new_status != feedback.status:
                    FeedbackAuditLog.record(
                        feedback=feedback, actor=request.user,
                        action='STATUS', field='status',
                        previous=feedback.status, new=new_status)
                    feedback.status = new_status
                    feedback.save(update_fields=['status', 'updated_at'])
                    _notify_reporter(
                        feedback,
                        f'{feedback.reference_id} is now '
                        f'{feedback.get_status_display()}',
                        request.user)

                assigned_id = data.pop('assigned_to')
                new_assignee = None
                if assigned_id:
                    new_assignee = developers.filter(pk=assigned_id).first()

                changes = []
                for field, label in AUDITED_META_FIELDS:
                    new_val = new_assignee if field == 'assigned_to' \
                        else data[field]
                    old_val = getattr(meta, field)
                    old_cmp = getattr(old_val, 'pk', old_val) \
                        if field == 'assigned_to' else old_val
                    new_cmp = getattr(new_val, 'pk', new_val) \
                        if field == 'assigned_to' else new_val
                    if old_cmp != new_cmp:
                        changes.append((field, old_cmp, new_cmp))
                        setattr(meta, field, new_val)

                meta.updated_by = request.user
                meta.save()
                for field, old, new in changes:
                    FeedbackAuditLog.record(
                        feedback=feedback, actor=request.user,
                        action='FIELD', field=field,
                        previous=old, new=new)
                if changes:
                    feedback.save(update_fields=['updated_at'])
                messages.success(request, 'Updated.')
            else:
                messages.error(request, 'Please fix the errors below.')
            return redirect('feedback:dev_detail', reference_id)

    meta_form = DeveloperMetadataForm(initial={
        'internal_title': meta.internal_title,
        'internal_description': meta.internal_description,
        'developer_notes': meta.developer_notes,
        'priority': meta.priority,
        'status': feedback.status,
        'assigned_to': meta.assigned_to_id,
        'tags': ', '.join(meta.tags or []),
        'estimated_complexity': meta.estimated_complexity,
        'resolution_notes': meta.resolution_notes,
    })
    comments = feedback.comments.select_related('author')
    audits = feedback.audit_entries.select_related('actor')[:100]
    return render(request, 'feedback/dev/detail.html', {
        'feedback': feedback, 'meta': meta, 'meta_form': meta_form,
        'comments': comments, 'audits': audits,
        'developers': developers,
        'can_write': request.developer_caps['write'],
        'devin_markdown': build_task_markdown(feedback),
    })


def _notify_reporter(feedback, title, actor):
    if not feedback.school_id:
        return  # platform-level tester — no school tenancy to notify under
    notify(feedback.school, [feedback.submitted_by], title=title,
           link=f'/feedback/my/{feedback.reference_id}/', actor=actor)


@developer_required
def devin_task(request, reference_id):
    """Download the Devin implementation brief as Markdown or JSON."""
    feedback = _get_feedback(reference_id)
    fmt = request.GET.get('format', 'md')
    if fmt == 'json':
        payload = build_task_payload(feedback)
        payload['agent_instructions'] = (
            'See AGENTS.md in the repository; inspect the codebase, reproduce '
            'the issue, implement, add tests, and report changed files.')
        body = jsonlib.dumps(payload, indent=2, ensure_ascii=False, default=str)
        resp = HttpResponse(body, content_type='application/json')
        resp['Content-Disposition'] = (
            f'attachment; filename="{feedback.reference_id}-task.json"')
        return resp
    body = build_task_markdown(feedback)
    resp = HttpResponse(body, content_type='text/markdown; charset=utf-8')
    resp['Content-Disposition'] = (
        f'attachment; filename="{feedback.reference_id}-task.md"')
    return resp


# ----------------------------------------------------------------------
# Developer access & API token management (superuser only)
# ----------------------------------------------------------------------
def _superuser_required(request):
    if not request.user.is_superuser:
        messages.error(request, 'Only platform administrators can manage this.')
        return redirect('feedback:dev_dashboard')
    return None


@developer_required
def tokens(request):
    deny = _superuser_required(request)
    if deny:
        return deny
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create':
            name = (request.POST.get('name') or '').strip()[:100]
            if not name:
                messages.error(request, 'Token name is required.')
                return redirect('feedback:dev_tokens')
            can_write = request.POST.get('can_write') == 'on'
            days = request.POST.get('expires_days', '').strip()
            expires = None
            if days.isdigit():
                expires = timezone.now() + timedelta(days=int(days))
            _, plaintext = DeveloperApiToken.issue(
                name=name, user=request.user, created_by=request.user,
                can_write=can_write, expires_at=expires)
            return render(request, 'feedback/dev/token_created.html', {
                'plaintext': plaintext})
        if action == 'revoke':
            pk = request.POST.get('token_id')
            DeveloperApiToken.objects.filter(pk=pk).update(
                revoked_at=timezone.now())
            messages.success(request, 'Token revoked.')
            return redirect('feedback:dev_tokens')
    return render(request, 'feedback/dev/tokens.html', {
        'tokens': DeveloperApiToken.objects.select_related(
            'user', 'created_by').order_by('-created_at'),
        'developers': DeveloperAccess.objects.select_related(
            'user', 'granted_by').order_by('-granted_at'),
    })


@developer_required
@require_POST
def developer_grant(request):
    deny = _superuser_required(request)
    if deny:
        return deny
    username = (request.POST.get('username') or '').strip()
    user = User.objects.filter(username=username).first()
    if not user:
        messages.error(request, f'No user named "{username}".')
        return redirect('feedback:dev_tokens')
    DeveloperAccess.objects.update_or_create(
        user=user,
        defaults={
            'can_read': True,
            'can_write': request.POST.get('can_write') == 'on',
            'granted_by': request.user,
            'revoked_at': None,
        })
    messages.success(request, f'Developer access granted to {username}.')
    return redirect('feedback:dev_tokens')


@developer_required
@require_POST
def developer_revoke(request, pk):
    deny = _superuser_required(request)
    if deny:
        return deny
    DeveloperAccess.objects.filter(pk=pk).update(revoked_at=timezone.now())
    messages.success(request, 'Developer access revoked.')
    return redirect('feedback:dev_tokens')
