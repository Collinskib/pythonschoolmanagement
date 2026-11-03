"""Rich-text (HTML) helpers for question bank content.

Question text may be authored with the TinyMCE editor and stored as HTML.
This module provides:

- ``looks_like_html`` — distinguish legacy plain-text questions from HTML.
- ``sanitize_html``   — allowlist sanitizer (defence-in-depth; content is
  staff-authored but rendered to learners).
- ``html_to_rl``      — convert to the small markup subset reportlab's
  Paragraph understands, extracting <img> data-URIs.
- ``html_to_docx``    — append runs to a python-docx paragraph.
- ``html_to_text``    — plain-text fallback.
"""

import base64
import binascii
import io
import re
from html import escape, unescape
from html.parser import HTMLParser

_TAG_RE = re.compile(r'<(p|br|b|strong|i|em|u|s|strike|del|ins|sub|sup|span|div|'
                     r'ul|ol|li|table|thead|tbody|tfoot|tr|td|th|colgroup|col|img|'
                     r'figure|figcaption|a|h[1-6]|blockquote|pre|code|hr|mark|'
                     r'small|abbr|caption)\b', re.I)


def looks_like_html(text):
    """True when the stored value contains HTML markup (vs. legacy plain text)."""
    return bool(text and _TAG_RE.search(text))


# ---------------------------------------------------------------------------
# Sanitizer
# ---------------------------------------------------------------------------
_ALLOWED = {
    'p', 'br', 'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'ins',
    'sub', 'sup', 'span', 'div', 'ul', 'ol', 'li', 'table', 'thead', 'tbody',
    'tfoot', 'tr', 'td', 'th', 'colgroup', 'col', 'img', 'figure', 'figcaption',
    'a', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre', 'code', 'hr',
    'mark', 'small', 'abbr', 'caption',
}
_DROP_CONTENT = {'script', 'style', 'iframe', 'object', 'embed', 'form',
                 'textarea', 'select', 'button', 'input', 'svg', 'math', 'link',
                 'meta', 'base', 'noscript', 'template'}
_VOID = {'br', 'hr', 'img', 'col'}

_GENERIC_ATTRS = {'class', 'style', 'title'}
_ATTRS = {
    'a': {'href', 'target', 'title', 'style', 'class'},
    'img': {'src', 'alt', 'width', 'height', 'style', 'class', 'title'},
    'td': {'colspan', 'rowspan', 'style', 'class'},
    'th': {'colspan', 'rowspan', 'style', 'class', 'scope'},
    'col': {'span', 'style'},
    'table': {'style', 'class'},
    'abbr': {'title', 'style', 'class'},
}
_URL_ATTRS = {'a': 'href', 'img': 'src'}
_IMG_RE = re.compile(r'^\s*(\d+)(px)?\s*$')

# style properties a teacher plausibly needs; anything else is dropped
_SAFE_CSS = re.compile(
    r'^\s*(color|background-color|background|font-size|font-weight|font-style|'
    r'font-family|text-decoration|text-decoration-line|text-align|'
    r'vertical-align|line-height|letter-spacing|white-space|'
    r'margin(-left|-right|-top|-bottom)?|padding(-left|-right|-top|-bottom)?|'
    r'border(-collapse|-spacing)?|border-(top|right|bottom|left)'
    r'(-width|-style|-color)?|width|height|min-width|max-width|min-height|'
    r'max-height|float|display|list-style(-type|-position)?)\s*:', re.I)
_CSS_DANGER = re.compile(r'expression\s*\(|url\s*\(|javascript:|vbscript:|@import|behavior\s*:', re.I)


def _safe_url(value, img=False):
    v = (value or '').strip()
    if not v:
        return None
    low = re.sub(r'[\s\x00-\x1f]+', '', v).lower()
    if low.startswith(('javascript:', 'vbscript:', 'data:text/html')):
        return None
    if low.startswith('data:'):
        return v if img and low.startswith('data:image/') else None
    return v


