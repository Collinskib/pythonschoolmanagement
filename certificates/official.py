"""Locked official Kenyan certificate renderer (blueprint zones A–K).

Layout is fixed — templates only control title text, wording, palette,
orientation, name colour and signatories. A4 landscape by default.
"""
import io
import math
import os
from datetime import date

import qrcode
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageChops, ImageDraw
from reportlab.lib import colors
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape, portrait
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .fonts import BOLD_FONT_MAP
from .generator import _register_fonts, safe_font

# Kenya flag palette variants — body/trim1/trim2 replace the reference gold.
PALETTES = {
    'KENYA': (HexColor('#0B6B3A'), HexColor('#B01E24'), HexColor('#141414')),
    'BLUE': (HexColor('#0B2E63'), HexColor('#0066CB'), HexColor('#94A3B8')),
    'GOLD': (HexColor('#7A4E1D'), HexColor('#C9A227'), HexColor('#3B2F2F')),
}
INK = HexColor('#1F2937')
GREY = HexColor('#5b6472')
NAME_FONT = 'Dancing Script Bold'
SCRIPT_FALLBACK = 'Great Vibes'
SCRIPT_FONTS = [NAME_FONT, 'Dancing Script', SCRIPT_FALLBACK, 'Pacifico', 'Lobster']


def _hex(hex_color, fallback):
    try:
        return HexColor(hex_color)
    except Exception:
        return fallback


def _palette(template):
    """Preset palette, overridable per-colour via template hex fields."""
    body, trim1, trim2 = PALETTES.get(
        getattr(template, 'palette', 'KENYA'), PALETTES['KENYA'])
    body = _hex(getattr(template, 'body_color', ''), body) if getattr(template, 'body_color', '') else body
    trim1 = _hex(getattr(template, 'trim_color', ''), trim1) if getattr(template, 'trim_color', '') else trim1
    trim2 = _hex(getattr(template, 'accent_color', ''), trim2) if getattr(template, 'accent_color', '') else trim2
    return body, trim1, trim2


def _fonts(template):
    """Resolve (title, title_bold, name, body, body_bold) with safe fallbacks."""
    title = safe_font(getattr(template, 'title_font', '') or 'Times-Bold')
    body = safe_font(getattr(template, 'body_font', '') or 'Helvetica')
    name = safe_font(getattr(template, 'name_font', '') or NAME_FONT)
    if name not in SCRIPT_FONTS or name == 'Helvetica':
        for cand in SCRIPT_FONTS:
            resolved = safe_font(cand)
            if resolved == cand:
                name = cand
                break
    title_bold = safe_font(BOLD_FONT_MAP.get(title, title))
    body_bold = safe_font(BOLD_FONT_MAP.get(body, body))
    return title, title_bold, name, body, body_bold


def _pagesize(template):
    if getattr(template, 'orientation', 'LANDSCAPE') == 'PORTRAIT':
        return portrait(A4)
    return landscape(A4)


# --------------------------------------------------------------------------
# Vector helpers
# --------------------------------------------------------------------------

def _arc_points(cx, cy, r, a0, a1, steps=64):
    return [
        (cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / steps)),
         cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / steps)))
        for i in range(steps + 1)
    ]


def _ring(c, cx, cy, r_outer, r_inner, a0, a1, fill):
    """Filled annulus segment (a0→a1 degrees, reportlab convention)."""
    p = c.beginPath()
    pts = _arc_points(cx, cy, r_outer, a0, a1)
    p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    pts = _arc_points(cx, cy, r_inner, a1, a0)
    for pt in pts:
        p.lineTo(*pt)
    p.close()
    c.setFillColor(fill)
    c.drawPath(p, stroke=0, fill=1)


def _arc_line(c, cx, cy, r, a0, a1, width, color):
    p = c.beginPath()
    pts = _arc_points(cx, cy, r, a0, a1)
    p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    c.setStrokeColor(color)
    c.setLineWidth(width)
    c.setLineCap(1)
    c.drawPath(p, stroke=1, fill=0)


