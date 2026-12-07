"""Rights-safe image handling for editorial blog content.

Some older posts embedded third-party photos of people/children directly in
their HTML. Those exact image URLs are blocklisted here and rewritten to a
locally generated generic illustration whenever a post is saved, as well as by
the one-off data migration that cleans already-published posts.
"""
import re

GENERIC_BLOG_IMAGE_SRC = '/static/blog/generic-education.png'
GENERIC_BLOG_IMAGE_ALT = (
    'Illustration of school books, a notebook and learning materials'
)

# Exact rights-risk assets reported in FB-2026-00161/00162. Match stable path
# fragments rather than hosts so Wikimedia thumb/original variants are covered.
BLOCKED_IMAGE_TOKENS = (
    'Girls_using_a_computer_in_Kenya',
    'Class_at_school.jpg',
)

_BLOCKED_RE = re.compile(
    r'<img\b[^>]*(?:' + '|'.join(
        re.escape(token) for token in BLOCKED_IMAGE_TOKENS
    ) + r')[^>]*>',
    re.IGNORECASE,
)


def _set_attr(tag, attr, value):
    """Set one HTML attribute inside a single tag, preserving its quote style."""
    pattern = re.compile(
        rf'({attr}\s*=\s*)(["\'])(.*?)(\2)', re.IGNORECASE | re.DOTALL)
    if pattern.search(tag):
        return pattern.sub(
            lambda m: f'{m.group(1)}{m.group(2)}{value}{m.group(2)}',
            tag, count=1)
    return tag.replace('<img', f'<img {attr}="{value}"', 1)


def sanitize_blog_images(content):
    """Replace blocklisted third-party people photos in stored blog HTML.

    Only the flagged image tags are touched; all other external or local image
    embeds are left exactly as authored. The alt text is rewritten with the
    image because leaving the old people-specific alt text would be an
    accessibility mismatch after the substitution.
    """
    if not content:
        return content
    lowered = content.lower()
    if not any(token.lower() in lowered for token in BLOCKED_IMAGE_TOKENS):
        return content

    def _replace(match):
        tag = match.group(0)
        tag = _set_attr(tag, 'src', GENERIC_BLOG_IMAGE_SRC)
        tag = _set_attr(tag, 'alt', GENERIC_BLOG_IMAGE_ALT)
        return tag

    return _BLOCKED_RE.sub(_replace, content)
