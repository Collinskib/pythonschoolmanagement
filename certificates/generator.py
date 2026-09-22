import io
import math
import os
from datetime import datetime

from django.conf import settings
from django.core.files.base import ContentFile
from reportlab.lib import colors
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import landscape, A4
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from PIL import Image, ImageDraw, ImageFilter

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

from .fonts import BOLD_FONT_MAP, FONT_DIR, FONT_FILES


A4_LANDSCAPE = landscape(A4)
WIDTH, HEIGHT = A4_LANDSCAPE

_FONTS_REGISTERED = False


def _register_fonts():
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return
    for name, filename in FONT_FILES.items():
        path = os.path.join(FONT_DIR, filename)
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
            except Exception:
                pass
    _FONTS_REGISTERED = True


def hex_to_color(hex_color):
    try:
        return HexColor(hex_color)
    except Exception:
        return colors.black


def safe_font(font_name):
    registered = pdfmetrics.getRegisteredFontNames()
    if font_name in registered:
        return font_name
    core_fonts = {
        'Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique', 'Helvetica-BoldOblique',
        'Times-Roman', 'Times-Bold', 'Times-Italic', 'Times-BoldItalic',
        'Courier', 'Courier-Bold', 'Courier-Oblique', 'Courier-BoldOblique',
    }
    if font_name in core_fonts:
        return font_name
    return 'Helvetica'


def _draw_decorative_border(c, primary, accent):
    c.setStrokeColor(primary)
    c.setLineWidth(8)
    c.roundRect(0.5 * inch, 0.5 * inch, WIDTH - inch, HEIGHT - inch, 20, stroke=1, fill=0)
    c.setStrokeColor(accent)
    c.setLineWidth(3)
    c.roundRect(0.7 * inch, 0.7 * inch, WIDTH - 1.4 * inch, HEIGHT - 1.4 * inch, 15, stroke=1, fill=0)


def _draw_seal(c, x, y, size, color):
    c.setFillColor(color)
    c.setStrokeColor(color)
    c.circle(x, y, size, fill=1)
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', size * 0.5)
    c.drawCentredString(x, y - size * 0.2, 'SEAL')


def _draw_seal_image(c, cert, x, y, color, size=0.5 * inch):
    if cert.seal:
        path = os.path.join(settings.MEDIA_ROOT, cert.seal)
        if os.path.exists(path):
            try:
                img = ImageReader(path)
                c.drawImage(img, x - size / 2, y - size / 2,
                            width=size, height=size,
                            preserveAspectRatio=True)
                return
            except Exception:
                pass
    _draw_seal(c, x, y, size, color)


