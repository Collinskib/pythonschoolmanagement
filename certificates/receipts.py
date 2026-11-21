"""Receipt, acknowledgment and license certificate generator for Mwalimu Ease admin."""
import io
import json
import os
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont
from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from reportlab.lib.pagesizes import A4, A5, portrait
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from portal.models import School, TeacherProfile, Student

RECEIPT_IMAGES = {
    'payment': 'IMG-20260811-WA0007.jpg',
    'acknowledgment': 'IMG-20260811-WA0008.jpg',
    'license': 'IMG-20260811-WA0009.jpg',
}

FONT_PATH = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
BOLD_FONT_PATH = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'

BRAND_LOGO_PATH = os.path.join(
    settings.BASE_DIR, 'static', 'icons', 'mwalimu_logo.png')

# Where the legacy navy logo sits on each scanned template (source px) and
# where the faint brand watermark is centred.
_BRAND_OVERLAY = {
    'payment': {
        'logo_box': (44, 50, 211, 236),
        'wm_center': (452, 720), 'wm_size': 540,
    },
    'acknowledgment': {
        'logo_box': (62, 52, 258, 266),
        'wm_center': (537, 700), 'wm_size': 600,
    },
    'license': {
        'logo_box': (62, 52, 258, 266),
        'wm_center': (537, 700), 'wm_size': 600,
    },
}


def _brand_logo():
    try:
        return Image.open(BRAND_LOGO_PATH).convert('RGBA')
    except Exception:
        return None