def _bez(p0, p1, p2, p3, steps=72):
    pts = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1 - t
        pts.append((
            mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] +
            3 * mt * t * t * p2[0] + t ** 3 * p3[0],
            mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] +
            3 * mt * t * t * p2[1] + t ** 3 * p3[1],
        ))
    return pts


def _tapered_ribbon(c, p0, p1, p2, p3, width, fill, taper_frac=0.22):
    """Filled ribbon along a cubic bezier, tapering to a point at p0."""
    pts = _bez(p0, p1, p2, p3)
    n = len(pts) - 1
    up, dn = [], []
    for i, pt in enumerate(pts):
        if i == 0:
            d = (pts[1][0] - pt[0], pts[1][1] - pt[1])
        elif i == n:
            d = (pt[0] - pts[i - 1][0], pt[1] - pts[i - 1][1])
        else:
            d = (pts[i + 1][0] - pts[i - 1][0], pts[i + 1][1] - pts[i - 1][1])
        L = math.hypot(*d) or 1
        nx, ny = -d[1] / L, d[0] / L
        w = width * min(1.0, (i / n) / taper_frac) / 2
        up.append((pt[0] + nx * w, pt[1] + ny * w))
        dn.append((pt[0] - nx * w, pt[1] - ny * w))
    p = c.beginPath()
    p.moveTo(*up[0])
    for pt in up[1:]:
        p.lineTo(*pt)
    for pt in reversed(dn):
        p.lineTo(*pt)
    p.close()
    c.setFillColor(fill)
    c.drawPath(p, stroke=0, fill=1)


def _corner_swoosh(c, side, sx, sy, body, trim1, trim2, W, H):
    """Blueprint corner ornament (Certmanager.pdf design mockup): a green
    block hugging the corner whose outer edge is a broad diagonal swoosh,
    followed by widely-spaced red / black / green ribbons that fan out and
    taper to points near the page edges. Geometry is defined in a
    corner-local frame (+x along one edge, +y along the other) and scaled
    to keep the blueprint's page proportions on either orientation."""
    def P(x, y):
        if side == 'tl':
            return (x * inch * sx, H - y * inch * sy)
        return (W - x * inch * sx, y * inch * sy)

    # Green corner block: page edges + swoosh edge curve.
    edge = [(0.0, 0.0), (2.10, 0.0)]
    p = c.beginPath()
    p.moveTo(*P(*edge[0]))
    p.lineTo(*P(*edge[1]))
    for pt in _bez((2.10, 0.0), (1.30, 0.55), (0.42, 1.55), (0.0, 2.23))[1:]:
        p.lineTo(*P(*pt))
    p.close()
    c.setFillColor(body)
    c.drawPath(p, stroke=0, fill=1)

    # Ribbons, innermost (red, thickest) to outermost (green, thinnest).
    for p0, p1, p2, p3, w_in, col in (
        ((0.05, 2.40), (0.85, 1.90), (1.45, 0.85), (2.35, 0.02), 0.14, trim1),
        ((0.22, 2.52), (0.95, 1.95), (1.62, 0.95), (2.65, 0.03), 0.055, trim2),
        ((0.38, 2.58), (1.08, 2.00), (1.80, 1.00), (2.90, 0.04), 0.035, body),
    ):
        _tapered_ribbon(c, P(*p0), P(*p1), P(*p2), P(*p3),
                        w_in * inch * (sx + sy) / 2, col)


