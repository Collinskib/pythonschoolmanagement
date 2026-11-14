"""Certificate Management Portal — templates, signatories, reports, audit."""
from datetime import date

import openpyxl
from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import ActivityLog
from portal.views import admin_required, staff_required

from .fonts import FONT_CHOICES
from .models import Certificate, OfficialTemplate, Signatory
from .official import SCRIPT_FONTS, render_certificate_pdf
from .portal_views import _cert_queryset, _ensure_default_templates


# --------------------------------------------------------------------------
# Templates (locked zones A–F, K — only wording/title/palette/signatories edit)
# --------------------------------------------------------------------------

@staff_required
def templates(request):
    _ensure_default_templates(request.user.school)
    all_templates = (OfficialTemplate.objects
                     .filter(school=request.user.school)
                     .annotate(n=Count('certificates'))
                     .prefetch_related('signatories'))
    return render(request, 'certificates/manage/templates.html', {
        'active': 'certificates', 'tab': 'templates', 'is_admin': request.user.role == 'ADMIN',
        'templates': all_templates,
    })


@admin_required
def template_form(request, pk=None):
    school = request.user.school
    template = (get_object_or_404(OfficialTemplate, pk=pk, school=school)
                if pk else None)
    if request.method == 'POST':
        data = {
            'name': request.POST.get('name', '').strip() or 'Untitled template',
            'category': request.POST.get('category') or OfficialTemplate.Category.ACADEMIC,
            'code': request.POST.get('code', '').strip().upper()[:3] or 'CRT',
            'title_text': request.POST.get('title_text', '').strip().upper() or 'APPRECIATION',
            'achievement_label': request.POST.get('achievement_label', '').strip(),
            'wording': request.POST.get('wording', '').strip(),
            'orientation': request.POST.get('orientation') or 'LANDSCAPE',
            'palette': request.POST.get('palette') or 'KENYA',
            'body_color': request.POST.get('body_color', '').strip(),
            'trim_color': request.POST.get('trim_color', '').strip(),
            'accent_color': request.POST.get('accent_color', '').strip(),
            'title_color': request.POST.get('title_color', '').strip(),
            'name_color': request.POST.get('name_color', '').strip() or '#B01E24',
            'title_font': request.POST.get('title_font', '').strip() or 'Times-Bold',
            'name_font': request.POST.get('name_font', '').strip() or 'Dancing Script Bold',
            'body_font': request.POST.get('body_font', '').strip() or 'Helvetica',
            'is_active': bool(request.POST.get('is_active')),
        }
        if template is None:
            template = OfficialTemplate.objects.create(school=school, **data)
        else:
            for field, value in data.items():
                setattr(template, field, value)
            template.save()
        sig_ids = [int(s) for s in request.POST.getlist('signatories') if s.isdigit()]
        template.signatories.set(
            Signatory.objects.filter(pk__in=sig_ids, school=school))
        log_activity(request, f'{"Edited" if pk else "Created"} template {template.name}',
                     category='UPDATE' if pk else 'CREATE')
        messages.success(request, 'Template saved.')
        return redirect('certificates:manage_templates')
    signatories = Signatory.objects.filter(school=school, active=True)
    return render(request, 'certificates/manage/template_form.html', {
        'active': 'certificates', 'tab': 'templates', 'is_admin': True,
        'template': template, 'signatories': signatories,
        'categories': OfficialTemplate.Category.choices,
        'palettes': OfficialTemplate.Palette.choices,
        'orientations': OfficialTemplate.Orientation.choices,
        'font_choices': FONT_CHOICES,
        'name_font_choices': [(f, f) for f in SCRIPT_FONTS],
    })


@staff_required
def template_preview(request, pk):
    """Sample render of the locked layout with dummy content."""
    template = get_object_or_404(OfficialTemplate, pk=pk, school=request.user.school)
    return _render_template_sample(request, template)


@require_POST
@staff_required
def template_preview_draft(request):
    """Live-preview a template's theme/fonts without saving."""
    template = OfficialTemplate(
        school=request.user.school,
        name='preview',
        category=request.POST.get('category') or 'ACADEMIC',
        code=request.POST.get('code', 'CRT')[:3] or 'CRT',
        title_text=request.POST.get('title_text', 'APPRECIATION') or 'APPRECIATION',
        achievement_label=request.POST.get('achievement_label', ''),
        wording=request.POST.get('wording', ''),
        orientation=request.POST.get('orientation') or 'LANDSCAPE',
        palette=request.POST.get('palette') or 'KENYA',
        body_color=request.POST.get('body_color', '').strip(),
        trim_color=request.POST.get('trim_color', '').strip(),
        accent_color=request.POST.get('accent_color', '').strip(),
        title_color=request.POST.get('title_color', '').strip(),
        name_color=request.POST.get('name_color', '').strip() or '#B01E24',
        title_font=request.POST.get('title_font', 'Times-Bold'),
        name_font=request.POST.get('name_font', 'Dancing Script Bold'),
        body_font=request.POST.get('body_font', 'Helvetica'),
    )
    return _render_template_sample(request, template)


