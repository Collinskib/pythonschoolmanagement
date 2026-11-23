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

# The templates are built on the official Mwalimu Ease letterhead — logo,
# brand artwork and faint watermark are baked into the images themselves,
# so no runtime overlay is needed.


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


# Coordinates are for the letterhead-based template images (904 x 1280).
# Payment receipt
PAYMENT_FIELDS = {
    'receipt_no': (777, 302, 14, True),
    'date': (140, 351, 20, False),
    'received_from': (185, 395, 20, False),
    'school_name': (185, 441, 20, False),
    'address': (170, 486, 20, False),
    'phone': (175, 532, 20, False),
    'email': (464, 532, 20, False),
    'payment_for': (190, 579, 20, False),
    'description': (185, 626, 18, False),
    'payment_method': (729, 718, 15, False),
    'amount_in_words': (200, 764, 20, False),
    'amount': (761, 448, 24, True),
    'received_by': (160, 902, 20, False),
    'authorized_by': (714, 902, 20, False),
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


# Acknowledgment note (904 x 1280 letterhead template)
ACKNOWLEDGMENT_FIELDS = {
    'date': (139, 352, 17, False),
    'received_from': (143, 429, 17, False),
    'school_name': (164, 474, 17, False),
    'payment_for': (164, 518, 17, False),
    'amount': (253, 564, 17, False),
    'payment_method': (181, 608, 17, False),
    'received_by': (160, 767, 17, False),
    'authorized_by': (720, 767, 17, False),
}

# Certificate of license (904 x 1280 letterhead template)
LICENSE_FIELDS = {
    'school_name': (452, 499, 25, True),
    'reg_no': (433, 543, 15, False),
    'license_key': (231, 674, 17, False),
    'license_type': (610, 674, 17, False),
    'issue_date': (231, 712, 17, False),
    'expiry_date': (610, 712, 17, False),
    'max_users': (231, 749, 17, False),
    'max_students': (610, 749, 17, False),
    'max_teachers': (231, 788, 17, False),
    'status': (610, 788, 17, False),
    'date_of_issue': (657, 873, 17, False),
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


# CSS overlay positions (px on the letterhead template images). The form
# view converts these to percentages.
CSS_ORIGINS = {
    'payment': {
        'image': 'IMG-20260811-WA0007.jpg',
        'width': 904,
        'height': 1280,
        'fields': {
            'receipt_no': {'x': 794, 'y': 312, 'size': 14, 'bold': True, 'width': 100},
            'date': {'x': 140, 'y': 367, 'size': 20, 'width': 260},
            'received_from': {'x': 185, 'y': 411, 'size': 20, 'width': 479},
            'school_name': {'x': 185, 'y': 457, 'size': 20, 'width': 479},
            'address': {'x': 170, 'y': 502, 'size': 20, 'width': 499},
            'phone': {'x': 175, 'y': 550, 'size': 20, 'width': 240},
            'email': {'x': 464, 'y': 550, 'size': 20, 'width': 220},
            'payment_for': {'x': 190, 'y': 595, 'size': 20, 'width': 479},
            'description': {'x': 185, 'y': 640, 'size': 18, 'width': 479},
            'payment_method': {'x': 744, 'y': 728, 'size': 15, 'width': 140},
            'amount_in_words': {'x': 200, 'y': 780, 'size': 20, 'width': 499},
            'amount': {'x': 761, 'y': 474, 'size': 24, 'bold': True, 'width': 130},
            'received_by': {'x': 160, 'y': 902, 'size': 20, 'width': 240},
            'authorized_by': {'x': 714, 'y': 902, 'size': 20, 'width': 200},
        },
    },
    'acknowledgment': {
        'image': 'IMG-20260811-WA0008.jpg',
        'width': 904,
        'height': 1280,
        'fields': {
            'date': {'x': 139, 'y': 352, 'size': 17, 'width': 219},
            'received_from': {'x': 143, 'y': 429, 'size': 17, 'width': 505},
            'school_name': {'x': 164, 'y': 474, 'size': 17, 'width': 505},
            'payment_for': {'x': 164, 'y': 518, 'size': 17, 'width': 505},
            'amount': {'x': 253, 'y': 564, 'size': 17, 'width': 421},
            'payment_method': {'x': 181, 'y': 608, 'size': 17, 'width': 505},
            'received_by': {'x': 160, 'y': 767, 'size': 17, 'width': 236},
            'authorized_by': {'x': 720, 'y': 767, 'size': 17, 'width': 236},
        },
    },
    'license': {
        'image': 'IMG-20260811-WA0009.jpg',
        'width': 904,
        'height': 1280,
        'fields': {
            'school_name': {'x': 452, 'y': 499, 'size': 25, 'bold': True, 'align': 'center', 'width': 463},
            'reg_no': {'x': 471, 'y': 543, 'size': 15, 'width': 202},
            'license_key': {'x': 231, 'y': 674, 'size': 17, 'width': 202},
            'license_type': {'x': 610, 'y': 674, 'size': 17, 'width': 202},
            'issue_date': {'x': 231, 'y': 712, 'size': 17, 'width': 202},
            'expiry_date': {'x': 610, 'y': 712, 'size': 17, 'width': 202},
            'max_users': {'x': 231, 'y': 749, 'size': 17, 'width': 202},
            'max_students': {'x': 610, 'y': 749, 'size': 17, 'width': 202},
            'max_teachers': {'x': 231, 'y': 788, 'size': 17, 'width': 202},
            'status': {'x': 610, 'y': 788, 'size': 17, 'width': 202},
            'date_of_issue': {'x': 657, 'y': 873, 'size': 17, 'width': 202},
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


# Max rendered width (px) per field, so values shrink to fit their printed
# slot instead of protruding past the letterhead's lines and boxes.
MAX_WIDTHS = {
    'payment': {
        'receipt_no': 118, 'date': 170, 'received_from': 470,
        'school_name': 470, 'address': 490, 'phone': 230,
        'email': 215, 'payment_for': 470, 'description': 480,
        'payment_method': 135, 'amount_in_words': 500,
        'amount': 120, 'received_by': 240, 'authorized_by': 195,
    },
    'acknowledgment': {
        'date': 215, 'received_from': 500, 'school_name': 500,
        'payment_for': 500, 'amount': 415, 'payment_method': 500,
        'received_by': 235, 'authorized_by': 230,
    },
    'license': {
        'school_name': 470, 'reg_no': 148, 'license_key': 190,
        'license_type': 190, 'issue_date': 190, 'expiry_date': 190,
        'max_users': 190, 'max_students': 190, 'max_teachers': 190,
        'status': 190, 'date_of_issue': 190,
    },
}


def _fit_size(img, text, size, bold, max_w):
    """Shrink the font until the text fits inside its printed slot."""
    d = ImageDraw.Draw(img)
    while size > 8 and d.textlength(text, font=_get_font(size, bold)) > max_w:
        size -= 1
    return size


def _fill_fields(img, data, fields, widths, positions, centers=()):
    positions = positions or {}
    for key, (x, y, size, bold) in fields.items():
        text = data.get(key, '') or ''
        if key in positions:
            x, y = positions[key]
        if text and key in widths:
            size = _fit_size(img, text, size, bold, widths[key])
        align = 'center' if key in centers else 'left'
        _draw_text(img, text, x, y, size=size, bold=bold, align=align)


def _fill_payment(img, data, positions=None):
    _fill_fields(img, data, PAYMENT_FIELDS, MAX_WIDTHS['payment'],
                 positions, centers=('amount',))


def _fill_acknowledgment(img, data, positions=None):
    _fill_fields(img, data, ACKNOWLEDGMENT_FIELDS,
                 MAX_WIDTHS['acknowledgment'], positions)


def _fill_license(img, data, positions=None):
    _fill_fields(img, data, LICENSE_FIELDS, MAX_WIDTHS['license'],
                 positions, centers=('school_name', 'date_of_issue'))


def generate_document_image(doc_type, data, positions=None):
    img = _load_image(doc_type)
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


def record_issued_document(doc_type, reference, label, pdf_bytes,
                           school=None, user=None):
    """Keep one saved copy per issued document in the admin records tab."""
    try:
        import re
        from django.core.files.base import ContentFile
        from .models import IssuedDocument
        obj, _ = IssuedDocument.objects.get_or_create(
            doc_type=doc_type, reference=str(reference)[:80],
            defaults={'label': str(label)[:200], 'school': school,
                      'issued_by': user})
        if label and obj.label != str(label)[:200]:
            obj.label = str(label)[:200]
        if school and not obj.school_id:
            obj.school = school
        if user and not obj.issued_by_id:
            obj.issued_by = user
        safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', str(reference))[:60]
        obj.file.save(f'{doc_type}_{safe}.pdf', ContentFile(pdf_bytes),
                      save=False)
        obj.save()
        return obj
    except Exception:
        return None


@staff_member_required
def receipt_download(request, doc_type):
    if doc_type not in FIELDS_CONFIG:
        raise Http404
    data = _collect_data(doc_type, request)
    positions = _collect_positions(doc_type, request)
    pdf = generate_document_pdf(doc_type, data, positions=positions)
    pdf_bytes = pdf.getvalue()
    stamp = datetime.today().strftime('%Y%m%d_%H%M%S')
    record_issued_document(
        doc_type,
        data.get('receipt_no') or data.get('reg_no')
        or f'manual-{doc_type}-{stamp}',
        f"{data.get('school_name') or 'Manual'} — {doc_type}",
        pdf_bytes, user=request.user)
    filename = f"{doc_type}_document_{stamp}.pdf"
    return HttpResponse(
        pdf_bytes,
        content_type='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