def _draw_logo(c, template, cert, x, y, max_w=1.2 * inch, max_h=0.8 * inch):
    image_file = cert.image or template.logo
    if image_file and os.path.exists(image_file.path):
        try:
            img = Image.open(image_file.path)
            if img.mode != 'RGBA':
                img = img.convert('RGBA')

            target_w = int(max_w)
            target_h = int(max_h)
            img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
            w, h = img.size

            radius = max(8, int(min(w, h) * 0.15))
            mask = Image.new('L', (w, h), 0)
            draw = ImageDraw.Draw(mask)
            draw.rounded_rectangle((0, 0, w, h), radius=radius, fill=255)
            img.putalpha(mask)

            pad = 8
            blur = 6
            shadow = Image.new('RGBA', (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
            shadow_draw = ImageDraw.Draw(shadow)
            shadow_draw.rounded_rectangle(
                (pad, pad, pad + w, pad + h),
                radius=radius,
                fill=(0, 0, 0, 80)
            )
            shadow = shadow.filter(ImageFilter.GaussianBlur(radius=blur // 2))
            shadow.paste(img, (pad, pad), img)

            buffer = io.BytesIO()
            shadow.save(buffer, format='PNG')
            buffer.seek(0)
            img_r = ImageReader(buffer)
            sw, sh = shadow.size
            c.drawImage(img_r, x - w / 2 - pad, y - h / 2 - pad,
                        width=sw, height=sh)
            return True
        except Exception:
            pass
    return False


def _classic_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    _draw_decorative_border(c, primary, accent)

    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    y = HEIGHT - 1.8 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y + 0.6 * inch)
    y -= 0.2 * inch

    c.setFillColor(primary)
    c.setFont(title_font, 32)
    c.drawCentredString(WIDTH / 2, y, template.title.upper())

    c.setFillColor(colors.black)
    c.setFont(font, 16)
    c.drawCentredString(WIDTH / 2, y - 0.55 * inch,
                        template.subtitle or 'This certifies that')

    c.setFillColor(accent)
    c.setFont(title_font, 40)
    c.drawCentredString(WIDTH / 2, y - 1.3 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or f'has successfully completed the requirements for {cert.certificate_type}.'
    text_obj = c.beginText(1.3 * inch, y - 2.0 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 2.6 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.3 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    if cert.additional_line:
        c.setFont(font, 12)
        c.drawCentredString(WIDTH / 2, y - 2.7 * inch, cert.additional_line)

    c.setFont(font, 12)
    c.drawCentredString(WIDTH / 2, 1.7 * inch, f'Issued on {cert.issued_date.strftime("%B %d, %Y")}')

    if template.show_seal:
        _draw_seal(c, WIDTH - 2.2 * inch, 1.3 * inch, 0.35 * inch, accent)

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(2.5 * inch, 1.3 * inch, '_' * 25)
        c.drawCentredString(2.5 * inch, 1.05 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(2.5 * inch, 0.85 * inch, template.signatory_title or '')


def _simple_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    # White background
    c.setFillColor(colors.white)
    c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)

    # Optional border image (per-certificate upload overrides template border)
    border_file = cert.border or template.border
    if border_file and os.path.exists(border_file.path):
        try:
            img = ImageReader(border_file.path)
            c.drawImage(img, 0, 0, width=WIDTH, height=HEIGHT, preserveAspectRatio=False)
        except Exception:
            pass
    else:
        # Decorative border matching the preview
        c.setStrokeColor(primary)
        c.setLineWidth(8)
        c.roundRect(0.5 * inch, 0.5 * inch, WIDTH - inch, HEIGHT - inch, 20, stroke=1, fill=0)
        c.setStrokeColor(accent)
        c.setLineWidth(3)
        c.roundRect(0.7 * inch, 0.7 * inch, WIDTH - 1.4 * inch, HEIGHT - 1.4 * inch, 15, stroke=1, fill=0)

    y = HEIGHT - 1.8 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y + 0.6 * inch)
    y -= 0.2 * inch

    c.setFillColor(primary)
    c.setFont(title_font, 32)
    c.drawCentredString(WIDTH / 2, y, template.title.upper())

    c.setFillColor(colors.black)
    c.setFont(font, 16)
    c.drawCentredString(WIDTH / 2, y - 0.55 * inch,
                        template.subtitle or 'This certifies that')

    c.setFillColor(accent)
    c.setFont(title_font, 40)
    c.drawCentredString(WIDTH / 2, y - 1.3 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or 'For outstanding achievement and dedication.'
    text_obj = c.beginText(1.3 * inch, y - 2.0 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 2.6 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.3 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    if cert.additional_line:
        c.setFont(font, 12)
        c.drawCentredString(WIDTH / 2, y - 2.7 * inch, cert.additional_line)

    c.setFont(font, 12)
    c.drawCentredString(WIDTH / 2, 1.7 * inch, f'Issued on {cert.issued_date.strftime("%B %d, %Y")}')

    if template.show_seal:
        _draw_seal_image(c, cert, WIDTH - 2.2 * inch, 1.3 * inch, accent, 0.5 * inch)

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(2.5 * inch, 1.3 * inch, '_' * 25)
        c.drawCentredString(2.5 * inch, 1.05 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(2.5 * inch, 0.85 * inch, template.signatory_title or '')


def _modern_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    c.setFillColor(primary)
    c.rect(0, HEIGHT * 0.72, WIDTH, HEIGHT * 0.28, fill=1, stroke=0)

    y = HEIGHT - 1.2 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y)
    c.setFillColor(colors.white)
    c.setFont(title_font, 36)
    c.drawCentredString(WIDTH / 2, y - 0.7 * inch, template.title)

    c.setFillColor(colors.black)
    c.setFont(font, 16)
    c.drawCentredString(WIDTH / 2, y - 1.4 * inch, template.subtitle or 'Presented to')

    c.setFillColor(primary)
    c.setFont(title_font, 42)
    c.drawCentredString(WIDTH / 2, y - 2.2 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or f'For outstanding achievement in {cert.certificate_type}.'
    text_obj = c.beginText(1.5 * inch, y - 2.9 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 3 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.5 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    c.setFont(font, 12)
    c.drawCentredString(WIDTH / 2, 1.4 * inch, f'Date: {cert.issued_date.strftime("%B %d, %Y")}')

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(WIDTH - 2.5 * inch, 1.3 * inch, '_' * 25)
        c.drawCentredString(WIDTH - 2.5 * inch, 1.05 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(WIDTH - 2.5 * inch, 0.85 * inch, template.signatory_title or '')


def _elegant_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    c.setFillColor(accent)
    c.rect(0, 0, 0.35 * inch, HEIGHT, fill=1, stroke=0)
    c.rect(WIDTH - 0.35 * inch, 0, 0.35 * inch, HEIGHT, fill=1, stroke=0)

    c.setStrokeColor(primary)
    c.setLineWidth(2)
    c.roundRect(0.8 * inch, 0.8 * inch, WIDTH - 1.6 * inch, HEIGHT - 1.6 * inch, 5, stroke=1, fill=0)

    y = HEIGHT - 1.6 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y + 0.5 * inch)

    c.setFillColor(primary)
    c.setFont(title_font, 34)
    c.drawCentredString(WIDTH / 2, y, template.title)

    c.setFillColor(colors.black)
    c.setFont(font, 16)
    c.drawCentredString(WIDTH / 2, y - 0.6 * inch, template.subtitle or 'Proudly awarded to')

    c.setFillColor(primary)
    c.setFont(title_font, 40)
    c.drawCentredString(WIDTH / 2, y - 1.4 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or f'In recognition of excellence in {cert.certificate_type}.'
    text_obj = c.beginText(1.5 * inch, y - 2.1 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 3 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.5 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    c.setFont(font, 12)
    c.drawCentredString(WIDTH / 2, 1.4 * inch, f'Issued {cert.issued_date.strftime("%B %d, %Y")}')

    if template.show_seal:
        _draw_seal(c, WIDTH / 2, 2.1 * inch, 0.4 * inch, accent)

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(2.5 * inch, 1.2 * inch, '_' * 25)
        c.drawCentredString(2.5 * inch, 0.95 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(2.5 * inch, 0.75 * inch, template.signatory_title or '')


def _sporty_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    for i in range(0, int(WIDTH), 40):
        c.setFillColor(primary if i % 80 == 0 else accent)
        c.rect(i, 0, 40, 0.25 * inch, fill=1, stroke=0)
        c.rect(i, HEIGHT - 0.25 * inch, 40, 0.25 * inch, fill=1, stroke=0)

    y = HEIGHT - 1.8 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y + 0.7 * inch)

    c.setFillColor(primary)
    c.setFont(title_font, 38)
    c.drawCentredString(WIDTH / 2, y, template.title)

    c.setFillColor(colors.black)
    c.setFont(title_font, 18)
    c.drawCentredString(WIDTH / 2, y - 0.7 * inch, 'Presented to')

    c.setFillColor(accent)
    c.setFont(title_font, 44)
    c.drawCentredString(WIDTH / 2, y - 1.5 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or f'For participation and excellence in {cert.certificate_type}.'
    text_obj = c.beginText(1.3 * inch, y - 2.2 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 2.6 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.3 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    c.setFont(title_font, 12)
    c.drawCentredString(WIDTH / 2, 1.5 * inch, f'Date: {cert.issued_date.strftime("%B %d, %Y")}')

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(WIDTH - 2.5 * inch, 1.3 * inch, '_' * 25)
        c.drawCentredString(WIDTH - 2.5 * inch, 1.05 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(WIDTH - 2.5 * inch, 0.85 * inch, template.signatory_title or '')


def _academic_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    font = safe_font(template.font_family)
    title_font = BOLD_FONT_MAP.get(font, 'Helvetica-Bold')

    c.setFillColor(primary)
    c.circle(WIDTH / 2, HEIGHT - 2.0 * inch, 0.8 * inch, fill=0, stroke=1)
    c.setLineWidth(3)
    c.circle(WIDTH / 2, HEIGHT - 2.0 * inch, 0.7 * inch, fill=0, stroke=1)

    y = HEIGHT - 1.5 * inch
    _draw_logo(c, template, cert, WIDTH / 2, y + 0.4 * inch)

    c.setFillColor(primary)
    c.setFont(title_font, 30)
    c.drawCentredString(WIDTH / 2, y, template.title)

    c.setFillColor(colors.black)
    c.setFont(font, 16)
    c.drawCentredString(WIDTH / 2, y - 0.6 * inch, template.subtitle or 'This is to certify that')

    c.setFillColor(primary)
    c.setFont(title_font, 40)
    c.drawCentredString(WIDTH / 2, y - 1.3 * inch, cert.recipient_name)

    c.setFillColor(colors.black)
    c.setFont(font, 14)
    desc = cert.description or f'Has met the academic standards for {cert.certificate_type}.'
    text_obj = c.beginText(1.4 * inch, y - 2.0 * inch)
    text_obj.setFont(font, 14)
    max_width = WIDTH - 2.8 * inch
    for word in desc.split():
        if text_obj.getX() + c.stringWidth(word + ' ', font, 14) > 1.4 * inch + max_width:
            text_obj.textOut('\n')
        text_obj.textOut(word + ' ')
    c.drawText(text_obj)

    if cert.additional_line:
        c.setFont(font, 12)
        c.drawCentredString(WIDTH / 2, y - 2.7 * inch, cert.additional_line)

    c.setFont(font, 12)
    c.drawCentredString(WIDTH / 2, 1.6 * inch, f'Issued on {cert.issued_date.strftime("%B %d, %Y")}')

    if template.show_seal:
        _draw_seal(c, WIDTH - 2.0 * inch, 1.3 * inch, 0.35 * inch, accent)

    if template.signatory_name:
        c.setFont(font, 12)
        c.drawCentredString(2.3 * inch, 1.3 * inch, '_' * 25)
        c.drawCentredString(2.3 * inch, 1.05 * inch, template.signatory_name)
        c.setFont(font, 10)
        c.drawCentredString(2.3 * inch, 0.85 * inch, template.signatory_title or '')


def _draw_spaced_text(c, text, x, y, font, size, color, spacing=1.5):
    c.setFillColor(color)
    c.setFont(font, size)
    total = sum(c.stringWidth(ch, font, size) for ch in text) + spacing * (len(text) - 1)
    cx = x - total / 2
    for ch in text:
        c.drawString(cx, y, ch)
        cx += c.stringWidth(ch, font, size) + spacing


def _draw_wrapped_text(c, text, x, y, max_width, font, size, color, leading=None):
    if leading is None:
        leading = size * 1.3
    c.setFillColor(color)
    c.setFont(font, size)
    words = text.split()
    lines = []
    current = ''
    for word in words:
        test = current + ' ' + word if current else word
        if c.stringWidth(test, font, size) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    for i, line in enumerate(lines):
        c.drawCentredString(x, y - i * leading, line)
    return y - len(lines) * leading


def _draw_corner_waves(c, primary, accent, royal, w=2.2 * inch):
    # Top-left layered corner
    c.setFillColor(primary)
    c.wedge(-w, HEIGHT - w, w, HEIGHT + w, 270, 90, stroke=0, fill=1)
    c.setFillColor(royal)
    c.wedge(-w * 0.75, HEIGHT - w * 0.75, w * 0.75, HEIGHT + w * 0.75, 270, 90, stroke=0, fill=1)
    c.setFillColor(accent)
    c.wedge(-w * 0.5, HEIGHT - w * 0.5, w * 0.5, HEIGHT + w * 0.5, 270, 90, stroke=0, fill=1)

    # Bottom-right layered corner
    c.setFillColor(primary)
    c.wedge(WIDTH - w, -w, WIDTH + w, w, 90, 90, stroke=0, fill=1)
    c.setFillColor(royal)
    c.wedge(WIDTH - w * 0.75, -w * 0.75, WIDTH + w * 0.75, w * 0.75, 90, 90, stroke=0, fill=1)
    c.setFillColor(accent)
    c.wedge(WIDTH - w * 0.5, -w * 0.5, WIDTH + w * 0.5, w * 0.5, 90, 90, stroke=0, fill=1)


def _draw_badge(c, x, y, primary, accent, r=0.55 * inch):
    # Scalloped gold ring
    c.setFillColor(accent)
    for i in range(20):
        angle = i * 18
        sx = x + (r + 0.06 * inch) * math.cos(math.radians(angle))
        sy = y + (r + 0.06 * inch) * math.sin(math.radians(angle))
        c.circle(sx, sy, 0.07 * inch, fill=1, stroke=0)
    # Inner dark circle
    c.setFillColor(primary)
    c.circle(x, y, r * 0.85, fill=1, stroke=0)
    # Text and stars
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 7)
    c.drawCentredString(x, y + 0.05 * inch, 'BEST AWARD')
    c.setFillColor(accent)
    for i in range(5):
        sx = x - 0.16 * inch + i * 0.08 * inch
        c.circle(sx, y - 0.1 * inch, 0.03 * inch, fill=1, stroke=0)
    # Hanging ribbons
    c.setFillColor(primary)
    c.rect(x - 0.2 * inch, y - 0.45 * inch, 0.07 * inch, 0.35 * inch, fill=1, stroke=0)
    c.rect(x + 0.13 * inch, y - 0.45 * inch, 0.07 * inch, 0.35 * inch, fill=1, stroke=0)


def _draw_gold_banner(c, x, y, w, h, text, font, accent, text_color):
    c.setFillColor(accent)
    path = c.beginPath()
    path.moveTo(x, y)
    path.lineTo(x + w, y)
    path.lineTo(x + w + 0.2 * inch, y + h / 2)
    path.lineTo(x + w, y + h)
    path.lineTo(x, y + h)
    path.lineTo(x - 0.2 * inch, y + h / 2)
    path.close()
    c.drawPath(path, fill=1, stroke=0)
    c.setFillColor(text_color)
    c.setFont(font, 9)
    c.drawCentredString(x + w / 2, y + h / 4, text)


def _premium_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    royal = hex_to_color('#0039A6')
    text = hex_to_color('#0A192F')
    bg = hex_to_color('#F5F6F8')

    # Background
    c.setFillColor(bg)
    c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)

    # Subtle diagonal stripes
    c.setStrokeColor(colors.HexColor('#E5E7EB'))
    c.setLineWidth(0.3)
    step = 0.5 * inch
    for i in range(-20, 40):
        x = i * step
        c.line(x, 0, x + HEIGHT, HEIGHT)

    # Decorative corner waves
    _draw_corner_waves(c, primary, accent, royal)

    # Inner gold frame
    c.setStrokeColor(accent)
    c.setLineWidth(2)
    c.roundRect(0.55 * inch, 0.55 * inch, WIDTH - 1.1 * inch, HEIGHT - 1.1 * inch, 20, stroke=1, fill=0)

    # Logo / uploaded image
    _draw_logo(c, template, cert, WIDTH / 2, HEIGHT - 0.65 * inch, max_w=1.0 * inch, max_h=0.45 * inch)

    # Badge
    _draw_badge(c, WIDTH - 1.5 * inch, HEIGHT - 1.35 * inch, primary, accent)

    # Fonts
    title_font = safe_font('Cinzel Decorative')
    body_font = safe_font('Helvetica')
    script_font = safe_font('Great Vibes')

    # Title
    title_text = template.title.upper()
    _draw_spaced_text(c, title_text, WIDTH / 2, HEIGHT - 1.45 * inch, title_font, 28, text, spacing=1.5)

    # Banner
    banner_text = (template.subtitle or 'This certificate is proudly presented to').upper()
    banner_w = 6.0 * inch
    banner_h = 0.4 * inch
    banner_x = (WIDTH - banner_w) / 2
    banner_y = HEIGHT - 2.05 * inch
    _draw_gold_banner(c, banner_x, banner_y, banner_w, banner_h, banner_text, title_font, accent, text)

    # Recipient
    c.setFillColor(primary)
    c.setFont(script_font, 44)
    c.drawCentredString(WIDTH / 2, HEIGHT - 2.75 * inch, cert.recipient_name)
    c.setStrokeColor(primary)
    c.setLineWidth(1)
    c.line(WIDTH / 2 - 2.2 * inch, HEIGHT - 2.85 * inch, WIDTH / 2 + 2.2 * inch, HEIGHT - 2.85 * inch)

    # Body text
    desc = cert.description or ('Lorem ipsum dolor sit amet, consectetuer adipiscing elit, sed diam nonummy '
                                'nibh euismod tincidunt ut laoreet dolore magna aliquam erat volutpat. Ut wisi '
                                'enim ad minim veniam, quis nostrud exerci tation ullamcorper suscipit lobortis.')
    _draw_wrapped_text(c, desc, WIDTH / 2, HEIGHT - 3.3 * inch, WIDTH - 3.0 * inch, body_font, 11, text)

    # Signatures
    sig_y = 1.0 * inch
    c.setStrokeColor(text)
    c.setLineWidth(1)
    c.line(1.4 * inch, sig_y + 0.15 * inch, 3.6 * inch, sig_y + 0.15 * inch)
    c.line(WIDTH - 3.6 * inch, sig_y + 0.15 * inch, WIDTH - 1.4 * inch, sig_y + 0.15 * inch)
    c.setFillColor(text)
    c.setFont(body_font, 10)
    c.drawCentredString(2.5 * inch, sig_y, 'SIGNATURE')
    c.drawCentredString(WIDTH - 2.5 * inch, sig_y, 'SIGNATURE')

    # Issued date
    c.setFont(body_font, 10)
    c.drawCentredString(WIDTH / 2, 0.7 * inch, f'Issued on {cert.issued_date.strftime("%B %d, %Y")}')


def _bordered_layout(c, cert, template):
    primary = hex_to_color(template.primary_color)
    accent = hex_to_color(template.accent_color)
    text = hex_to_color('#0A192F')

    # White background
    c.setFillColor(colors.white)
    c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)

    # Border image (per-certificate upload overrides template border)
    border_file = cert.border or template.border
    if border_file and os.path.exists(border_file.path):
        try:
            img = ImageReader(border_file.path)
            c.drawImage(img, 0, 0, width=WIDTH, height=HEIGHT, preserveAspectRatio=False)
        except Exception:
            pass
    else:
        # Fallback gold frame
        c.setStrokeColor(accent)
        c.setLineWidth(4)
        c.roundRect(0.5 * inch, 0.5 * inch, WIDTH - inch, HEIGHT - inch, 20, stroke=1, fill=0)

    title_font = safe_font('Cinzel Decorative')
    body_font = safe_font('Helvetica')
    script_font = safe_font('Great Vibes')

    # Optional logo or uploaded certificate image
    _draw_logo(c, template, cert, WIDTH / 2, HEIGHT - 1.1 * inch, 1.2 * inch, 0.6 * inch)

    # Title
    _draw_spaced_text(c, template.title.upper(), WIDTH / 2, HEIGHT - 1.65 * inch,
                      title_font, 30, primary, spacing=1.5)

    # Subtitle
    c.setFillColor(text)
    c.setFont(body_font, 14)
    c.drawCentredString(WIDTH / 2, HEIGHT - 2.15 * inch,
                        (template.subtitle or 'This is proudly presented to').upper())

    # Recipient
    c.setFillColor(primary)
    c.setFont(script_font, 44)
    c.drawCentredString(WIDTH / 2, HEIGHT - 2.75 * inch, cert.recipient_name)
    c.setStrokeColor(primary)
    c.setLineWidth(1)
    c.line(WIDTH / 2 - 2.2 * inch, HEIGHT - 2.85 * inch,
           WIDTH / 2 + 2.2 * inch, HEIGHT - 2.85 * inch)

    # Body text
    desc = cert.description or 'For outstanding achievement and dedication.'
    _draw_wrapped_text(c, desc, WIDTH / 2, HEIGHT - 3.35 * inch,
                       WIDTH - 3.0 * inch, body_font, 12, text)

    # Signatures
    sig_y = 1.05 * inch
    c.setStrokeColor(text)
    c.setLineWidth(1)
    c.line(1.4 * inch, sig_y + 0.15 * inch, 3.6 * inch, sig_y + 0.15 * inch)
    c.line(WIDTH - 3.6 * inch, sig_y + 0.15 * inch, WIDTH - 1.4 * inch, sig_y + 0.15 * inch)
    c.setFillColor(text)
    c.setFont(body_font, 10)
    c.drawCentredString(2.5 * inch, sig_y, 'SIGNATURE')
    c.drawCentredString(WIDTH - 2.5 * inch, sig_y, 'SIGNATURE')

    # Issued date
    c.setFont(body_font, 10)
    c.drawCentredString(WIDTH / 2, 0.65 * inch,
                        f'Issued on {cert.issued_date.strftime("%B %d, %Y")}')


LAYOUT_DRAWERS = {
    'classic': _classic_layout,
    'simple': _simple_layout,
    'modern': _modern_layout,
    'elegant': _elegant_layout,
    'sporty': _sporty_layout,
    'academic': _academic_layout,
    'premium': _premium_layout,
    'bordered': _bordered_layout,
}


def render_certificate(cert, return_buffer=False):
    _register_fonts()
    template = cert.template
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4_LANDSCAPE)
    c.setTitle(f"{cert.certificate_type} - {cert.recipient_name}")

    # Background
    c.setFillColor(colors.white)
    c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)

    drawer = LAYOUT_DRAWERS.get(template.layout, _classic_layout)
    drawer(c, cert, template)

    c.showPage()
    c.save()
    pdf = buffer.getvalue()
    buffer.close()

    if return_buffer:
        return io.BytesIO(pdf)

    filename = f"cert_{cert.id}_{cert.recipient_name.replace(' ', '_')}_{cert.issued_date}.pdf"
    cert.pdf_file.save(filename, ContentFile(pdf), save=True)
    return cert.pdf_file