def _draw_ribbon_frame(c, W, H, body, trim1, trim2):
    """Zone F: full-width tricolor bands + curved ribbon corners."""
    band = 0.17 * inch
    c.setFillColor(body)
    c.rect(0, H - band, W, band, stroke=0, fill=1)
    c.rect(0, 0, W, band, stroke=0, fill=1)
    c.setFillColor(trim1)
    c.rect(0, H - band - 3.5, W, 3.5, stroke=0, fill=1)
    c.rect(0, band, W, 3.5, stroke=0, fill=1)
    c.setFillColor(trim2)
    c.rect(0, H - band - 5.5, W, 2, stroke=0, fill=1)
    c.rect(0, band + 3.5, W, 2, stroke=0, fill=1)

    # Scale corner geometry from the landscape blueprint page (11.69x8.27in)
    # so the ornament keeps its proportions on portrait too. The bottom-right
    # ornament is flatter/wider than the top-left one and leaves room for the
    # QR + certificate number.
    sx, sy = W / (11.69 * inch), H / (8.27 * inch)
    _corner_swoosh(c, 'tl', sx, sy, body, trim1, trim2, W, H)
    _corner_swoosh(c, 'br', sx * 1.19, sy * 0.73, body, trim1, trim2, W, H)


def _draw_kenya_emblem(c, x, y, r):
    """Zone A left: stylised coat-of-arms badge (shield + crossed spears)."""
    c.saveState()
    # Crossed spears behind the shield
    c.setStrokeColor(INK)
    c.setLineWidth(2.2)
    c.setLineCap(1)
    s = r * 0.78
    c.line(x - s, y - s, x + s, y + s)
    c.line(x + s, y - s, x - s, y + s)
    for dx, dy in ((-1, 1), (1, 1), (-1, -1), (1, -1)):
        tx, ty = x + s * dx, y + s * dy
        p = c.beginPath()
        p.moveTo(tx + 5 * dx, ty + 5 * dy)
        p.lineTo(tx - 1.5 * dy, ty + 1.5 * dx)
        p.lineTo(tx + 1.5 * dy, ty - 1.5 * dx)
        p.close()
        c.setFillColor(INK)
        c.drawPath(p, stroke=0, fill=1)
    # Shield: white field, Kenya-flag stripes, black outline
    sw, sh = r * 0.62, r * 0.85
    p = c.beginPath()
    p.moveTo(x, y + sh)
    p.curveTo(x + sw, y + sh, x + sw, y + sh * 0.35, x, y - sh)
    p.curveTo(x - sw, y + sh * 0.35, x - sw, y + sh, x, y + sh)
    p.close()
    c.saveState()
    c.clipPath(p, stroke=0, fill=0)
    stripe = sh * 2 / 3
    c.setFillColor(colors.white)
    c.rect(x - sw - 1, y - sh - 1, sw * 2 + 2, sh * 2 + 2, stroke=0, fill=1)
    c.setFillColor(INK)
    c.rect(x - sw - 1, y + sh * 0.22, sw * 2 + 2, sh + 1, stroke=0, fill=1)
    c.setFillColor(HexColor('#B01E24'))
    c.rect(x - sw - 1, y - stripe * 0.28, sw * 2 + 2, stripe * 0.55, stroke=0, fill=1)
    c.setFillColor(HexColor('#0B6B3A'))
    c.rect(x - sw - 1, y - sh - 1, sw * 2 + 2, sh * 0.52, stroke=0, fill=1)
    c.restoreState()
    c.setStrokeColor(INK)
    c.setLineWidth(1.6)
    c.drawPath(p, stroke=1, fill=0)
    # Ring
    c.setStrokeColor(INK)
    c.setLineWidth(1.4)
    c.circle(x, y, r, stroke=1, fill=0)
    c.restoreState()


