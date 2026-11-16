"""Developer JSON API — /api/developer/feedback/.

Authentication: ``Authorization: Bearer fbk_...`` (DeveloperApiToken) for all
access; a session-authenticated developer may additionally perform GET reads.
Writes via Bearer require the token's can_write scope. CSRF-exempt because
bearer-token clients are not browser sessions; session-authenticated calls
are limited to safe methods.
"""
import json
from datetime import datetime

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from portal.models import User

from .devin import build_task_markdown, build_task_payload
from .models import (
    FeedbackAuditLog, FeedbackComment, FeedbackDeveloperMetadata,
    FeedbackSubmission,
)
from .permissions import api_credentials

PAGE_SIZE = 50


def _unauthorized():
    return JsonResponse(
        {'error': 'Valid developer credentials required.'}, status=401)


def _auth(request, write=False):
    creds = api_credentials(request)
    if not creds:
        return None, _unauthorized()
    user, can_write, via = creds
    if write and not can_write:
        return None, JsonResponse(
            {'error': 'This credential has read-only scope.'}, status=403)
    request.api_user = user
    request.api_via = via
    return user, None


def _submission_summary(fb):
    meta = getattr(fb, 'dev_metadata', None)
    return {
        'reference_id': fb.reference_id,
        'school': fb.school.name if fb.school else None,
        'school_code': fb.school.code if fb.school else None,
        'teacher': fb.submitted_by.username,
        'title': fb.title,
        'category': fb.category,
        'status': fb.status,
        'suggested_priority': fb.suggested_priority,
        'priority': meta.priority if meta else None,
        'assigned_to': (
            meta.assigned_to.username if meta and meta.assigned_to else None),
        'created_at': fb.created_at.isoformat(),
        'updated_at': fb.updated_at.isoformat(),
    }


def _submission_detail(fb):
    data = _submission_summary(fb)
    meta = getattr(fb, 'dev_metadata', None)
    data.update({
        'description': fb.description,
        'page_url': fb.page_url,
        'page_title': fb.page_title,
        'element_type': fb.element_type,
        'element_text': fb.element_text,
        'element_selector': fb.element_selector,
        'element_identifier': fb.element_identifier,
        'element_metadata': fb.element_metadata,
        'client_metadata': fb.client_metadata,
        'has_screenshot': bool(fb.screenshot),
        'attachments': [
            {
                'id': a.id, 'filename': a.original_filename,
                'content_type': a.content_type, 'size': a.size,
                'uploaded_by': a.uploaded_by.username if a.uploaded_by else None,
                'uploaded_at': a.uploaded_at.isoformat(),
                'download_url': f'/feedback/file/{a.id}/',
            } for a in fb.attachments.all()],
        'developer_metadata': {
            'internal_title': meta.internal_title,
            'internal_description': meta.internal_description,
            'developer_notes': meta.developer_notes,
            'priority': meta.priority,
            'assigned_to': (
                meta.assigned_to.username if meta.assigned_to else None),
            'tags': meta.tags,
            'estimated_complexity': meta.estimated_complexity,
            'resolution_notes': meta.resolution_notes,
        } if meta else None,
        'comments': [
            {
                'id': c.id,
                'author': c.author.username if c.author else None,
                'body': c.body,
                'is_internal': c.is_internal,
                'created_at': c.created_at.isoformat(),
            } for c in fb.comments.select_related('author')],
        'audit': [
            {
                'action': a.action, 'field': a.field,
                'previous': a.previous_value, 'new': a.new_value,
                'actor': a.actor.username if a.actor else None,
                'at': a.created_at.isoformat(),
            } for a in fb.audit_entries.select_related('actor')[:200]],
    })
    return data


def _apply_filters(request, qs):
    params = request.GET
    if params.get('school'):
        qs = qs.filter(school_id=params['school'])
    if params.get('school_code'):
        qs = qs.filter(school__code=params['school_code'])
    if params.get('teacher'):
        qs = qs.filter(submitted_by__username=params['teacher'])
    if params.get('category'):
        qs = qs.filter(category=params['category'])
    if params.get('status'):
        qs = qs.filter(status=params['status'])
    if params.get('priority'):
        qs = qs.filter(dev_metadata__priority=params['priority'])
    for key, lookup in (('from', 'created_at__date__gte'),
                        ('to', 'created_at__date__lte')):
        val = params.get(key)
        if val:
            try:
                qs = qs.filter(**{lookup: datetime.strptime(val, '%Y-%m-%d').date()})
            except ValueError:
                pass
    q = (params.get('q') or '').strip()
    if q:
        qs = qs.filter(
            Q(title__icontains=q) | Q(description__icontains=q) |
            Q(reference_id__icontains=q) | Q(school__name__icontains=q) |
            Q(submitted_by__username__icontains=q))
    return qs