def _clean_style(value):
    if not value:
        return None
    kept = [d.strip() for d in value.split(';')
            if d.strip() and _SAFE_CSS.match(d) and not _CSS_DANGER.search(d)]
    return '; '.join(kept) or None


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self._drop_depth = 0
        self._link_stack = []

    def handle_starttag(self, tag, attrs):
        if self._drop_depth:
            if tag in _DROP_CONTENT:
                self._drop_depth += 1
            return
        if tag in _DROP_CONTENT:
            self._drop_depth = 1
            return
        if tag not in _ALLOWED:
            return
        allowed = _GENERIC_ATTRS | _ATTRS.get(tag, set())
        clean = []
        for name, value in attrs:
            name = name.lower()
            if name.startswith('on') or name not in allowed or value is None:
                continue
            if name == 'style':
                value = _clean_style(value)
                if not value:
                    continue
            if _URL_ATTRS.get(tag) == name:
                value = _safe_url(value, img=(tag == 'img'))
                if not value:
                    continue
            if name == 'width' or name == 'height':
                m = _IMG_RE.match(value)
                value = f'{m.group(1)}px' if m else None
                if not value:
                    continue
            if name == 'target':
                value = '_blank'
            clean.append((name, value))
        attr_s = ''.join(f' {n}="{escape(v, quote=True)}"' for n, v in clean)
        if tag == 'a':
            self._link_stack.append(any(n == 'href' for n, _ in clean))
        self.out.append(f'<{tag}{attr_s}>' if tag not in _VOID else f'<{tag}{attr_s} />')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and tag in _ALLOWED:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._drop_depth:
            if tag in _DROP_CONTENT:
                self._drop_depth -= 1
            return
        if tag == 'a' and self._link_stack:
            self._link_stack.pop()
        if tag in _ALLOWED and tag not in _VOID:
            self.out.append(f'</{tag}>')

    def handle_data(self, data):
        if not self._drop_depth:
            self.out.append(escape(data, quote=False))

    def handle_entityref(self, name):
        if not self._drop_depth:
            self.out.append(f'&{name};')

    def handle_charref(self, name):
        if not self._drop_depth:
            self.out.append(f'&#{name};')


def sanitize_html(text):
    """Allowlist-sanitize rich text. Returns '' for empty input."""
    if not text:
        return ''
    p = _Sanitizer()
    p.feed(text)
    p.close()
    return ''.join(p.out)


# ---------------------------------------------------------------------------
# reportlab conversion
# ---------------------------------------------------------------------------
_RL_STYLE = {'b': 'b', 'strong': 'b', 'i': 'i', 'em': 'i', 'u': 'u',
             's': 'strike', 'strike': 'strike', 'del': 'strike',
             'sub': 'sub', 'sup': 'super'}
_RL_BLOCK = {'p', 'div', 'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tfoot',
             'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre',
             'figure', 'figcaption', 'caption'}
_TD_BREAK = {'td', 'th'}