def _apply_brand_overlay(img, doc_type):
    """Swap the scanned legacy logo for the current Mwalimu Ease mark and lay
    a faint watermark across the body so it shows clearly on printouts."""
    cfg = _BRAND_OVERLAY.get(doc_type)
    logo = _brand_logo()
    if not cfg or logo is None:
        return img
    x0, y0, x1, y1 = cfg['logo_box']
    # Clear the old navy mark — the header band is plain white here.
    ImageDraw.Draw(img).rectangle([x0, y0, x1, y1], fill=(255, 255, 255))
    side = min(x1 - x0, y1 - y0) - 6
    mark = logo.resize((side, side), Image.LANCZOS)
    img.paste(mark, ((x0 + x1 - side) // 2, (y0 + y1 - side) // 2), mark)

    wm = logo.resize((cfg['wm_size'], cfg['wm_size']), Image.LANCZOS)
    faded = wm.copy()
    alpha = faded.getchannel('A').point(lambda a: int(a * 0.10))
    faded.putalpha(alpha)
    cx, cy = cfg['wm_center']
    img.paste(faded, (cx - cfg['wm_size'] // 2, cy - cfg['wm_size'] // 2), faded)
    return img


def _get_font(size, bold=False):
    path = BOLD_FONT_PATH if bold else FONT_PATH
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        try:
            return ImageFont.truetype(FONT_PATH, size)
        except Exception:
            return ImageFont.load_default()


def _load_image(doc_type):
    filename = RECEIPT_IMAGES.get(doc_type)
    if not filename:
        raise ValueError(f'Unknown document type: {doc_type}')
    path = os.path.join(settings.BASE_DIR, 'static', 'receipts', filename)
    return Image.open(path).convert('RGB')


def _draw_text(img, text, x, y, size=24, bold=False, color=(26, 35, 90), align='left'):
    draw = ImageDraw.Draw(img)
    font = _get_font(size, bold)
    if not text:
        text = ''
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    if align == 'center':
        x = x - w / 2
    elif align == 'right':
        x = x - w
    draw.text((x, y), text, font=font, fill=color)
    return img


# Coordinates are for the original scanned image sizes.
# Payment receipt (905 x 1280)
PAYMENT_FIELDS = {
    'receipt_no': (778, 302, 14, True),
    'date': (140, 351, 20, False),
    'received_from': (185, 395, 20, False),
    'school_name': (185, 441, 20, False),
    'address': (170, 486, 20, False),
    'phone': (175, 532, 20, False),
    'email': (465, 532, 20, False),
    'payment_for': (190, 579, 20, False),
    'description': (185, 626, 18, False),
    'payment_method': (730, 718, 15, False),
    'amount_in_words': (200, 765, 20, False),
    'amount': (762, 448, 24, True),
    'received_by': (160, 903, 20, False),
    'authorized_by': (715, 903, 20, False),
}

_ONES = ['', 'one', 'two', 'three', 'four', 'five', 'six', 'seven',
         'eight', 'nine', 'ten', 'eleven', 'twelve', 'thirteen',
         'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen',
         'nineteen']
_TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty',
         'seventy', 'eighty', 'ninety']


def amount_in_words(amount):
    """'Kenya shillings one hundred and ten only' — receipt wording."""
    n = int(round(float(amount)))

    def under_thousand(v):
        parts = []
        h, rem = divmod(v, 100)
        if h:
            parts.append(f'{_ONES[h]} hundred')
        if rem:
            if h:
                parts.append('and')
            if rem < 20:
                parts.append(_ONES[rem])
            else:
                t, u = divmod(rem, 10)
                parts.append(_TENS[t] + (f'-{_ONES[u]}' if u else ''))
        return ' '.join(parts)

    if n <= 0:
        return 'Kenya shillings zero only'
    parts = []
    millions, rem = divmod(n, 1_000_000)
    thousands, rest = divmod(rem, 1_000)
    if millions:
        parts.append(f'{under_thousand(millions)} million')
    if thousands:
        parts.append(f'{under_thousand(thousands)} thousand')
    if rest:
        parts.append(under_thousand(rest))
    return 'Kenya shillings ' + ' '.join(parts) + ' only'


# Acknowledgment note (1074 x 1280)
ACKNOWLEDGMENT_FIELDS = {
    'date': (165, 387, 20, False),
    'received_from': (170, 479, 20, False),
    'school_name': (195, 532, 20, False),
    'payment_for': (195, 585, 20, False),
    'amount': (300, 639, 20, False),
    'payment_method': (215, 692, 20, False),
    'received_by': (190, 881, 20, False),
    'authorized_by': (855, 881, 20, False),
}

# Certificate of license (1074 x 1280)
LICENSE_FIELDS = {
    'school_name': (537, 420, 30, True),
    'reg_no': (537, 470, 20, False),
    'license_key': (300, 545, 20, False),
    'license_type': (720, 545, 20, False),
    'issue_date': (300, 585, 20, False),
    'expiry_date': (720, 585, 20, False),
    'max_users': (300, 625, 20, False),
    'max_students': (720, 625, 20, False),
    'max_teachers': (300, 665, 20, False),
    'status': (720, 665, 20, False),
    'date_of_issue': (720, 895, 20, False),
}

FIELDS_CONFIG = {
    'payment': {
        'title': 'Payment Receipt',
        'fields': [
            ('receipt_no', 'Receipt No.', 'text'),
            ('date', 'Date', 'date'),
            ('received_from', 'Received From', 'text'),
            ('school_name', 'School Name', 'text'),
            ('address', 'Address', 'text'),
            ('phone', 'Phone', 'text'),
            ('email', 'Email', 'text'),
            ('payment_for', 'Payment For', 'text'),
            ('description', 'Description', 'textarea'),
            ('payment_method', 'Payment Method', 'text'),
            ('amount', 'Amount (KSh)', 'text'),
            ('amount_in_words', 'Amount in Words', 'text'),
            ('received_by', 'Received By', 'text'),
            ('authorized_by', 'Authorized By', 'text'),
        ],
    },
    'acknowledgment': {
        'title': 'Acknowledgment Note',
        'fields': [
            ('date', 'Date', 'date'),
            ('received_from', 'Received From (Payer)', 'text'),
            ('school_name', 'School Name', 'text'),
            ('payment_for', 'Payment For', 'text'),
            ('amount', 'Amount Received (KSh)', 'text'),
            ('payment_method', 'Payment Method', 'text'),
            ('received_by', 'Received By', 'text'),
            ('authorized_by', 'Authorized By', 'text'),
        ],
    },
    'license': {
        'title': 'Certificate of License',
        'fields': [
            ('school_name', 'Certified School / Organization', 'text'),
            ('reg_no', 'Registration No.', 'text'),
            ('license_key', 'License Key', 'text'),
            ('license_type', 'License Type', 'text'),
            ('issue_date', 'Issue Date', 'date'),
            ('expiry_date', 'Expiry Date', 'date'),
            ('max_users', 'Max Users', 'text'),
            ('max_students', 'Max Students', 'text'),
            ('max_teachers', 'Max Teachers', 'text'),
            ('status', 'Status', 'text'),
            ('date_of_issue', 'Date of Issue', 'date'),
        ],
    },
}


# CSS overlay positions (px on original image). The form view converts these to percentages.
CSS_ORIGINS = {
    'payment': {
        'image': 'IMG-20260811-WA0007.jpg',
        'width': 905,
        'height': 1280,
        'fields': {
            'receipt_no': {'x': 795, 'y': 312, 'size': 14, 'bold': True, 'width': 100},
            'date': {'x': 140, 'y': 367, 'size': 20, 'width': 260},
            'received_from': {'x': 185, 'y': 411, 'size': 20, 'width': 480},
            'school_name': {'x': 185, 'y': 457, 'size': 20, 'width': 480},
            'address': {'x': 170, 'y': 502, 'size': 20, 'width': 500},
            'phone': {'x': 175, 'y': 550, 'size': 20, 'width': 240},
            'email': {'x': 465, 'y': 550, 'size': 20, 'width': 220},
            'payment_for': {'x': 190, 'y': 595, 'size': 20, 'width': 480},
            'description': {'x': 185, 'y': 640, 'size': 18, 'width': 480},
            'payment_method': {'x': 745, 'y': 729, 'size': 15, 'width': 140},
            'amount_in_words': {'x': 200, 'y': 781, 'size': 20, 'width': 500},
            'amount': {'x': 762, 'y': 474, 'size': 24, 'bold': True, 'width': 130},
            'received_by': {'x': 160, 'y': 903, 'size': 20, 'width': 240},
            'authorized_by': {'x': 715, 'y': 903, 'size': 20, 'width': 200},
        },
    },
    'acknowledgment': {
        'image': 'IMG-20260811-WA0008.jpg',
        'width': 1074,
        'height': 1280,
        'fields': {
            'date': {'x': 165, 'y': 387, 'size': 20, 'width': 260},
            'received_from': {'x': 170, 'y': 479, 'size': 20, 'width': 600},
            'school_name': {'x': 195, 'y': 532, 'size': 20, 'width': 600},
            'payment_for': {'x': 195, 'y': 585, 'size': 20, 'width': 600},
            'amount': {'x': 300, 'y': 639, 'size': 20, 'width': 500},
            'payment_method': {'x': 215, 'y': 692, 'size': 20, 'width': 600},
            'received_by': {'x': 190, 'y': 881, 'size': 20, 'width': 280},
            'authorized_by': {'x': 855, 'y': 881, 'size': 20, 'width': 280},
        },
    },
    'license': {
        'image': 'IMG-20260811-WA0009.jpg',
        'width': 1074,
        'height': 1280,
        'fields': {
            'school_name': {'x': 537, 'y': 380, 'size': 30, 'bold': True, 'align': 'center', 'width': 500},
            'reg_no': {'x': 537, 'y': 430, 'size': 20, 'align': 'center', 'width': 500},
            'license_key': {'x': 300, 'y': 549, 'size': 20, 'width': 240},
            'license_type': {'x': 720, 'y': 549, 'size': 20, 'width': 240},
            'issue_date': {'x': 300, 'y': 595, 'size': 20, 'width': 240},
            'expiry_date': {'x': 720, 'y': 595, 'size': 20, 'width': 240},
            'max_users': {'x': 300, 'y': 652, 'size': 20, 'width': 240},
            'max_students': {'x': 720, 'y': 652, 'size': 20, 'width': 240},
            'max_teachers': {'x': 300, 'y': 720, 'size': 20, 'width': 240},
            'status': {'x': 720, 'y': 720, 'size': 20, 'width': 240},
            'date_of_issue': {'x': 720, 'y': 860, 'size': 20, 'width': 240},
        },
    },
}


def _css_positions(doc_type):
    origin = CSS_ORIGINS[doc_type]
    positions = {}
    for key, data in origin['fields'].items():
        positions[key] = {
            'top': data['y'] / origin['height'] * 100,
            'left': data['x'] / origin['width'] * 100,
            'width': data.get('width', 300) / origin['width'] * 100,
            'font_size': data.get('size', 22) / origin['width'] * 100,
            'bold': data.get('bold', False),
            'align': data.get('align', 'left'),
        }
    return positions


def _fill_payment(img, data, positions=None):
    positions = positions or {}
    for key, (x, y, size, bold) in PAYMENT_FIELDS.items():
        text = data.get(key, '') or ''
        if key in positions:
            x, y = positions[key]
        align = 'center' if key == 'amount' else 'left'
        _draw_text(img, text, x, y, size=size, bold=bold, align=align)


def _fill_acknowledgment(img, data, positions=None):
    positions = positions or {}
    for key, (x, y, size, bold) in ACKNOWLEDGMENT_FIELDS.items():
        text = data.get(key, '') or ''
        if key in positions:
            x, y = positions[key]
        _draw_text(img, text, x, y, size=size, bold=bold, align='left')


def _fill_license(img, data, positions=None):
    positions = positions or {}
    for key, (x, y, size, bold) in LICENSE_FIELDS.items():
        text = data.get(key, '') or ''
        if key in positions:
            x, y = positions[key]
        align = 'center' if key in ('school_name', 'reg_no') else 'left'
        _draw_text(img, text, x, y, size=size, bold=bold, align=align)


def generate_document_image(doc_type, data, positions=None):
    img = _load_image(doc_type)
    img = _apply_brand_overlay(img, doc_type)
    if doc_type == 'payment':
        _fill_payment(img, data, positions=positions)
    elif doc_type == 'acknowledgment':
        _fill_acknowledgment(img, data, positions=positions)
    elif doc_type == 'license':
        _fill_license(img, data, positions=positions)
    return img


def _pdf_buffer_for_image(img, page_size):
    """Fit an RGB image onto a portrait PDF page, centered and scaled."""
    page_w, page_h = page_size
    img_w, img_h = img.size
    scale = min(page_w / img_w, page_h / img_h)
    draw_w = img_w * scale
    draw_h = img_h * scale
    x = (page_w - draw_w) / 2
    y = (page_h - draw_h) / 2

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=portrait(page_size))
    c.drawImage(ImageReader(img), x, y, width=draw_w, height=draw_h)
    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer


def generate_document_pdf(doc_type, data, positions=None):
    img = generate_document_image(doc_type, data, positions=positions)
    # Payment receipts print on one A5 page; notes and licenses stay A4.
    page_size = A5 if doc_type == 'payment' else A4
    return _pdf_buffer_for_image(img, page_size)


def _collect_data(doc_type, request):
    keys = [k for k, _, _ in FIELDS_CONFIG[doc_type]['fields']]
    return {k: (request.POST.get(k, '') or '').strip() for k in keys}


def _collect_positions(doc_type, request):
    raw = request.POST.get('positions', '')
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    valid = {}
    valid_keys = {k for k, _, _ in FIELDS_CONFIG[doc_type]['fields']}
    for key, value in payload.items():
        if key not in valid_keys or not isinstance(value, dict):
            continue
        try:
            x = float(value['x'])
            y = float(value['y'])
            valid[key] = (x, y)
        except (KeyError, TypeError, ValueError):
            continue
    return valid if valid else None


@staff_member_required
def receipt_form(request, doc_type):
    if doc_type not in FIELDS_CONFIG:
        raise Http404
    origin = CSS_ORIGINS[doc_type]
    schools = []
    for s in School.objects.all():
        schools.append({
            'id': s.id,
            'name': s.name,
            'code': s.code,
            'address': s.address,
            'phone': s.phone,
            'recovery_email': s.recovery_email,
            'max_teachers': TeacherProfile.objects.filter(school=s).count(),
            'max_students': Student.objects.filter(school=s).count(),
        })
    context = {
        'doc_type': doc_type,
        'config': FIELDS_CONFIG[doc_type],
        'schools_json': json.dumps(schools),
        'schools': schools,
        'today': datetime.today().strftime('%Y-%m-%d'),
        'bg_image': f"{settings.STATIC_URL}receipts/{origin['image']}",
        'img_width': origin['width'],
        'img_height': origin['height'],
        'css_positions': _css_positions(doc_type),
        'download_url': reverse('admin:cert_receipt_download', args=[doc_type]),
    }
    return render(request, 'admin/certificates/receiptsindex/receipt_form.html', context)


@staff_member_required
def receipt_preview(request, doc_type):
    if doc_type not in FIELDS_CONFIG:
        raise Http404
    data = _collect_data(doc_type, request)
    img = generate_document_image(doc_type, data)
    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    return HttpResponse(buffer.getvalue(), content_type='image/png')


@staff_member_required
def receipt_download(request, doc_type):
    if doc_type not in FIELDS_CONFIG:
        raise Http404
    data = _collect_data(doc_type, request)
    positions = _collect_positions(doc_type, request)
    pdf = generate_document_pdf(doc_type, data, positions=positions)
    filename = f"{doc_type}_document_{datetime.today().strftime('%Y%m%d_%H%M%S')}.pdf"
    return HttpResponse(
        pdf.getvalue(),
        content_type='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