@csrf_exempt
@require_http_methods(['GET'])
def feedback_list(request):
    _, err = _auth(request)
    if err:
        return err
    qs = _apply_filters(
        request,
        FeedbackSubmission.objects.select_related(
            'school', 'submitted_by', 'dev_metadata',
            'dev_metadata__assigned_to'))
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page', 1))
    return JsonResponse({
        'count': page.paginator.count,
        'pages': page.paginator.num_pages,
        'page': page.number,
        'results': [_submission_summary(fb) for fb in page.object_list],
    })


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def feedback_detail(request, reference_id):
    write = request.method == 'PATCH'
    user, err = _auth(request, write=write)
    if err:
        return err
    try:
        fb = (FeedbackSubmission.objects
              .select_related('school', 'submitted_by', 'dev_metadata',
                              'dev_metadata__assigned_to')
              .prefetch_related('attachments')
              .get(reference_id=reference_id))
    except FeedbackSubmission.DoesNotExist:
        return JsonResponse({'error': 'Not found.'}, status=404)

    if request.method == 'GET':
        return JsonResponse(_submission_detail(fb))

    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)

    meta, _ = FeedbackDeveloperMetadata.objects.get_or_create(feedback=fb)
    editable = {
        'internal_title': ('meta', 'internal_title'),
        'internal_description': ('meta', 'internal_description'),
        'developer_notes': ('meta', 'developer_notes'),
        'resolution_notes': ('meta', 'resolution_notes'),
        'estimated_complexity': ('meta', 'estimated_complexity'),
        'priority': ('meta', 'priority'),
        'tags': ('meta', 'tags'),
        'assigned_to': ('meta', 'assigned_to'),
        'status': ('feedback', 'status'),
    }
    changed = []
    for key, (target, field) in editable.items():
        if key not in payload:
            continue
        value = payload[key]
        if key == 'assigned_to':
            if value in (None, ''):
                value = None
            else:
                dev = User.objects.filter(
                    Q(username=value) |
                    Q(pk=value if isinstance(value, int) else -1)).first()
                if not dev:
                    return JsonResponse(
                        {'error': f'Unknown developer "{value}".'}, status=400)
                value = dev
        if key == 'status' and value not in FeedbackSubmission.Status.values:
            return JsonResponse({'error': 'Invalid status.'}, status=400)
        if key == 'priority' and \
                value not in FeedbackSubmission.Priority.values:
            return JsonResponse({'error': 'Invalid priority.'}, status=400)
        if key == 'tags' and not isinstance(value, list):
            return JsonResponse({'error': 'tags must be a list.'}, status=400)

        obj = meta if target == 'meta' else fb
        old = getattr(obj, field)
        old_cmp = getattr(old, 'pk', old) if field == 'assigned_to' else old
        new_cmp = getattr(value, 'pk', value) if field == 'assigned_to' else value
        if old_cmp != new_cmp:
            setattr(obj, field, value)
            changed.append((field, old_cmp, new_cmp))

    if changed:
        meta.updated_by = user
        meta.save()
        fb.save(update_fields=['status', 'updated_at']
                if any(f == 'status' for f, _, _ in changed)
                else ['updated_at'])
        for field, old, new in changed:
            FeedbackAuditLog.record(
                feedback=fb, actor=user, action='API_FIELD', field=field,
                previous=old, new=new)
    return JsonResponse(_submission_detail(
        FeedbackSubmission.objects.select_related(
            'school', 'submitted_by', 'dev_metadata',
            'dev_metadata__assigned_to').get(pk=fb.pk)))


@csrf_exempt
@require_http_methods(['POST'])
def feedback_comment(request, reference_id):
    user, err = _auth(request, write=True)
    if err:
        return err
    try:
        fb = FeedbackSubmission.objects.get(reference_id=reference_id)
    except FeedbackSubmission.DoesNotExist:
        return JsonResponse({'error': 'Not found.'}, status=404)
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)
    body = (payload.get('body') or '').strip()
    if not body:
        return JsonResponse({'error': 'body is required.'}, status=400)
    comment = FeedbackComment.objects.create(
        feedback=fb, author=user, body=body[:5000],
        is_internal=bool(payload.get('is_internal', True)))
    fb.save(update_fields=['updated_at'])
    FeedbackAuditLog.record(
        feedback=fb, actor=user, action='API_COMMENT',
        new='internal' if comment.is_internal else 'public')
    return JsonResponse({'ok': True, 'comment_id': comment.pk}, status=201)


@csrf_exempt
@require_http_methods(['GET'])
def feedback_export(request):
    """Export filtered submissions as a JSON bundle (``?format=markdown``
    returns one concatenated markdown document of Devin task briefs)."""
    _, err = _auth(request)
    if err:
        return err
    qs = _apply_filters(
        request,
        FeedbackSubmission.objects.select_related(
            'school', 'submitted_by', 'dev_metadata',
            'dev_metadata__assigned_to').prefetch_related(
            'attachments', 'comments'))[:200]
    if request.GET.get('format') == 'markdown':
        doc = '\n\n---\n\n'.join(build_task_markdown(fb) for fb in qs)
        return JsonResponse({'format': 'markdown', 'count': len(qs),
                             'document': doc})
    return JsonResponse({
        'count': len(qs),
        'results': [_submission_detail(fb) for fb in qs],
    })


@csrf_exempt
@require_http_methods(['GET'])
def feedback_task(request, reference_id):
    """Devin task brief for one submission (?format=json for the payload)."""
    _, err = _auth(request)
    if err:
        return err
    try:
        fb = FeedbackSubmission.objects.get(reference_id=reference_id)
    except FeedbackSubmission.DoesNotExist:
        return JsonResponse({'error': 'Not found.'}, status=404)
    if request.GET.get('format') == 'json':
        return JsonResponse(build_task_payload(fb))
    return JsonResponse({'reference_id': reference_id,
                         'markdown': build_task_markdown(fb)})
