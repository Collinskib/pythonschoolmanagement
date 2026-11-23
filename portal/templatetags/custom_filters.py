import re

from django import template
from django.contrib.staticfiles.storage import staticfiles_storage
import json

register = template.Library()

@register.filter
def get_item(dictionary, key):
    if not isinstance(dictionary, dict):
        return None
    return dictionary.get(key)

@register.filter
def dict_get(dictionary, key):
    if not isinstance(dictionary, dict):
        return None
    if key is None:
        return None

    # 1. Try key as-is
    value = dictionary.get(key)
    if value is not None:
        return value

    # 2. Try the key as string (covers string keys like "weight_5" when key is int)
    value = dictionary.get(str(key))
    if value is not None:
        return value
        
    # 3. Only attempt int conversion if the key looks numeric
    try:
        return dictionary.get(int(key))
    except (ValueError, TypeError):
        return None

@register.filter
def parse_json_compulsory(json_str):
    """Parse compulsory_subjects from pathway description JSON"""
    if not json_str:
        return []
    try:
        data = json.loads(json_str)
        return data.get('compulsory_subjects', [])
    except (json.JSONDecodeError, TypeError):
        return []

@register.filter
def dict_get_index(lst, index):
    try:
        return lst[int(index)]
    except (IndexError, ValueError, TypeError):
        return "-"

@register.filter
def split(value, arg):
    return value.split(arg)

@register.filter
def sum_balance(fees):
    if not fees:
        return 0
    return sum(fee.balance for fee in fees)

@register.filter
def get_stream_name(grades, stream_id):
    if not grades or not stream_id:
        return "N/A"
    for g in grades:
        for s in g.streams.all():
            if str(s.id) == str(stream_id):
                return s.name
    return "Unknown"

@register.filter
def get_subject_name(subjects, subject_id):
    if not subjects or not subject_id:
        return "N/A"
    for s in subjects:
        if str(s.id) == str(subject_id):
            return s.name
    return "Unknown"

@register.filter
def get_subject_scores(rankings, subject_id):
    """Extracts all scores for a specific subject from the rankings list."""
    if not rankings:
        return []
    scores = []
    for r in rankings:
        score = r.get('subject_results', {}).get(subject_id)
        if score is not None and score != "-":
            try:
                scores.append(float(score))
            except (ValueError, TypeError):
                continue
    return scores

@register.filter
def count_in_range(scores, range_str):
    """
    Counts how many scores fall within a specific range.
    Usage: {{ scores|count_in_range:"0,39" }}
    """
    if not scores or not range_str:
        return 0
    try:
        parts = range_str.split(',')
        min_val = float(parts[0])
        max_val = float(parts[1])
        return sum(1 for s in scores if min_val <= s <= max_val)
    except (ValueError, IndexError, TypeError):
        return 0


@register.filter
def resolve_static_images(content):
    """
    Rewrite /static/... and static/... image src paths in blog content to the
    versioned URLs managed by Django's staticfiles storage. This makes images
    work correctly with Whitenoise/ManifestStaticFilesStorage while keeping the
    raw post content clean.
    """
    if not content:
        return content

    def _replace(match):
        raw = match.group(1)
        # Normalize to a path relative to the static directory
        name = raw.lstrip("/")
        if name.startswith("static/"):
            name = name[7:]
        try:
            url = staticfiles_storage.url(name)
        except (ValueError, FileNotFoundError):
            return match.group(0)
        return f'src="{url}"'

    return re.sub(r'src=["\']((?:/?static/)[^"\']+)["\']', _replace, content)



@register.filter
def first_image_src(content):
    """Return the URL of the first <img> inside stored HTML content, resolving
    /static/... paths through staticfiles storage. None when no image exists."""
    if not content:
        return None
    match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', content)
    if not match:
        return None
    raw = match.group(1)
    if raw.startswith(("http://", "https://")):
        return raw
    name = raw.lstrip("/")
    if not name.startswith("static/"):
        return raw
    try:
        return staticfiles_storage.url(name[7:])
    except (ValueError, FileNotFoundError):
        return raw


