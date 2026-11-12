"""Reporter-facing views: widget submission endpoint, "my feedback" pages
and the permission-checked attachment file server."""
from django.contrib import messages
from django.core.cache import cache
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST



from .forms import (
    FeedbackCommentForm, FeedbackSubmissionForm,
    MAX_ATTACHMENTS_PER_SUBMISSION, validate_attachment, validate_screenshot,
)
from .models import (
    FeedbackAttachment, FeedbackAuditLog, FeedbackComment, FeedbackSubmission,
)
from .permissions import is_developer, tester_required

SUBMIT_RATE_LIMIT = 30  # submissions per hour per account


def _rate_limited(user) -> bool:
    key = f'feedback:submit:{user.pk}'
    count = cache.get(key, 0)
    if count >= SUBMIT_RATE_LIMIT:
        return True
    cache.set(key, count + 1, 3600)
    return False


@require_POST
@tester_required
def submit(request):
    """Widget POST endpoint (multipart). Returns JSON."""
    if _rate_limited(request.user):
        return JsonResponse(
            {'error': 'Too many submissions — please try again later.'},
            status=429)

    form = FeedbackSubmissionForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'error': 'Invalid submission.',
                             'fields': form.errors}, status=400)

    data = form.cleaned_data
    files = request.FILES.getlist('attachments')
    if len(files) > MAX_ATTACHMENTS_PER_SUBMISSION:
        return JsonResponse(
            {'error': f'At most {MAX_ATTACHMENTS_PER_SUBMISSION} attachments '
                      'per submission.'}, status=400)

    screenshot = request.FILES.get('screenshot')
    if screenshot:
        try:
            validate_screenshot(screenshot)
        except Exception as exc:
            return JsonResponse({'error': str(exc)}, status=400)
    for f in files:
        try:
            validate_attachment(f)
        except Exception as exc:
            return JsonResponse(
                {'error': f'{f.name}: {exc.messages[0] if hasattr(exc, "messages") else exc}'},
                status=400)

    feedback = FeedbackSubmission.objects.create(
        school=request.user.school,
        submitted_by=request.user,
        screenshot=screenshot,
        **{k: data[k] for k in (
            'category', 'title', 'description', 'suggested_priority',
            'page_url', 'page_title', 'element_type', 'element_text',
            'element_selector', 'element_identifier', 'element_metadata',
            'client_metadata')},
    )
    for f in files:
        FeedbackAttachment.objects.create(
            feedback=feedback, file=f,
            original_filename=(f.name or 'file')[:255],
            content_type=getattr(f, 'content_type', '') or '',
            size=f.size, uploaded_by=request.user)

    FeedbackAuditLog.record(
        feedback=feedback, actor=request.user, action='SUBMITTED',
        new=feedback.title)
    return JsonResponse({
        'ok': True,
        'reference_id': feedback.reference_id,
        'url': f'/feedback/my/{feedback.reference_id}/',
    })


@tester_required
def my_list(request):
    qs = (FeedbackSubmission.objects
          .filter(submitted_by=request.user)
          .select_related('dev_metadata')
          .prefetch_related('attachments'))
    status = request.GET.get('status', '')
    if status in FeedbackSubmission.Status.values:
        qs = qs.filter(status=status)
    return render(request, 'feedback/my_list.html', {
        'submissions': qs,
        'statuses': FeedbackSubmission.Status.choices,
        'active_status': status,
    })


@tester_required
def my_detail(request, reference_id):
    feedback = get_object_or_404(
        FeedbackSubmission.objects
        .select_related('dev_metadata', 'dev_metadata__assigned_to')
        .prefetch_related('attachments'),
        reference_id=reference_id, submitted_by=request.user)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'comment':
            form = FeedbackCommentForm(request.POST)
            if form.is_valid():
                FeedbackComment.objects.create(
                    feedback=feedback, author=request.user,
                    body=form.cleaned_data['body'], is_internal=False)
                feedback.save(update_fields=['updated_at'])
                messages.success(request, 'Comment added.')
                return redirect('feedback:my_detail', reference_id)
        elif action == 'attach':
            files = request.FILES.getlist('attachments')
            if not files:
                messages.error(request, 'Choose at least one file.')
            elif feedback.attachments.count() + len(files) > \
                    MAX_ATTACHMENTS_PER_SUBMISSION * 2:
                messages.error(request, 'Attachment limit reached.')
            else:
                ok = True
                for f in files:
                    try:
                        validate_attachment(f)
                    except Exception as exc:
                        msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
                        messages.error(request, f'{f.name}: {msg}')
                        ok = False
                if ok:
                    for f in files:
                        FeedbackAttachment.objects.create(
                            feedback=feedback, file=f,
                            original_filename=(f.name or 'file')[:255],
                            content_type=getattr(f, 'content_type', '') or '',
                            size=f.size, uploaded_by=request.user)
                    feedback.save(update_fields=['updated_at'])
                    messages.success(request, 'Files uploaded.')
                return redirect('feedback:my_detail', reference_id)

    comments = feedback.comments.filter(is_internal=False).select_related('author')
    return render(request, 'feedback/my_detail.html', {
        'feedback': feedback,
        'comments': comments,
        'comment_form': FeedbackCommentForm(),
    })


def attachment_file(request, pk):
    """Permission-checked attachment/screenshot download.

    Reporters may fetch files on their own submissions; developers may fetch
    anything. Files carry random names, but this view is the documented access
    path and enforces ownership regardless of static-media exposure."""
    attachment = get_object_or_404(
        FeedbackAttachment.objects.select_related('feedback'), pk=pk)
    user = request.user
    allowed = user.is_authenticated and (
        attachment.feedback.submitted_by_id == user.id or is_developer(user))
    if not allowed:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden('Not allowed.')
    return FileResponse(
        attachment.file.open('rb'),
        content_type=attachment.content_type or 'application/octet-stream',
        as_attachment=True, filename=attachment.original_filename)


def screenshot_file(request, reference_id):
    feedback = get_object_or_404(FeedbackSubmission, reference_id=reference_id)
    user = request.user
    allowed = user.is_authenticated and (
        feedback.submitted_by_id == user.id or is_developer(user))
    if not allowed or not feedback.screenshot:
        from django.http import HttpResponseForbidden, Http404
        if not feedback.screenshot:
            raise Http404
        return HttpResponseForbidden('Not allowed.')
    return FileResponse(feedback.screenshot.open('rb'))