class _RLConverter(HTMLParser):
    """Convert sanitized HTML into reportlab Paragraph markup.

    Collects ``<img>`` tags into ``self.images`` (list of BytesIO) — callers
    place them as Image flowables after the paragraph.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.images = []
        self._inline_marks = []
        self._skip = 0

    def _color_of(self, attrs):
        style = dict(attrs).get('style') or ''
        m = re.search(r'(?<![-\w])color\s*:\s*(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|[a-zA-Z]+)', style)
        if not m:
            return None
        c = m.group(1)
        if c.startswith('#'):
            return c[:7] if len(c) >= 7 else c
        m2 = re.match(r'rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)', c)
        if m2:
            return '#%02x%02x%02x' % tuple(int(x) for x in m2.groups())
        return c if re.fullmatch(r'[a-zA-Z]+', c) else None

    def handle_starttag(self, tag, attrs):
        if self._skip:
            if tag in _DROP_CONTENT:
                self._skip += 1
            return
        if tag in _DROP_CONTENT:
            self._skip = 1
            return
        if tag in _RL_STYLE:
            self.out.append(f'<{_RL_STYLE[tag]}>')
        elif tag in ('br', 'hr'):
            self.out.append('<br/>')
        elif tag in ('span', 'font', 'mark', 'small', 'abbr', 'code', 'ins'):
            color = self._color_of(attrs) or dict(attrs).get('color')
            if color and re.fullmatch(r'#[0-9a-fA-F]{3,8}|[a-zA-Z]+', str(color)):
                c = str(color)
                self.out.append(f'<font color="{c[:7] if c.startswith("#") and len(c) >= 7 else c}">')
                self._inline_marks.append(True)
            else:
                self._inline_marks.append(False)
        elif tag == 'img':
            img = _img_bytes(dict(attrs))
            if img is not None:
                self.images.append(img)
        elif tag == 'a':
            pass  # link styling dropped in PDF; text kept
        elif tag in _TD_BREAK:
            self.out.append('  ')
        elif tag in _RL_BLOCK or tag in ('colgroup', 'col', 'figure'):
            pass  # break handled on close

    def handle_startendtag(self, tag, attrs):
        if tag == 'br' or tag == 'hr':
            self.out.append('<br/>')
        elif tag == 'img':
            img = _img_bytes(dict(attrs))
            if img is not None:
                self.images.append(img)
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._skip:
            if tag in _DROP_CONTENT:
                self._skip -= 1
            return
        if tag in _RL_STYLE:
            self.out.append(f'</{_RL_STYLE[tag]}>')
        elif tag in ('span', 'font', 'mark', 'small', 'abbr', 'code', 'ins'):
            if self._inline_marks and self._inline_marks.pop():
                self.out.append('</font>')
        elif tag in _RL_BLOCK:
            self.out.append('<br/>')

    def handle_data(self, data):
        if not self._skip:
            self.out.append(escape(data, quote=False))

    def handle_entityref(self, name):
        if not self._skip:
            self.out.append(escape(unescape(f'&{name};'), quote=False))

    def handle_charref(self, name):
        if not self._skip:
            self.out.append(escape(unescape(f'&#{name};'), quote=False))


def _img_bytes(attrs):
    src = (attrs.get('src') or '').strip()
    if not src.startswith('data:image/'):
        return None
    try:
        _, b64 = src.split(',', 1)
        data = base64.b64decode(re.sub(r'\s', '', b64))
        buf = io.BytesIO(data)
        dims = []
        for k in ('width', 'height'):
            raw = re.sub(r'[^\d.]', '', str(attrs.get(k) or ''))
            dims.append(float(raw) if raw else None)
        if any(dims):
            buf._rl_size = tuple(dims)
        return buf
    except (ValueError, binascii.Error, IndexError):
        return None


def html_to_rl(text):
    """Return (paragraph_markup, [image_BytesIO, ...]) for reportlab."""
    if not text:
        return '', []
    if not looks_like_html(text):
        return escape(text).replace('\n', '<br/>'), []
    p = _RLConverter()
    p.feed(sanitize_html(text))
    p.close()
    markup = ''.join(p.out)
    markup = re.sub(r'(\s*<br/>\s*){3,}', '<br/><br/>', markup).strip()
    markup = re.sub(r'^(<br/>)+|(<br/>)+$', '', markup)
    return markup, p.images


# ---------------------------------------------------------------------------
# docx / plain text conversion
# ---------------------------------------------------------------------------
class _DocxWriter(HTMLParser):
    _BREAK = _RL_BLOCK | {'br', 'hr'} | _TD_BREAK

    def __init__(self, paragraph):
        super().__init__(convert_charrefs=True)
        self.p = paragraph
        self.flags = {'b': 0, 'i': 0, 'u': 0}
        self._skip = 0

    def _run(self, text):
        if not text or self._skip:
            return
        r = self.p.add_run(text)
        r.bold = bool(self.flags['b'])
        r.italic = bool(self.flags['i'])
        r.underline = bool(self.flags['u'])

    def handle_starttag(self, tag, attrs):
        if self._skip:
            if tag in _DROP_CONTENT:
                self._skip += 1
            return
        if tag in _DROP_CONTENT:
            self._skip = 1
            return
        if tag in ('b', 'strong'):
            self.flags['b'] += 1
        elif tag in ('i', 'em'):
            self.flags['i'] += 1
        elif tag in ('u', 'ins'):
            self.flags['u'] += 1
        elif tag in ('br', 'hr', 'p', 'div', 'ul', 'ol', 'li', 'tr', 'table',
                     'blockquote', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
                     'figure', 'figcaption', 'caption'):
            self.p.add_run().add_break()
        elif tag == 'img':
            self._add_image(dict(attrs))

    def handle_startendtag(self, tag, attrs):
        if tag == 'img':
            self._add_image(dict(attrs))
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._skip:
            if tag in _DROP_CONTENT:
                self._skip -= 1
            return
        if tag in ('b', 'strong') and self.flags['b']:
            self.flags['b'] -= 1
        elif tag in ('i', 'em') and self.flags['i']:
            self.flags['i'] -= 1
        elif tag in ('u', 'ins') and self.flags['u']:
            self.flags['u'] -= 1

    def handle_data(self, data):
        self._run(data)

    def handle_entityref(self, name):
        self._run(unescape(f'&{name};'))

    def handle_charref(self, name):
        self._run(unescape(f'&#{name};'))

    def _add_image(self, attrs):
        buf = _img_bytes(attrs)
        if buf is None:
            return
        try:
            from docx.shared import Emu, Mm
            w, _ = getattr(buf, '_rl_size', (None, None))
            width = Emu(int(w * 9525)) if w else Mm(120)
            self.p.add_run().add_picture(buf, width=width)
        except Exception:
            pass


def html_to_docx(paragraph, text):
    """Append rich text to a python-docx paragraph (bold/italic/underline,
    line breaks, data-URI images)."""
    if not text:
        return
    if not looks_like_html(text):
        for i, line in enumerate(text.split('\n')):
            if i:
                paragraph.add_run().add_break()
            paragraph.add_run(line)
        return
    w = _DocxWriter(paragraph)
    w.feed(sanitize_html(text))
    w.close()


_TAG_STRIP = re.compile(r'<[^>]+>')


def html_to_text(text):
    """Plain-text rendering (snippets, exports)."""
    if not text:
        return ''
    if not looks_like_html(text):
        return text
    t = re.sub(r'(?is)<(script|style|iframe|object|embed|svg|math|noscript|template)\b[^>]*>.*?</\1\s*>', '', text)
    t = re.sub(r'(?is)<(script|style|iframe|object|embed|svg|math|noscript|template)\b[^>]*/?>', '', t)
    t = re.sub(r'(?i)</(p|div|li|tr|h[1-6]|blockquote|pre|figure)>', '\n', t)
    t = re.sub(r'(?i)<br\s*/?>', '\n', t)
    t = re.sub(r'(?i)</t[dh]>', '  ', t)
    t = _TAG_STRIP.sub('', t)
    return re.sub(r'\n{3,}', '\n\n', unescape(t)).strip()