@register.filter
def is_class_teacher_of(teacher, student):
    """True if the teacher is the class teacher responsible for this student.

    Handles grade-level assignments (grades without streams) where
    assigned_stream is NULL — a plain `assigned_stream_id == student.stream_id`
    comparison would wrongly match every stream-less student (None == None).
    """
    if not teacher or not getattr(teacher, 'is_class_teacher', False):
        return False
    if getattr(student, 'stream_id', None):
        return teacher.assigned_stream_id == student.stream_id
    return (
        teacher.assigned_stream_id is None
        and teacher.assigned_grade_id is not None
        and teacher.assigned_grade_id == getattr(student, 'grade_id', None)
    )


@register.filter
def qhtml(value):
    """Render stored rich text safely: plain text is escaped, HTML is
    allowlist-sanitized then marked safe."""
    from django.utils.html import conditional_escape
    from django.utils.safestring import mark_safe
    from portal.richtext import looks_like_html, sanitize_html
    text = str(value or '')
    if not looks_like_html(text):
        return mark_safe(conditional_escape(text).replace('\n', '<br>'))
    return mark_safe(sanitize_html(text))


@register.filter
def kes(value):
    """Format a number as a Kenyan-shilling amount: 1265580 -> '1,265,580.00'"""
    try:
        return f"{float(value):,.2f}"
    except (ValueError, TypeError):
        return "0.00"


@register.filter
def avatar_hue(value):
    """Stable 0-359 hue for a person's avatar tint, derived from their name."""
    text = str(value or '').strip()
    if not text:
        return 210
    return sum(ord(c) for c in text) * 47 % 360


@register.simple_tag
def pending_schools_count():
    """Number of schools waiting for admin approval (used in the admin index)."""
    from portal.models import School
    return School.objects.filter(approval_status=School.ApprovalStatus.PENDING).count()


@register.filter
def dict_get(value, key):
    """dict[key] lookup that tolerates missing keys / non-dicts."""
    try:
        return value.get(int(key)) if hasattr(value, 'get') else None
    except (ValueError, TypeError):
        return value.get(key) if hasattr(value, 'get') else None


@register.filter
def teacher_id_list(paper):
    return [pt.teacher_id for pt in paper.paper_teachers.all()]


@register.filter
def mul(value, arg):
    try:
        return int(value) * int(arg)
    except (TypeError, ValueError):
        return 0


@register.filter
def first_word(value):
    return str(value or '').strip().split()[0] if str(value or '').strip() else ''


@register.filter
def public_email(school):
    """School contact email for document letterheads ('' when unset/invalid)."""
    from portal.progress_pdf import _public_email
    return _public_email(getattr(school, 'contact_email', '') or '')


CBE_CALCULATOR_CTA_SLUGS = {
    'the-cbe-grading-system-in-kenya-how-ee1-to-be2-points-really-work',
    'kpsea-and-kjsea-reports-how-your-school-should-manage-downloads-printing-and-issue-to-parents',
    'what-is-a-cbe-analyzer-how-kenyan-schools-turn-marks-into-reports',
}

# Posts whose CTA should promote the exam analyzer instead of the calculator.
CBE_ANALYZER_CTA_SLUGS = {
    'what-is-a-cbe-analyzer-how-kenyan-schools-turn-marks-into-reports',
}

# Anchor headings inside article HTML, in priority order: the mid-article CTA
# lands right after the calculation-methodology section.
_CBE_CTA_ANCHORS = (
    '<h2>A worked example',
    '<h2>Common mistakes',
    '<h2>Frequently asked questions',
    '<h2>FAQ',
)


@register.filter
def cbe_cta_partial(slug):
    """Return the blog CTA partial that best matches this post's search intent."""
    if slug in CBE_ANALYZER_CTA_SLUGS:
        return 'portal/blog/partials/cbe_analyzer_cta.html'
    return 'portal/blog/partials/cbe_calculator_cta.html'


@register.filter
def inject_cbe_cta(content, slug):
    """Insert the calculator CTA card into a CBE article's body, right after
    the section that explains the calculation methodology. No-ops on other
    posts or if none of the expected headings exist."""
    if slug not in CBE_CALCULATOR_CTA_SLUGS or not content:
        return content
    from django.template.loader import render_to_string
    card = render_to_string(cbe_cta_partial(slug), {'variant': 'inline'})
    for anchor in _CBE_CTA_ANCHORS:
        idx = content.find(anchor)
        if idx != -1:
            return content[:idx] + card + '\n' + content[idx:]
    return content + card
