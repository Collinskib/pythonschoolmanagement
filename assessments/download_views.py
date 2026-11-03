"""
Paper & scheme downloads (blueprint phase 3 / Flowchart B): teacher picks
paper/scheme/both, PDF or Word, colour or grayscale — the file is generated
with the locked header, paper code, QR check and, for schemes, a licence
watermark. Every download is logged for leak tracing.
"""
import io
import zipfile

from django.contrib import messages
from django.db.models import Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.views import staff_required

from .models import AssessmentPaper, PaperDownload
from .pdfgen import (
    build_paper_docx, build_paper_pdf, build_scheme_docx, build_scheme_pdf,
    verify_path,
)


def _teacher_name(user):
    profile = getattr(user, 'teacher_profile', None)
    if profile:
        return f'{profile.first_name} {profile.last_name}'.strip()
    return user.get_full_name() or user.username


def _verify_url(request, paper):
    return request.build_absolute_uri(verify_path(request.user.school, paper))


def _generate(paper, school, request, kind, fmt, grayscale, download):
    """Return (filename, content_type, bytes)."""
    verify_url = _verify_url(request, paper)
    teacher = _teacher_name(request.user)
    base = paper.paper_code or f'paper-{paper.pk}'

    def paper_bytes():
        if fmt == 'PDF':
            return build_paper_pdf(paper, school, verify_url, grayscale), 'application/pdf', f'{base}.pdf'
        return build_paper_docx(paper, school, verify_url, grayscale), \
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document', f'{base}.docx'

    def scheme_bytes():
        if fmt == 'PDF':
            return build_scheme_pdf(paper, school, verify_url, teacher,
                                    download.watermark_id, grayscale), \
                'application/pdf', f'{base}-MS.pdf'
        return build_scheme_docx(paper, school, verify_url, teacher,
                                 download.watermark_id, grayscale), \
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document', f'{base}-MS.docx'

    if kind == 'PAPER':
        data, ctype, fname = paper_bytes()
        return fname, ctype, data
    if kind == 'SCHEME':
        data, ctype, fname = scheme_bytes()
        return fname, ctype, data

    # BOTH → zip with both files
    pdata, _, pfname = paper_bytes()
    sdata, _, sfname = scheme_bytes()
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(pfname, pdata)
        z.writestr(sfname, sdata)
    return f'{base}-pack.zip', 'application/zip', zbuf.getvalue()


@staff_required
def paper_download_options(request, pk):
    paper = get_object_or_404(
        AssessmentPaper.objects.select_related('subject', 'grade'),
        pk=pk, school=request.user.school,
    )
    return render(request, 'assessments/paper_download.html', {
        'active': 'assessments', 'paper': paper,
        'licensed': request.user.school.is_paid,
    })


@require_POST
@staff_required
def paper_download(request, pk):
    school = request.user.school
    # Blueprint licence/quota check (Flowchart B step 5): branded downloads
    # are a Pro feature; unpaid schools keep everything else.
    if not school.is_paid:
        messages.error(request, 'Branded paper downloads are a Pro feature — ask your administrator about upgrading.')
        return redirect('assessments:paper_download', pk=pk)
    paper = get_object_or_404(
        AssessmentPaper.objects.select_related('subject', 'grade')
        .prefetch_related('sections__items__question'),
        pk=pk, school=school,
    )
    kind = request.POST.get('kind')
    fmt = request.POST.get('format')
    grayscale = bool(request.POST.get('grayscale'))
    if kind not in PaperDownload.Kind.values or fmt not in PaperDownload.Format.values:
        messages.error(request, 'Choose what to download and a format.')
        return redirect('assessments:paper_download', pk=pk)

    download = PaperDownload.objects.create(
        school=request.user.school, paper=paper, user=request.user,
        kind=kind, format=fmt, grayscale=grayscale,
        watermark_id=PaperDownload.new_watermark_id(),
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    log_activity(
        request, f'Downloaded {download.get_kind_display()} for {paper.paper_code}',
        details=f'{fmt}{" grayscale" if grayscale else ""} · watermark {download.watermark_id}',
    )
    filename, ctype, data = _generate(paper, request.user.school, request, kind, fmt, grayscale, download)
    return FileResponse(io.BytesIO(data), as_attachment=True, filename=filename, content_type=ctype)


def verify_paper(request, school_code, paper_code):
    """Public QR landing — confirms a paper is genuine without exposing content."""
    paper = get_object_or_404(
        AssessmentPaper.objects.select_related('subject', 'grade', 'school'),
        paper_code=paper_code, school__code__iexact=school_code,
    )
    return render(request, 'assessments/verify.html', {'paper': paper})


@staff_required
def download_log(request):
    """Audit view: every paper/scheme download in this school."""
    downloads = PaperDownload.objects.filter(school=request.user.school).select_related(
        'paper', 'user',
    )
    if request.GET.get('paper'):
        downloads = downloads.filter(paper_id=request.GET['paper'])
    papers = AssessmentPaper.objects.filter(school=request.user.school)
    return render(request, 'assessments/download_log.html', {
        'active': 'assessments', 'downloads': downloads[:300], 'papers': papers,
    })


def usage_report(request):
    """Mwalimu-team usage report across all schools (site superuser only)."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        messages.error(request, 'This report is for the Mwalimu team.')
        return redirect('portal:login')

    from django.db.models import Count, Max
    from portal.models import School
    from .models import Question

    schools = School.objects.filter(approval_status='APPROVED').annotate(
        n_papers=Count('assessmentpaper', distinct=True),
        n_downloads=Count('assessmentpaper__downloads', distinct=True),
        n_scheme_downloads=Count('assessmentpaper__downloads', distinct=True,
                                 filter=Q(assessmentpaper__downloads__kind__in=['SCHEME', 'BOTH'])),
        n_assignments=Count('assessmentpaper__assignments', distinct=True),
        n_attempts=Count('assessmentpaper__assignments__attempts', distinct=True,
                         filter=~Q(assessmentpaper__assignments__attempts__status='IN_PROGRESS')),
        last_download=Max('assessmentpaper__downloads__created_at'),
    ).order_by('-n_attempts', '-n_papers')

    central_usage = Question.objects.filter(school__isnull=True).annotate(
        used_by_schools=Count('paper_items__paper__school', distinct=True),
        times_used=Count('paper_items', distinct=True),
    ).filter(times_used__gt=0).select_related('subject', 'grade').order_by('-times_used')[:30]

    recent_downloads = PaperDownload.objects.select_related(
        'school', 'paper', 'user').order_by('-created_at')[:50]

    return render(request, 'assessments/usage_report.html', {
        'schools': schools, 'central_usage': central_usage,
        'recent_downloads': recent_downloads,
    })
