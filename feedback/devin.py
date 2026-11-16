"""Devin-ready implementation brief generation.

Turns a FeedbackSubmission (plus its developer metadata) into a structured
task document an AI agent or developer can consume. Export formats: Markdown
and JSON. Generating a brief never changes the submission's status — marking
something IMPLEMENTED is a deliberate developer action.
"""
from django.utils import timezone

AGENT_INSTRUCTIONS = """\
## Agent instructions

You are implementing a change inside the existing MwalimuEase codebase — a
multi-tenant Django application. Do NOT treat this as a standalone task:

1. Inspect the repository structure and read AGENTS.md first.
2. Locate the relevant page, view, template and component for the reported
   URL and element described below.
3. Understand the current implementation and the multi-tenancy conventions
   (SchoolOwnedModel, request.user.school scoping, portal.views decorators).
4. Reproduce the reported issue where applicable before changing anything.
5. Propose an appropriate solution that follows existing patterns.
6. Implement the modification with minimal, focused changes.
7. Add or update automated tests covering the change.
8. Run the relevant test suites and verify existing functionality is not
   broken (test command is in AGENTS.md).
9. Report the files changed and exactly what was modified.
"""


def build_task_payload(feedback) -> dict:
    meta = getattr(feedback, 'dev_metadata', None)
    comments_public = feedback.comments.filter(is_internal=False)
    comments_internal = feedback.comments.filter(is_internal=True)
    return {
        'reference_id': feedback.reference_id,
        'generated_at': timezone.now().isoformat(),
        'school': {'name': feedback.school.name, 'code': feedback.school.code}
                  if feedback.school else None,
        'reporter': {
            'username': feedback.submitted_by.username,
            'name': feedback.submitted_by.get_full_name(),
            'role': feedback.submitted_by.role,
        },
        'category': feedback.get_category_display(),
        'suggested_priority': feedback.get_suggested_priority_display(),
        'teacher': {
            'title': feedback.title,
            'description': feedback.description,
        },
        'context': {
            'page_url': feedback.page_url,
            'page_title': feedback.page_title,
            'element_type': feedback.element_type,
            'element_text': feedback.element_text,
            'element_identifier': feedback.element_identifier,
            'element_selector': feedback.element_selector,
            'element_metadata': feedback.element_metadata,
            'client_metadata': feedback.client_metadata,
            'has_screenshot': bool(feedback.screenshot),
            'attachments': [
                {
                    'filename': a.original_filename,
                    'content_type': a.content_type,
                    'size': a.size,
                } for a in feedback.attachments.all()
            ],
        },
        'developer': {
            'internal_title': meta.internal_title if meta else '',
            'internal_description': meta.internal_description if meta else '',
            'developer_notes': meta.developer_notes if meta else '',
            'priority': meta.get_priority_display() if meta else '',
            'assigned_to': (
                meta.assigned_to.username if meta and meta.assigned_to else ''),
            'tags': meta.tags if meta else [],
            'estimated_complexity': (
                meta.get_estimated_complexity_display() if meta else ''),
            'resolution_notes': meta.resolution_notes if meta else '',
        },
        'status': feedback.get_status_display(),
        'submitted_at': feedback.created_at.isoformat(),
        'public_comments': [
            {
                'author': c.author.username if c.author else 'system',
                'body': c.body, 'at': c.created_at.isoformat(),
            } for c in comments_public
        ],
        'internal_comments': [
            {
                'author': c.author.username if c.author else 'system',
                'body': c.body, 'at': c.created_at.isoformat(),
            } for c in comments_internal
        ],
    }


def build_task_markdown(feedback) -> str:
    p = build_task_payload(feedback)
    dev = p['developer']
    ctx = p['context']

    lines = [
        f"# Devin Task — {p['reference_id']}: {dev['internal_title'] or p['teacher']['title']}",
        '',
        f"> Generated {p['generated_at']} from MwalimuEase feedback "
        f"{p['reference_id']} ({p['school']['name']}).",
        '',
        AGENT_INSTRUCTIONS,
        '## Request summary',
        '',
        f"- **Reference:** {p['reference_id']}",
        f"- **Category:** {p['category']}",
        f"- **Status:** {p['status']}",
        f"- **Priority (developer):** {dev['priority'] or 'not set'}",
        f"- **Priority (teacher suggested):** {p['suggested_priority']}",
        f"- **Estimated complexity:** {dev['estimated_complexity'] or 'unknown'}",
        f"- **Assigned to:** {dev['assigned_to'] or 'unassigned'}",
        f"- **Tags:** {', '.join(dev['tags']) if dev['tags'] else '—'}",
        '',
        '## Original teacher report',
        '',
        f"**{p['teacher']['title']}**",
        '',
        p['teacher']['description'],
        '',
        '## Where it happens',
        '',
        f"- **Page URL:** `{ctx['page_url'] or '—'}`",
        f"- **Page title:** {ctx['page_title'] or '—'}",
        f"- **Element type:** `{ctx['element_type'] or '—'}`",
        f"- **Element text:** {ctx['element_text'] or '—'}",
        f"- **Stable identifier:** `{ctx['element_identifier'] or '—'}`",
        f"- **CSS selector:** `{ctx['element_selector'] or '—'}`",
    ]
    if ctx['element_metadata']:
        lines += ['', '**Captured element metadata:**', '',
                  '```json', _json(ctx['element_metadata']), '```']
    if ctx['client_metadata']:
        lines += ['', '**Client environment:**', '',
                  '```json', _json(ctx['client_metadata']), '```']

    lines += ['', '## Attachments', '']
    if ctx['has_screenshot']:
        lines.append('- Auto-captured element screenshot (see feedback record)')
    for a in ctx['attachments']:
        lines.append(f"- {a['filename']} ({a['content_type']}, {a['size']} bytes)")
    if not ctx['attachments'] and not ctx['has_screenshot']:
        lines.append('- None')

    if dev['internal_description'] or dev['developer_notes']:
        lines += ['', '## Developer notes', '']
        if dev['internal_description']:
            lines += [dev['internal_description'], '']
        if dev['developer_notes']:
            lines += [dev['developer_notes'], '']

    if p['internal_comments']:
        lines += ['', '## Internal discussion', '']
        for c in p['internal_comments']:
            lines.append(f"- **{c['author']}** ({c['at']}): {c['body']}")
    if p['public_comments']:
        lines += ['', '## Reporter discussion', '']
        for c in p['public_comments']:
            lines.append(f"- **{c['author']}** ({c['at']}): {c['body']}")

    lines += [
        '',
        '## Acceptance criteria',
        '',
        '- [ ] The reported behaviour/request is addressed on the page '
        f"`{ctx['page_url'] or '(general)'}`",
        '- [ ] Multi-tenant scoping is preserved (no cross-school data leaks)',
        '- [ ] New/changed behaviour is covered by automated tests',
        '- [ ] `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings '
        'venv/bin/python manage.py test` passes for touched apps',
        '- [ ] No existing functionality is broken',
        '',
        f"_Devin task for {p['reference_id']} — verify in the developer "
        'dashboard before marking Implemented._',
    ]
    return '\n'.join(lines)


def _json(obj) -> str:
    import json
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str)