def _contain_circle(image_path, box):
    """Whole logo inside a circle — contained (letterboxed), never cropped."""
    img = Image.open(image_path).convert('RGBA')
    pad = int(box * 0.06)
    img.thumbnail((box - 2 * pad, box - 2 * pad), Image.Resampling.LANCZOS)
    canvas_img = Image.new('RGBA', (box, box), (0, 0, 0, 0))
    canvas_img.paste(img, ((box - img.width) // 2, (box - img.height) // 2), img)
    mask = Image.new('L', (box, box), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, box, box), fill=255)
    canvas_img.putalpha(ImageChops.multiply(canvas_img.getchannel('A'), mask))
    return canvas_img


def _circle_image_reader(image_path, box):
    try:
        buf = io.BytesIO()
        _contain_circle(image_path, box).save(buf, format='PNG')
        buf.seek(0)
        return ImageReader(buf)
    except Exception:
        return None


def _contain_reader(image_path, max_w, max_h):
    """Logo contained inside a box — letterboxed, never cropped, no mask."""
    try:
        img = Image.open(image_path).convert('RGBA')
        img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return ImageReader(buf), img.size
    except Exception:
        return None, (0, 0)


_EMBLEM_PATH = os.path.join(
    os.path.dirname(__file__), 'static', 'certificates', 'emblem_kenya.png')


_EMBLEM_CACHE = {}


def _emblem_reader():
    """Bundled Kenya coat of arms, near-white keyed to transparent.
    PNG bytes are built once and cached; each call gets a fresh reader."""
    if 'png' not in _EMBLEM_CACHE:
        try:
            img = Image.open(_EMBLEM_PATH).convert('RGBA')
            white = img.convert('L').point(lambda v: 255 if v > 240 else 0)
            alpha = ImageChops.multiply(img.getchannel('A'),
                                        ImageChops.invert(white))
            img.putalpha(alpha)
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            _EMBLEM_CACHE['png'] = buf.getvalue()
            _EMBLEM_CACHE['size'] = img.size
        except Exception:
            _EMBLEM_CACHE['png'] = None
            _EMBLEM_CACHE['size'] = (0, 0)
    if not _EMBLEM_CACHE['png']:
        return None, (0, 0)
    return ImageReader(io.BytesIO(_EMBLEM_CACHE['png'])), _EMBLEM_CACHE['size']


def _cert_photo_source(cert):
    """Recipient photo — an explicit upload beats the linked learner's photo."""
    for fld in (getattr(cert, 'photo', None),
                getattr(getattr(cert, 'student', None), 'photo', None)):
        try:
            if fld and getattr(fld, 'path', None) and os.path.exists(fld.path):
                return fld.path
        except (ValueError, OSError):
            pass
        try:
            if fld and getattr(fld, 'file', None):
                fld.file.seek(0)
                return fld.file
        except Exception:
            pass
    return None


def _cover_reader(source, tw_px, th_px):
    """Center-crop `source` (path or file) to a tw:th box — passport fill."""
    try:
        img = Image.open(source).convert('RGB')
        w, h = img.size
        target = tw_px / th_px
        if w / h > target:
            nw = int(h * target)
            x = (w - nw) // 2
            img = img.crop((x, 0, x + nw, h))
        else:
            nh = int(w / target)
            y = (h - nh) // 2
            img = img.crop((0, y, w, y + nh))
        img = img.resize((tw_px, th_px), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='JPEG', quality=88)
        buf.seek(0)
        return ImageReader(buf)
    except Exception:
        return None


def _watermark_reader(image_path, box, alpha=26):
    try:
        img = Image.open(image_path).convert('RGBA')
        img.thumbnail((box, box), Image.Resampling.LANCZOS)
        a = img.split()[-1].point(lambda v: v * alpha // 255)
        img.putalpha(a)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return ImageReader(buf), img.size
    except Exception:
        return None, (0, 0)


def _school_logo_path(school):
    try:
        logo = school.branding.logo
        if logo and os.path.exists(logo.path):
            return logo.path
    except Exception:
        pass
    return None


def _school_name(school):
    try:
        name = school.branding.report_card_name
        if name:
            return name.strip().upper()
    except Exception:
        pass
    return (school.name or '').upper()


def _spaced(c, text, x, y, font, size, color, tracking=1.6):
    c.setFillColor(color)
    c.setFont(font, size)
    total = sum(c.stringWidth(ch, font, size) for ch in text) + tracking * (len(text) - 1)
    cx = x - total / 2
    for ch in text:
        c.drawString(cx, y, ch)
        cx += c.stringWidth(ch, font, size) + tracking


def _fit_size(c, text, font, start, minimum, max_width):
    size = start
    while size > minimum and c.stringWidth(text, font, size) > max_width:
        size -= 1
    return size


def _wrap(c, text, font, size, max_width):
    lines, current = [], ''
    for word in text.split():
        test = f'{current} {word}'.strip()
        if c.stringWidth(test, font, size) <= max_width or not current:
            current = test
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _qr_reader(text, box=220):
    img = qrcode.make(text, box_size=8, border=1)
    img = img.resize((box, box), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return ImageReader(buf)


# --------------------------------------------------------------------------
# Numbering
# --------------------------------------------------------------------------

def ensure_number(cert):
    """Assign SCH-YYYY-CAT-000001 on first render; idempotent."""
    if cert.number:
        return cert.number
    from .models import CertNumberSequence
    year = (cert.issue_date or date.today()).year
    code = (cert.template.code or 'CRT').upper()
    with transaction.atomic():
        seq, _ = (CertNumberSequence.objects
                  .select_for_update()
                  .get_or_create(year=year, code=code))
        seq.last += 1
        seq.save(update_fields=['last'])
        cert.number = f'SCH-{year}-{code}-{seq.last:06d}'
        cert.save(update_fields=['number'])
    return cert.number


def verify_url(cert, base_url=''):
    return f"{base_url}/certificates/verify/{cert.qr_token or 'preview'}/"


# --------------------------------------------------------------------------
# Renderer
# --------------------------------------------------------------------------

def draw_certificate(c, cert, base_url=''):
    """Draw one official certificate page on an open canvas."""
    _register_fonts()
    template = cert.template
    body, trim1, trim2 = _palette(template)
    title_font, title_bold, name_font, body_font, body_bold = _fonts(template)
    title_color = _hex(getattr(template, 'title_color', ''), INK) \
        if getattr(template, 'title_color', '') else INK
    W, H = _pagesize(template)
    c.setPageSize((W, H))

    school = cert.school
    logo_path = _school_logo_path(school)

    # --- Zone F: ribbon frame
    _draw_ribbon_frame(c, W, H, body, trim1, trim2)

    # --- Zone E: school-logo watermark behind text
    if logo_path:
        wm, (ww, wh) = _watermark_reader(logo_path, int(3.6 * inch))
        if wm:
            c.drawImage(wm, W / 2 - ww / 2, H * 0.42 - wh / 2,
                        width=ww, height=wh, mask='auto')

    # --- Zone A: emblem | tricolor divider | school logo
    hy = H - 1.42 * inch
    badge_r = 0.36 * inch
    div_x = W / 2
    emblem, (ew, eh) = _emblem_reader()
    if emblem:
        e_h = badge_r * 2.7
        e_w = e_h * ew / eh
        c.drawImage(emblem, div_x - 1.05 * inch - e_w / 2, hy - e_h / 2,
                    width=e_w, height=e_h, mask='auto')
    else:
        _draw_kenya_emblem(c, div_x - 1.05 * inch, hy, badge_r)

    # Divider: the Kenyan flag bar (black / red / green thirds) spanning the
    # full logo height, thin white gaps between segments — always flag colours.
    flag_h = badge_r * 2.7
    seg_h = flag_h / 3
    seg_w = 5.5
    flag_top = hy + flag_h / 2
    for i, col in enumerate((HexColor('#141414'), HexColor('#B01E24'), HexColor('#0B6B3A'))):
        c.setFillColor(col)
        c.rect(div_x - seg_w / 2, flag_top - seg_h * (i + 1) + 1.2,
               seg_w, seg_h - 2.4, stroke=0, fill=1)

    lx = div_x + 1.05 * inch
    logo_drawn = False
    if logo_path:
        # No ring, no circular clip — the logo sits at the same height as
        # the coat of arms on the other side of the divider.
        logo_h = badge_r * 2.7
        reader, (lw, lh) = _contain_reader(logo_path, int(logo_h * 1.6), int(logo_h))
        if reader:
            d_h = logo_h
            d_w = d_h * lw / lh
            c.drawImage(reader, lx - d_w / 2, hy - d_h / 2,
                        width=d_w, height=d_h, mask='auto')
            logo_drawn = True
    if not logo_drawn:
        c.setStrokeColor(body)
        c.setLineWidth(1.6)
        c.circle(lx, hy, badge_r, stroke=1, fill=0)
        initials = ''.join(w[0] for w in (school.name or 'S').split()[:2])
        c.setFillColor(body)
        c.setFont(title_bold, 11)
        c.drawCentredString(lx, hy - 4, initials.upper())

    # --- Zone A2: recipient photo, top-right corner
    pw, ph = 0.78 * inch, 1.04 * inch
    px = W - 0.55 * inch - pw
    py = hy + badge_r + 0.32 * inch - ph
    photo_src = _cert_photo_source(cert)
    photo_reader = _cover_reader(photo_src, 234, 312) if photo_src else None
    if photo_reader:
        c.saveState()
        p = c.beginPath()
        p.rect(px, py, pw, ph)
        c.clipPath(p, stroke=0, fill=0)
        c.drawImage(photo_reader, px, py, width=pw, height=ph)
        c.restoreState()
        c.setStrokeColor(body)
        c.setLineWidth(1.4)
        c.rect(px, py, pw, ph, stroke=1, fill=0)
    # Blueprint has no photo placeholder — nothing is drawn without a photo.

    # --- Zones B–D: official header lines
    _spaced(c, 'REPUBLIC OF KENYA', W / 2, hy - 0.72 * inch,
            title_bold, 13, title_color, tracking=2.4)
    _spaced(c, 'MINISTRY OF EDUCATION', W / 2, hy - 0.98 * inch,
            title_bold, 11, trim1, tracking=2.2)
    name_size = _fit_size(c, _school_name(school), title_bold, 13, 8, W * 0.8)
    _spaced(c, _school_name(school), W / 2, hy - 1.24 * inch,
            title_bold, name_size, body, tracking=2.0)

    # No contact line — the blueprint spec drops email/postal/phone from the
    # certificate face entirely.

    # --- Zone G: title block
    ty = H - 3.08 * inch
    _spaced(c, 'CERTIFICATE', W / 2, ty, title_font, 27, title_color, tracking=7)
    subtitle = f'OF {template.title_text.upper()}'
    sub_w = sum(c.stringWidth(ch, body_font, 10) for ch in subtitle) + 2.2 * (len(subtitle) - 1)
    c.setStrokeColor(body)
    c.setLineWidth(0.9)
    c.line(W / 2 - sub_w / 2 - 0.85 * inch, ty - 0.28 * inch + 3.5,
           W / 2 - sub_w / 2 - 0.15 * inch, ty - 0.28 * inch + 3.5)
    c.line(W / 2 + sub_w / 2 + 0.15 * inch, ty - 0.28 * inch + 3.5,
           W / 2 + sub_w / 2 + 0.85 * inch, ty - 0.28 * inch + 3.5)
    _spaced(c, subtitle, W / 2, ty - 0.28 * inch, body_font, 10, body, tracking=2.2)
    _spaced(c, 'PROUDLY PRESENTED TO', W / 2, ty - 0.62 * inch,
            body_bold, 9, GREY, tracking=2.6)

    # --- Zone H: brush-script recipient name (auto-fit 30–44pt)
    name_size = _fit_size(c, cert.recipient_name, name_font, 44, 24, W * 0.72)
    c.setFillColor(_hex(template.name_color, HexColor('#B01E24')))
    c.setFont(name_font, name_size)
    c.drawCentredString(W / 2, ty - 1.28 * inch, cert.recipient_name)

    # --- Zone I: citation
    achievement = (cert.achievement or template.achievement_label or '').strip()
    cy = ty - 1.62 * inch
    if achievement:
        _spaced(c, f'IN RECOGNITION OF {achievement.upper()}', W / 2, cy,
                body_bold, 9.5, title_color, tracking=1.6)
        cy -= 0.24 * inch
    wording = (template.wording or '').replace('{{award}}', cert.award_line or '—')
    wording = wording.replace('{{date}}', cert.issue_date.strftime('%d %B %Y'))
    wording = wording.replace('{{name}}', cert.recipient_name)
    c.setFillColor(GREY)
    c.setFont(body_font, 9)
    for i, line in enumerate(_wrap(c, wording, body_font, 9, W * 0.62)[:3]):
        c.drawCentredString(W / 2, cy - i * 12, line)

    # --- Zone J: date line + up to 3 signatory lines
    line_y = 1.16 * inch
    c.setStrokeColor(INK)
    c.setLineWidth(0.8)
    date_x = W * 0.2
    c.line(date_x - 0.9 * inch, line_y, date_x + 0.9 * inch, line_y)
    c.setFillColor(INK)
    c.setFont(body_font, 8.5)
    c.drawCentredString(date_x, line_y - 11, cert.issue_date.strftime('%d %B %Y'))
    _spaced(c, 'DATE', date_x, line_y - 22, body_bold, 7.5, GREY, tracking=2)
    c.setFont(body_font, 6.5)
    c.setFillColor(GREY)
    c.drawCentredString(date_x, line_y - 34, 'Scan QR to verify')

    signatories = list(cert.signatories.all()[:3]) if cert.pk else []
    if not signatories and template.pk:
        signatories = list(template.signatories.filter(active=True)[:3])
    if signatories:
        span_l, span_r = W * 0.42, W * 0.62
        step = (span_r - span_l) / max(len(signatories) - 1, 1) if len(signatories) > 1 else 0
        for i, sig in enumerate(signatories):
            sx = span_l + i * step if len(signatories) > 1 else (span_l + span_r) / 2
            sig_path = None
            try:
                if sig.signature_image and os.path.exists(sig.signature_image.path):
                    sig_path = sig.signature_image.path
            except Exception:
                pass
            if sig_path:
                try:
                    img = ImageReader(sig_path)
                    iw, ih = Image.open(sig_path).size
                    dw = 0.85 * inch
                    dh = dw * ih / iw
                    dh = min(dh, 0.42 * inch)
                    c.drawImage(img, sx - dw / 2, line_y + 4, width=dw, height=dh,
                                preserveAspectRatio=True, mask='auto')
                except Exception:
                    pass
            c.setStrokeColor(INK)
            c.line(sx - 0.9 * inch, line_y, sx + 0.9 * inch, line_y)
            c.setFillColor(INK)
            c.setFont(body_font, 8.5)
            c.drawCentredString(sx, line_y - 11, sig.name)
            c.setFillColor(GREY)
            c.setFont(body_font, 7)
            c.drawCentredString(sx, line_y - 20, sig.title)
            _spaced(c, 'SIGNATURE', sx, line_y - 30, body_bold, 6.5, GREY, tracking=1.6)

    # --- Zone K: QR + certificate number — blueprint floats it right of the
    # signatory lines, just above the bottom-right swoosh.
    number = cert.number or f"SCH-{(cert.issue_date or date.today()).year}-{template.code}-PREVIEW"
    qr_x = W * 0.78
    qr_size = 0.6 * inch
    qr_y = 1.45 * inch
    c.drawImage(_qr_reader(verify_url(cert, base_url)), qr_x - qr_size / 2, qr_y,
                width=qr_size, height=qr_size)
    c.setFillColor(GREY)
    c.setFont(body_font, 6.2)
    c.drawCentredString(qr_x, qr_y - 9, number)


def render_certificate_pdf(cert, base_url=''):
    """Render a single certificate to PDF bytes."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=_pagesize(cert.template))
    draw_certificate(c, cert, base_url)
    c.showPage()
    c.save()
    return buf.getvalue()


def render_merged_pdf(certs, base_url=''):
    """One print-run PDF containing every certificate, one per page."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for cert in certs:
        draw_certificate(c, cert, base_url)
        c.showPage()
    c.save()
    return buf.getvalue()


def render_and_store(cert, base_url=''):
    """Assign a number (if needed), render the PDF and cache it on the model."""
    ensure_number(cert)
    data = render_certificate_pdf(cert, base_url)
    cert.pdf_file.save(f'{cert.number}.pdf', ContentFile(data), save=True)
    return cert