def _render_template_sample(request, template):
    from portal.payments import pdf_gate_school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    sample = Certificate(
        school=request.user.school, template=template, category=template.category,
        recipient_name='Name Surname', admission_no='ADM-000',
        achievement=template.achievement_label or 'OUTSTANDING PERFORMANCE',
        award_line='the Grade 6 Academic Year',
        issue_date=date.today(),
    )
    data = render_certificate_pdf(sample, request.build_absolute_uri('/').rstrip('/'))
    return HttpResponse(data, content_type='application/pdf')


# --------------------------------------------------------------------------
# Signatories
# --------------------------------------------------------------------------

@staff_required
def signatories(request):
    edit_sig = None
    if request.GET.get('edit'):
        edit_sig = Signatory.objects.filter(
            pk=request.GET['edit'], school=request.user.school).first()
    return render(request, 'certificates/manage/signatories.html', {
        'active': 'certificates', 'tab': 'signatories',
        'is_admin': request.user.role == 'ADMIN',
        'signatories': Signatory.objects.filter(school=request.user.school),
        'edit_sig': edit_sig,
    })


@admin_required
def signatory_save(request, pk=None):
    school = request.user.school
    sig = get_object_or_404(Signatory, pk=pk, school=school) if pk else None
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        title = request.POST.get('title', '').strip()
        if not name or not title:
            messages.error(request, 'Name and title are required.')
            return redirect('certificates:manage_signatories')
        if sig is None:
            sig = Signatory(school=school)
        sig.name, sig.title = name, title
        if request.FILES.get('signature_image'):
            sig.signature_image = request.FILES['signature_image']
        sig.active = bool(request.POST.get('active', True))
        sig.save()
        log_activity(request, f'{"Edited" if pk else "Added"} signatory {name}',
                     category='UPDATE' if pk else 'CREATE')
        messages.success(request, 'Signatory saved.')
    return redirect('certificates:manage_signatories')


@require_POST
@admin_required
def signatory_toggle(request, pk):
    sig = get_object_or_404(Signatory, pk=pk, school=request.user.school)
    sig.active = not sig.active
    sig.save(update_fields=['active'])
    messages.success(request, f'{sig.name} {"activated" if sig.active else "deactivated"}.')
    return redirect('certificates:manage_signatories')


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------

def _cert_report_rows(request):
    certs = _cert_queryset(request)
    if request.GET.get('status'):
        certs = certs.filter(status=request.GET['status'])
    if request.GET.get('category'):
        certs = certs.filter(category=request.GET['category'])
    if request.GET.get('from'):
        certs = certs.filter(issue_date__gte=request.GET['from'])
    if request.GET.get('to'):
        certs = certs.filter(issue_date__lte=request.GET['to'])
    return certs


@staff_required
def reports(request):
    return render(request, 'certificates/manage/reports.html', {
        'active': 'certificates', 'tab': 'reports',
        'is_admin': request.user.role == 'ADMIN',
        'statuses': Certificate.Status.choices,
        'categories': Certificate.Category.choices,
    })


@staff_required
def report_register_xlsx(request):
    """Issuance register export (Excel) for generated certificates."""
    certs = _cert_report_rows(request)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Issuance register'
    ws.append(['Number', 'Recipient', 'Admission no', 'Class', 'Category',
               'Template', 'Status', 'Issue date', 'Collector', 'Batch'])
    for cert in certs:
        ws.append([cert.number, cert.recipient_name, cert.admission_no,
                   cert.class_label, cert.get_category_display(),
                   cert.template.name, cert.get_status_display(),
                   cert.issue_date.isoformat(), cert.collector_name,
                   f'#{cert.batch_id}' if cert.batch_id else ''])
    log_activity(request, 'Exported certificate register', category='OTHER')
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="certificate_register.xlsx"'
    wb.save(response)
    return response


@staff_required
def report_register_print(request):
    """Print-friendly issuance register (browser → PDF)."""
    return render(request, 'certificates/manage/report_print.html', {
        'certificates': _cert_report_rows(request),
        'school': request.user.school,
        'generated_at': timezone.now(),
    })


# --------------------------------------------------------------------------
# Audit log
# --------------------------------------------------------------------------

@staff_required
def audit_log(request):
    """Every certificate-portal action for this school, newest first."""
    entries = (ActivityLog.objects
               .filter(school=request.user.school)
               .filter(Q(path__icontains='/certificates/')
                       | Q(action__icontains='certificate')
                       | Q(action__icontains='signatory')
                       | Q(action__icontains='assessment record')
                       | Q(action__icontains='cohort')
                       | Q(action__icontains='discrepanc')))
    if request.GET.get('q'):
        entries = entries.filter(
            Q(action__icontains=request.GET['q'])
            | Q(details__icontains=request.GET['q'])
            | Q(actor_name__icontains=request.GET['q']))
    return render(request, 'certificates/manage/audit.html', {
        'active': 'certificates', 'tab': 'audit',
        'is_admin': request.user.role == 'ADMIN',
        'entries': entries[:400], 'f_q': request.GET.get('q', ''),
    })
