"""Validation for teacher submissions and developer edits."""
import json
import os

from django import forms
from django.core.exceptions import ValidationError

from .models import FeedbackSubmission

MAX_ATTACHMENT_SIZE = 15 * 1024 * 1024          # 15 MB per file
MAX_ATTACHMENTS_PER_SUBMISSION = 5
ALLOWED_EXTENSIONS = {
    '.png', '.jpg', '.jpeg', '.webp', '.gif',          # images / screenshots
    '.pdf', '.txt', '.csv', '.md', '.log',             # documents
    '.mp4', '.webm', '.mov',                           # short recordings
}


def validate_attachment(upload):
    name = getattr(upload, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(f'File type "{ext or "unknown"}" is not allowed.')
    if upload.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Each attachment must be 15 MB or smaller.')
    return upload


def validate_screenshot(upload):
    name = getattr(upload, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in {'.png', '.jpg', '.jpeg', '.webp'}:
        raise ValidationError('Screenshot must be an image.')
    if upload.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Screenshot must be 15 MB or smaller.')
    return upload


def _coerced_json(value):
    """Normalize parsed JSON to what the column's json_valid() CHECK accepts.

    Python's json.loads is more permissive than MySQL/SQLite: NaN/Infinity
    tokens and lone-surrogate escapes (left behind when JS .slice() splits
    an astral character in captured element text) pass the form but fail
    the CHECK constraint at INSERT → IntegrityError → 500. Re-serialize
    strictly and degrade to {} rather than letting the insert explode.
    """
    if not value:
        return {}
    try:
        dumped = json.dumps(value, ensure_ascii=False)
        dumped = dumped.encode('utf-8', 'replace').decode('utf-8')
        value = json.loads(dumped, parse_constant=lambda _c: None)
    except (TypeError, ValueError):
        return {}
    return value if value is not None else {}


class FeedbackSubmissionForm(forms.Form):
    """Server-side validation for the widget POST (multipart)."""

    category = forms.ChoiceField(choices=FeedbackSubmission.Category.choices)
    title = forms.CharField(max_length=200)
    description = forms.CharField(max_length=10000)
    suggested_priority = forms.ChoiceField(
        choices=FeedbackSubmission.Priority.choices, required=False)

    def clean_suggested_priority(self):
        return (self.cleaned_data['suggested_priority']
                or FeedbackSubmission.Priority.NORMAL)
    page_url = forms.CharField(max_length=500, required=False)
    page_title = forms.CharField(max_length=255, required=False)
    element_type = forms.CharField(max_length=50, required=False)
    element_text = forms.CharField(max_length=300, required=False)
    element_selector = forms.CharField(required=False)
    element_identifier = forms.CharField(max_length=200, required=False)
    element_metadata = forms.JSONField(required=False)
    client_metadata = forms.JSONField(required=False)

    def clean_page_url(self):
        url = self.cleaned_data['page_url']
        # Only same-origin relative paths or http(s) URLs are meaningful here.
        if url and not (url.startswith('/') or url.startswith('http')):
            return ''
        return url

    def clean_element_selector(self):
        return (self.cleaned_data['element_selector'] or '')[:4000]

    def clean_element_metadata(self):
        return _coerced_json(self.cleaned_data['element_metadata'])

    def clean_client_metadata(self):
        return _coerced_json(self.cleaned_data['client_metadata'])


class FeedbackCommentForm(forms.Form):
    body = forms.CharField(max_length=5000)
    is_internal = forms.BooleanField(required=False)


class DeveloperMetadataForm(forms.Form):
    internal_title = forms.CharField(max_length=200, required=False)
    internal_description = forms.CharField(required=False)
    developer_notes = forms.CharField(required=False)
    priority = forms.ChoiceField(choices=FeedbackSubmission.Priority.choices)
    status = forms.ChoiceField(choices=FeedbackSubmission.Status.choices)
    assigned_to = forms.IntegerField(required=False)
    tags = forms.CharField(
        required=False,
        help_text='Comma-separated, e.g. timetable, mobile, v2')
    estimated_complexity = forms.ChoiceField(
        choices=[('TRIVIAL', 'Trivial'), ('SMALL', 'Small'),
                 ('MEDIUM', 'Medium'), ('LARGE', 'Large'),
                 ('UNKNOWN', 'Unknown')])
    resolution_notes = forms.CharField(required=False)

    def clean_tags(self):
        raw = self.cleaned_data['tags'] or ''
        return [t.strip()[:40] for t in raw.split(',') if t.strip()][:20]
