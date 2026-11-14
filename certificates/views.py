import csv
import io
import json
import os
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import openpyxl
from PIL import Image, ImageDraw, ImageFont

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.files.base import ContentFile, File
from django.http import HttpResponse, FileResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils.text import slugify

from .models import CertificateTemplate, GeneratedCertificate
from .forms import CertificateTemplateForm, _border_choices
from .fonts import FONT_CSS, FONT_CHOICES
from .generator import render_certificate

MAX_CERTIFICATE_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB
ALLOWED_CERTIFICATE_IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.heic'}


def _validate_certificate_image(file, label='Image'):
    if not file:
        return
    ext = Path(file.name).suffix.lower()
    if ext not in ALLOWED_CERTIFICATE_IMAGE_TYPES:
        raise ValueError(f'{label} must be PNG, JPEG or HEIC.')
    if file.size > MAX_CERTIFICATE_IMAGE_SIZE:
        raise ValueError(f'{label} is too large. Max size is 5MB.')


def _compress_certificate_image(file):
    file.seek(0)
    img = Image.open(file)
    if img.mode in ('RGBA', 'LA'):
        background = Image.new('RGB', img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        img = background
    elif img.mode == 'P':
        img = img.convert('RGB')
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    img.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    img.save(buffer, format='JPEG', quality=85, optimize=True)
    buffer.seek(0)
    return ContentFile(buffer.getvalue(), name=f'{uuid.uuid4().hex}.jpg')


def _ensure_default_templates():
    defaults = [
        {
            'slug': 'classic-achievement',
            'name': 'Classic Achievement',
            'layout': 'classic',
            'title': 'Certificate of Achievement',
            'subtitle': 'This certifies that',
            'primary_color': '#1a3c6c',
            'accent_color': '#c9a227',
        },
        {
            'slug': 'modern-completion',
            'name': 'Modern Completion',
            'layout': 'modern',
            'title': 'Certificate of Completion',
            'subtitle': 'Presented to',
            'primary_color': '#0f4c5c',
            'accent_color': '#e36414',
        },
        {
            'slug': 'elegant-excellence',
            'name': 'Elegant Excellence',
            'layout': 'elegant',
            'title': 'Certificate of Excellence',
            'subtitle': 'Proudly awarded to',
            'primary_color': '#1e3a5f',
            'accent_color': '#d4af37',
        },
        {
            'slug': 'sporty-participation',
            'name': 'Sporty Participation',
            'layout': 'sporty',
            'title': 'Certificate of Participation',
            'subtitle': 'Presented to',
            'primary_color': '#004d40',
            'accent_color': '#ff6f00',
        },
        {
            'slug': 'academic-honors',
            'name': 'Academic Honors',
            'layout': 'academic',
            'title': 'Certificate of Academic Honors',
            'subtitle': 'This is to certify that',
            'primary_color': '#2c3e50',
            'accent_color': '#8e44ad',
        },
        {
            'slug': 'premium-achievement',
            'name': 'Premium Achievement',
            'layout': 'premium',
            'title': 'Certificate of Achievement',
            'subtitle': 'This certificate is proudly presented to',
            'primary_color': '#002B7F',
            'accent_color': '#D4AF37',
            'font_family': 'Cinzel Decorative',
        },
    ]
    for d in defaults:
        CertificateTemplate.objects.get_or_create(slug=d['slug'], defaults=d)


def _ensure_seals():
    seals_dir = os.path.join(settings.MEDIA_ROOT, 'certificates', 'seals')
    os.makedirs(seals_dir, exist_ok=True)
    if [f for f in os.listdir(seals_dir) if f.endswith('.png')]:
        return
    font_path = os.path.join(settings.BASE_DIR, 'certificates', 'static', 'certificates', 'fonts', 'CinzelDecorative-Bold.ttf')
    try:
        font = ImageFont.truetype(font_path, 32)
    except Exception:
        font = ImageFont.load_default()
    seal_specs = [
        ('seal_gold.png', '#FFD700', 'GOLD'),
        ('seal_silver.png', '#C0C0C0', 'SILVER'),
        ('seal_bronze.png', '#CD7F32', 'BRONZE'),
    ]
    for filename, color, label in seal_specs:
        img = Image.new('RGBA', (160, 160), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((8, 8, 152, 152), fill=color, outline='#1a1a1a', width=6)
        bbox = draw.textbbox((0, 0), label, font=font)
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((80 - w / 2, 80 - h / 2), label, fill='#1a1a1a', font=font)
        img.save(os.path.join(seals_dir, filename))


def _seal_choices():
    _ensure_seals()
    seals_dir = os.path.join(settings.MEDIA_ROOT, 'certificates', 'seals')
    if not os.path.isdir(seals_dir):
        return []
    files = sorted([f for f in os.listdir(seals_dir) if f.endswith('.png')])
    return [(f, f.replace('_', ' ').replace('.png', '').title()) for f in files]


def certificate_list(request):
    _ensure_default_templates()
    if request.user.is_authenticated and getattr(request.user, 'role', '') in ('ADMIN', 'TEACHER'):
        return redirect('certificates:manage_dashboard')
    if request.user.is_authenticated:
        certs = GeneratedCertificate.objects.filter(created_by__school=request.user.school)[:50]
    else:
        certs = GeneratedCertificate.objects.none()
    templates = CertificateTemplate.objects.filter(is_active=True)
    return render(request, 'certificates/list.html', {
        'certificates': certs,
        'templates': templates,
        'is_public': not request.user.is_authenticated,
    })


@login_required
def generate_simple(request):
    _ensure_default_templates()
    _ensure_seals()
    templates = CertificateTemplate.objects.filter(is_active=True)
    if request.method == 'POST':
        template_id = request.POST.get('template')
        cert_image = request.FILES.get('certificate_image')
        cert_border = request.FILES.get('certificate_border')

        try:
            _validate_certificate_image(cert_image, 'Certificate image')
            _validate_certificate_image(cert_border, 'Certificate border')
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('certificates:generate_simple')

        if cert_image:
            cert_image = _compress_certificate_image(cert_image)
        if cert_border:
            cert_border = _compress_certificate_image(cert_border)

        recipient = request.POST.get('recipient_name', '').strip()
        cert_type = request.POST.get('certificate_type', '').strip()
        description = request.POST.get('description', '').strip()
        additional = request.POST.get('additional_line', '').strip()
        issued_date = request.POST.get('issued_date') or datetime.today().strftime('%Y-%m-%d')
        title = request.POST.get('title')
        subtitle = request.POST.get('subtitle')
        primary_color = request.POST.get('primary_color')
        accent_color = request.POST.get('accent_color')
        font_family = request.POST.get('font_family')
        seal_select = request.POST.get('seal_select', '').strip()
        show_seal = bool(seal_select)
        signatory_name = request.POST.get('signatory_name')
        signatory_title = request.POST.get('signatory_title')

        if not recipient:
            messages.error(request, 'Recipient name is required.')
            return redirect('certificates:generate_simple')

        base_template = get_object_or_404(CertificateTemplate, id=template_id, is_active=True)
        unique = uuid.uuid4().hex[:8]
        template = CertificateTemplate.objects.create(
            name=f'Custom {base_template.name} {unique}',
            slug=slugify(f'custom-{unique}-{base_template.name}')[:50] or f'custom-{unique}',
            layout='simple',
            border=base_template.border,
            logo=base_template.logo,
            title=title.strip() if title else base_template.title,
            subtitle=subtitle.strip() if subtitle is not None else base_template.subtitle,
            primary_color=primary_color.strip() if primary_color else base_template.primary_color,
            accent_color=accent_color.strip() if accent_color else base_template.accent_color,
            font_family=font_family.strip() if font_family else base_template.font_family,
            show_seal=show_seal,
            signatory_name=signatory_name.strip() if signatory_name is not None else base_template.signatory_name,
            signatory_title=signatory_title.strip() if signatory_title is not None else base_template.signatory_title,
            is_active=False,
        )
        cert_border_select = request.POST.get('certificate_border_select')
        cert = GeneratedCertificate.objects.create(
            template=template,
            image=cert_image,
            border=cert_border,
            seal=f'certificates/seals/{seal_select}' if seal_select else '',
            recipient_name=recipient,
            certificate_type=cert_type or template.title,
            description=description,
            additional_line=additional,
            issued_date=issued_date,
            created_by=request.user,
        )
        if not cert_border and cert_border_select:
            cert.border = f'certificates/borders/{cert_border_select}'
            cert.save()
        cert.refresh_from_db()
        render_certificate(cert)
        messages.success(request, f'Certificate generated for {recipient}.')
        return redirect('certificates:download', cert_id=cert.id)

    templates_data = {
        t.id: {
            'name': t.name,
            'title': t.title,
            'subtitle': t.subtitle,
            'layout': 'simple',
            'primary_color': t.primary_color,
            'accent_color': t.accent_color,
            'font_family': t.font_family,
            'border': t.border.name if t.border else '',
            'show_seal': t.show_seal,
            'signatory_name': t.signatory_name or '',
            'signatory_title': t.signatory_title or '',
        }
        for t in templates
    }
    border_files = [f for f, _ in _border_choices()[1:]]
    seal_choices = _seal_choices()
    return render(request, 'certificates/generate_simple.html', {
        'templates': templates,
        'templates_json': json.dumps(templates_data),
        'font_css_json': json.dumps(FONT_CSS),
        'font_choices': FONT_CHOICES,
        'today': datetime.today().strftime('%Y-%m-%d'),
        'border_files': border_files,
        'border_files_json': json.dumps(border_files),
        'seal_choices': seal_choices,
    })



def _read_names_from_xlsx(xlsx_file):
    names = []
    wb = openpyxl.load_workbook(xlsx_file)
    ws = wb.active
    for row in ws.iter_rows():
        cell = row[0]
        if cell.value:
            names.append(str(cell.value).strip())
    return names


def _read_names_from_csv(csv_file):
    names = []
    decoded = io.TextIOWrapper(csv_file.file, encoding='utf-8')
    reader = csv.reader(decoded)
    for row in reader:
        if row:
            names.append(row[0].strip())
    return names


def _extract_images_zip(images_zip):
    """Extract images from a zip, return relative paths from MEDIA_ROOT."""
    job_id = str(uuid.uuid4())
    target_dir = Path(settings.MEDIA_ROOT) / 'certificates' / 'bulk' / job_id
    target_dir.mkdir(parents=True, exist_ok=True)
    image_files = []
    with zipfile.ZipFile(images_zip, 'r') as z:
        for member in z.infolist():
            if member.is_dir():
                continue
            lower = member.filename.lower()
            if lower.endswith(('.png', '.jpg', '.jpeg')):
                z.extract(member, target_dir)
                abs_path = target_dir / member.filename
                rel = os.path.relpath(abs_path, settings.MEDIA_ROOT).replace('\\', '/')
                image_files.append(rel)
    return job_id, image_files


def _bulk_preview_session(request, job_id, payload):
    request.session.setdefault('bulk_jobs', {})
    request.session['bulk_jobs'][job_id] = payload
    request.session.modified = True


@login_required
def generate_bulk(request):
    _ensure_default_templates()
    templates = CertificateTemplate.objects.filter(is_active=True)
    if request.method == 'POST':
        action = request.POST.get('action', 'generate')
        template_id = request.POST.get('template')
        cert_image = request.FILES.get('certificate_image')
        cert_border = request.FILES.get('certificate_border')
        cert_border_select = request.POST.get('certificate_border_select')
        cert_type = request.POST.get('certificate_type', '').strip()
        description = request.POST.get('description', '').strip()
        additional = request.POST.get('additional_line', '').strip()
        issued_date = request.POST.get('issued_date') or datetime.today().strftime('%Y-%m-%d')
        bulk_text = request.POST.get('bulk_data', '').strip()
        csv_file = request.FILES.get('csv_file')
        xlsx_file = request.FILES.get('xlsx_file')
        images_zip = request.FILES.get('images_zip')

        image_bytes = cert_image.read() if cert_image else None
        image_name = cert_image.name if cert_image else None
        if cert_border:
            border_bytes = cert_border.read()
            border_name = cert_border.name
        elif cert_border_select:
            border_path = Path(settings.MEDIA_ROOT) / 'certificates' / 'borders' / cert_border_select
            with open(border_path, 'rb') as f:
                border_bytes = f.read()
                border_name = cert_border_select
        else:
            border_bytes = None
            border_name = None

        names = []
        if xlsx_file:
            names = _read_names_from_xlsx(xlsx_file)
        elif csv_file:
            names = _read_names_from_csv(csv_file)
        elif bulk_text:
            names = [n.strip() for n in bulk_text.replace('\r', '\n').split('\n') if n.strip()]

        if not names:
            messages.error(request, 'Please enter at least one recipient or upload a CSV/XLSX file.')
            return redirect('certificates:generate_bulk')

        # Save common logo / border bytes for later use
        shared_image = image_bytes
        shared_image_name = image_name
        shared_border = border_bytes
        shared_border_name = border_name
        image_files = []

        if images_zip and action != 'generate':
            template = get_object_or_404(CertificateTemplate, id=template_id, is_active=True)
            job_id, image_files = _extract_images_zip(images_zip)
            _bulk_preview_session(request, job_id, {
                'template_id': template_id,
                'cert_type': cert_type,
                'description': description,
                'additional': additional,
                'issued_date': issued_date,
                'names': names,
                'image_files': image_files,
                'shared_image': shared_image,
                'shared_image_name': shared_image_name,
                'shared_border': shared_border,
                'shared_border_name': shared_border_name,
            })
            mappings = []
            for i, name in enumerate(names):
                img = image_files[i] if i < len(image_files) else None
                mappings.append({'name': name, 'image': img})
            return render(request, 'certificates/generate_bulk_preview.html', {
                'job_id': job_id,
                'template': template,
                'mappings': mappings,
            })

        # No images zip: ensure the template is loaded for direct generation
        template = get_object_or_404(CertificateTemplate, id=template_id, is_active=True)

        if action == 'generate':
            job_id = request.POST.get('job_id')
            job = request.session.get('bulk_jobs', {}).get(job_id)
            if not job:
                messages.error(request, 'Preview session expired or missing. Please upload again.')
                return redirect('certificates:generate_bulk')
            names = job['names']
            image_files = job['image_files']
            template = get_object_or_404(CertificateTemplate, id=int(job['template_id']), is_active=True)
            cert_type = job['cert_type']
            description = job['description']
            additional = job['additional']
            issued_date = job['issued_date']
            shared_image = job['shared_image']
            shared_image_name = job['shared_image_name']
            shared_border = job['shared_border']
            shared_border_name = job['shared_border_name']
            request.session['bulk_jobs'].pop(job_id, None)
            request.session.modified = True

        generated = []
        for i, name in enumerate(names):
            cert = GeneratedCertificate.objects.create(
                template=template,
                border=ContentFile(shared_border, name=shared_border_name) if shared_border else None,
                recipient_name=name,
                certificate_type=cert_type or template.title,
                description=description,
                additional_line=additional,
                issued_date=issued_date,
                created_by=request.user,
            )

            # Use per-recipient image from zip, falling back to the shared certificate image
            if image_files and i < len(image_files):
                image_path = Path(settings.MEDIA_ROOT) / image_files[i]
                if image_path.exists():
                    with open(image_path, 'rb') as f:
                        cert.image.save(image_path.name, File(f), save=True)
            elif shared_image:
                cert.image.save(shared_image_name, ContentFile(shared_image, name=shared_image_name), save=True)

            cert.refresh_from_db()
            render_certificate(cert)
            generated.append(cert)

        # Clean up extracted bulk images
        if images_zip and action == 'generate':
            job_id = request.POST.get('job_id')
            if job_id:
                bulk_dir = Path(settings.MEDIA_ROOT) / 'certificates' / 'bulk' / job_id
                if bulk_dir.exists():
                    import shutil
                    shutil.rmtree(bulk_dir)

        if len(generated) == 1:
            return redirect('certificates:download', cert_id=generated[0].id)

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            for cert in generated:
                if cert.pdf_file:
                    zf.writestr(cert.pdf_file.name.split('/')[-1], cert.pdf_file.read())
        zip_buffer.seek(0)
        response = HttpResponse(zip_buffer, content_type='application/zip')
        response['Content-Disposition'] = 'attachment; filename="certificates_bulk.zip"'
        return response

    templates_data = {
        t.id: {
            'name': t.name,
            'title': t.title,
            'subtitle': t.subtitle,
            'layout': t.layout,
            'primary_color': t.primary_color,
            'accent_color': t.accent_color,
            'font_family': t.font_family,
            'border': t.border.name if t.border else '',
        }
        for t in templates
    }
    border_files = [f for f, _ in _border_choices()[1:]]
    return render(request, 'certificates/generate_bulk.html', {
        'templates': templates,
        'templates_json': json.dumps(templates_data),
        'font_css_json': json.dumps(FONT_CSS),
        'today': datetime.today().strftime('%Y-%m-%d'),
        'border_files': border_files,
        'border_files_json': json.dumps(border_files),
    })


@login_required
def download_certificate(request, cert_id):
    cert = get_object_or_404(GeneratedCertificate, id=cert_id, created_by__school=request.user.school)
    from portal.payments import pdf_gate_school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    if not cert.pdf_file:
        render_certificate(cert)
    if cert.pdf_file:
        return FileResponse(cert.pdf_file.open(), as_attachment=True,
                            filename=f"{cert.recipient_name.replace(' ', '_')}_certificate.pdf")
    messages.error(request, 'Certificate PDF could not be generated.')
    return redirect('certificates:list')


@login_required
def preview_certificate(request, cert_id):
    cert = get_object_or_404(GeneratedCertificate, id=cert_id, created_by__school=request.user.school)
    from portal.payments import pdf_gate_school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    if not cert.pdf_file:
        render_certificate(cert)
    if cert.pdf_file:
        return FileResponse(cert.pdf_file.open(), as_attachment=False)
    return HttpResponse('Unable to generate preview.', status=500)


def template_detail(request, template_id):
    template = get_object_or_404(CertificateTemplate, id=template_id)
    if request.method == 'POST':
        if not request.user.is_authenticated:
            return redirect('portal:login')
        form = CertificateTemplateForm(request.POST, request.FILES, instance=template)
        if form.is_valid():
            template = form.save()
            selected_border = request.POST.get('border_select')
            if selected_border and not form.cleaned_data.get('border'):
                template.border.name = f'certificates/borders/{selected_border}'
                template.save()
            messages.success(request, f'Template "{template.name}" updated successfully.')
            return redirect('certificates:template_detail', template_id=template.id)
    else:
        form = CertificateTemplateForm(instance=template)
    css_family, css_style, css_weight = FONT_CSS.get(template.font_family, FONT_CSS['Helvetica'])
    return render(request, 'certificates/template_detail.html', {
        'template': template,
        'form': form,
        'font_css_family': css_family,
        'font_css_style': css_style,
        'font_css_weight': css_weight,
        'font_css_json': json.dumps(FONT_CSS),
    })
