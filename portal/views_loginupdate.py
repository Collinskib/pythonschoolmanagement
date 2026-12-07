"""Login Update blueprint v1.1 — PIN role portals, student portal,
Mwalimu Hub member area and public document verification."""
import contextlib
import os
import secrets

from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse, HttpResponseNotFound, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_POST

from assessments.exam_views import SESSION_SCHOOL, SESSION_STUDENT
from assessments.models import ExamAttempt, PaperAssignment
from portal.middleware import log_activity
from portal.models import OpsRole, School, Student, User, Newsletter
from portal.models_portals import (
    HubMember, HubMemberDocument, HubResource, PortalAccount, VerifyLog,
    VerifyToken, validate_pdf_upload,
)
from portal.storage_alerts import get_storage_status


# ---------------------------------------------------------------------------
# 1. PIN role portals — /portals/<role>/
# ---------------------------------------------------------------------------
PORTAL_ROLES = {
    'bursar': (OpsRole.BURSAR, 'Bursar Portal'),
    'farm-manager': (OpsRole.FARM_MANAGER, 'Farm Manager Portal'),
    'secretary': (OpsRole.SECRETARY, 'Secretary Portal'),
    'nurse': (OpsRole.NURSE, 'Nurse Portal'),
    'librarian': (OpsRole.LIBRARIAN, 'Librarian Portal'),
    'security': (OpsRole.WATCHMAN, 'Security Officer Portal'),
    'storekeeper': (OpsRole.STOREKEEPER, 'Storekeeper Portal'),
}

MAX_PIN_TRIES = 5


def module_signin(request, role):
    """School-code + username + PIN sign-in for a school-controlled portal.
    The administrator creates/disables accounts and resets PINs."""
    if role == 'student':
        return redirect('portal:student_signin')
    if role == 'hub':
        return redirect('portal:hub_landing')
    if role not in PORTAL_ROLES:
        return HttpResponseNotFound('Unknown portal.')
    ops_role, label = PORTAL_ROLES[role]

    if request.method == 'POST':
        tries = request.session.get('portal_pin_tries', 0)
        if tries >= MAX_PIN_TRIES:
            messages.error(request, 'Too many wrong attempts. Try again later or ask your administrator to reset your PIN.')
            return render(request, 'portal/module_login.html',
                          {'label': label, 'role': role, 'locked': True})

        code = (request.POST.get('school_code') or '').strip().upper()
        username = (request.POST.get('username') or '').strip()
        pin = (request.POST.get('pin') or '').strip()

        school = School.objects.filter(code__iexact=code, approval_status='APPROVED').first()
        account = None
        if school and username:
            account = (PortalAccount.objects
                       .filter(school=school, portal_role=ops_role,
                               status=PortalAccount.Status.ACTIVE,
                               user__username__iexact=username, user__is_active=True)
                       .select_related('user').first())

        if account and account.check_pin(pin):
            request.session.cycle_key()
            request.session.pop('portal_pin_tries', None)
            auth_login(request, account.user, backend='django.contrib.auth.backends.ModelBackend')
            log_activity(request, f'{label} sign-in via PIN ({account.user.username})',
                         category='AUTH')
            return redirect('staffops:dashboard')

        request.session['portal_pin_tries'] = tries + 1
        if account and account.user:
            log_activity(request, f'Failed {label} PIN sign-in ({username})', category='AUTH')
        messages.error(request, 'Wrong school code, username or PIN.')

    return render(request, 'portal/module_login.html', {
        'label': label, 'role': role,
        'tries_left': max(0, MAX_PIN_TRIES - request.session.get('portal_pin_tries', 0)),
    })


# ---------------------------------------------------------------------------
# 2. Portal account management — admin only (blueprint: system administrator
#    generates, disables and resets PINs; every change is audited).
# ---------------------------------------------------------------------------
@login_required
def portal_accounts(request):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    school = request.user.school

    if request.method == 'POST':
        role = request.POST.get('portal_role', '')
        username = (request.POST.get('username') or '').strip()
        pin = (request.POST.get('pin') or '').strip()
        if role not in OpsRole.values or not username or not pin:
            messages.error(request, 'Role, username and PIN are required.')
        elif not pin.isdigit() or not (4 <= len(pin) <= 8):
            messages.error(request, 'PIN must be 4–8 digits.')
        else:
            user = User.objects.filter(school=school, username__iexact=username).first()
            if user is None:
                user = User.objects.create(
                    school=school, username=username, role=User.Role.SUPPORT_STAFF,
                    first_name=(request.POST.get('name') or username).strip()[:60])
                user.set_unusable_password()
                user.save()
            from portal.models import SupportStaffProfile
            profile, _ = SupportStaffProfile.objects.get_or_create(
                school=school, user=user, defaults={'full_name': user.get_full_name() or username})
            profile.ops_role = role
            profile.save(update_fields=['ops_role'])
            account, _ = PortalAccount.objects.get_or_create(
                school=school, user=user, defaults={'portal_role': role, 'created_by': request.user})
            account.portal_role = role
            account.status = PortalAccount.Status.ACTIVE
            account.set_pin(pin)
            account.save()
            log_activity(request, f'Portal account issued: {username} ({role})', category='CREATE')
            messages.success(request, f'Portal account for "{username}" saved — role {dict(OpsRole.choices).get(role)}.')
        return redirect('portal:portal_accounts')

    return render(request, 'portal/portal_accounts.html', {
        'accounts': PortalAccount.objects.filter(school=school).select_related('user'),
        'ops_roles': OpsRole.choices,
        'active': 'portal_accounts',
    })


@login_required
@require_POST
def portal_account_toggle(request, pk):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    account = get_object_or_404(PortalAccount, pk=pk, school=request.user.school)
    account.status = (PortalAccount.Status.DISABLED if account.status == PortalAccount.Status.ACTIVE
                      else PortalAccount.Status.ACTIVE)
    account.save(update_fields=['status'])
    log_activity(request, f'Portal account {account.user.username} {account.status.lower()}',
                 category='UPDATE')
    messages.success(request, f"Account {account.user.username} {account.get_status_display().lower()}.")
    return redirect('portal:portal_accounts')


@login_required
@require_POST
def portal_account_reset_pin(request, pk):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    account = get_object_or_404(PortalAccount, pk=pk, school=request.user.school)
    pin = (request.POST.get('pin') or '').strip()
    if not pin.isdigit() or not (4 <= len(pin) <= 8):
        pin = f'{secrets.randbelow(9000) + 1000}'
    account.set_pin(pin)
    account.save(update_fields=['pin_hash'])
    log_activity(request, f'PIN reset for portal account {account.user.username}', category='UPDATE')
    messages.success(request, f'New PIN for {account.user.username}: {pin} — share it securely.')
    return redirect('portal:portal_accounts')


def _credential_batch(request):
    """Resolve a session-held staff PIN batch back to profiles."""
    raw = request.session.get('staff_pin_batch')
    if not raw:
        return None
    from portal.models import SupportStaffProfile
    by_id = {p.pk: p for p in SupportStaffProfile.objects
             .filter(pk__in=[r[0] for r in raw]).select_related('user')}
    return [(by_id[i], pin) for i, pin in raw if i in by_id]


@login_required
def staff_credentials(request):
    """Bulk-issue school-code + username + PIN credentials for every active
    support staff member who has an operations role (FB-2026-00091)."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    school = request.user.school
    from portal.models import SupportStaffProfile

    if request.method == 'POST':
        from assessments.models import generate_exam_pin
        generated = []  # [(profile, pin)] — shown once, never stored in plain text
        profiles = (SupportStaffProfile.objects
                    .filter(school=school, revoked_at__isnull=True)
                    .exclude(ops_role='')
                    .select_related('user'))
        with transaction.atomic():
            for profile in profiles:
                account, _ = PortalAccount.objects.get_or_create(
                    school=school, user=profile.user,
                    defaults={'portal_role': profile.ops_role, 'created_by': request.user})
                account.portal_role = profile.ops_role
                account.status = PortalAccount.Status.ACTIVE
                pin = generate_exam_pin()
                account.set_pin(pin)
                account.save()
                generated.append((profile, pin))
        if generated:
            request.session['staff_pin_batch'] = [[p.pk, pin] for p, pin in generated]
            log_activity(request, f'Staff portal credentials generated for {len(generated)} account(s)',
                         category='CREATE')
            messages.success(request, f'Credentials generated for {len(generated)} staff — print or copy them now, PINs will not be shown again.')
        else:
            messages.info(request, 'No active staff with an operations role yet — assign roles in the staff directory first.')
        return redirect(f"{reverse('portal:staff_credentials')}?show=1")

    accounts = {a.user_id: a for a in PortalAccount.objects.filter(school=school)}
    rows = [{'profile': p, 'account': accounts.get(p.user_id)}
            for p in (SupportStaffProfile.objects.filter(school=school)
                      .select_related('user').order_by('full_name'))]
    return render(request, 'portal/staff_credentials.html', {
        'rows': rows,
        'batch': _credential_batch(request) if request.GET.get('show') == '1' else None,
        'active': 'support_staff',
    })


@login_required
def staff_credentials_print(request):
    """Printable credential slips for a freshly generated staff PIN batch."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    batch = _credential_batch(request)
    if not batch:
        messages.error(request, 'No freshly generated credentials to print — generate first.')
        return redirect('portal:staff_credentials')
    request.session.pop('staff_pin_batch', None)
    return render(request, 'portal/staff_pins_print.html', {
        'rows': batch, 'school': request.user.school,
    })


# ---------------------------------------------------------------------------
# 3. Student portal — admission no + PIN (same credential as the exam portal),
#    landing page with the learner's documents, results and links.
# ---------------------------------------------------------------------------
def _learner(request):
    sid = request.session.get(SESSION_STUDENT)
    if not sid or request.session.get(SESSION_SCHOOL) is None:
        return None
    return (Student.objects.filter(pk=sid, is_alumni=False, is_removed=False)
            .select_related('school', 'grade', 'stream').first())


def _learner_required(view_func):
    def _wrapped(request, *args, **kwargs):
        if _learner(request) is None:
            return redirect('portal:student_signin')
        response = view_func(request, *args, **kwargs)
        # Learner pages and PDFs are session-scoped — never let a shared
        # browser/proxy cache hand one learner's documents to another.
        return add_never_cache_headers(response)
    return _wrapped


def student_signin(request):
    if _learner(request):
        return redirect('portal:student_home')
    if request.method == 'POST':
        code = (request.POST.get('school_code') or '').strip().upper()
        adm = (request.POST.get('admission_number') or '').strip()
        pin = (request.POST.get('pin') or '').strip()
        school = School.objects.filter(code__iexact=code, approval_status='APPROVED').first()
        student = None
        if school and adm and pin:
            student = Student.objects.filter(
                school=school, admission_number__iexact=adm, is_alumni=False, is_removed=False).first()
        if student and student.check_exam_pin(pin):
            request.session.cycle_key()
            request.session[SESSION_STUDENT] = student.pk
            request.session[SESSION_SCHOOL] = student.school_id
            return redirect('portal:student_home')
        messages.error(request, 'Wrong school code, admission number or PIN.')
    return render(request, 'portal/student_login.html')


def student_logout(request):
    request.session.pop(SESSION_STUDENT, None)
    request.session.pop(SESSION_SCHOOL, None)
    return redirect('portal:student_signin')


@_learner_required
def student_home(request):
    student = _learner(request)
    attempts = (ExamAttempt.objects
                .filter(student=student, status=ExamAttempt.Status.RELEASED)
                .select_related('assignment', 'assignment__paper')
                .order_by('-submitted_at')[:20])
    assignments = (PaperAssignment.objects
                   .filter(stream=student.stream,
                           paper__status='PUBLISHED',
                           close_at__gte=timezone.now())
                   .select_related('paper')[:10])
    newsletters = Newsletter.live_qs(student.school).filter(
        target_audience__in=(
            Newsletter.Audience.ALL, Newsletter.Audience.STUDENTS))[:5]
    return render(request, 'portal/student_home.html', {
        'student': student,
        'attempts': attempts,
        'assignments': assignments,
        'newsletters': newsletters,
    })


@_learner_required
def student_newsletter(request, pk):
    """A live student/all-audience newsletter, read inside the PIN session."""
    student = _learner(request)
    newsletter = get_object_or_404(
        Newsletter.live_qs(student.school).filter(
            target_audience__in=(
                Newsletter.Audience.ALL, Newsletter.Audience.STUDENTS)),
        pk=pk)
    from portal.models import SchoolBranding
    return render(request, 'portal/student_newsletter.html', {
        'student': student,
        'newsletter': newsletter,
        'branding': SchoolBranding.objects.filter(school=student.school).first(),
    })


# ---------------------------------------------------------------------------
# 3b. Learner documents — the student's own branded documents
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def _as_school_admin(request, school):
    """Swap in a real school admin so the branded document generators —
    which read ``request.user.school``/``.role`` and are rendered through
    template context processors that filter relations by user — run
    inside a learner PIN session. Read-only: every generator call stays a
    GET, and the original user is restored afterwards."""
    original = request.user
    request.user = (
        User.objects.filter(school=school, role=User.Role.ADMIN).first()
        or User(school=school, role=User.Role.ADMIN, username='learner-docs'))
    try:
        yield
    finally:
        request.user = original


def _learner_pdf_denied(request, student):
    """Honor the per-learner Pro paywall for PDF documents."""
    from portal.payments import uncovered_students
    if uncovered_students(student.school, [student]):
        messages.error(
            request,
            'This document needs a Pro entitlement — please ask the school office.')
        return redirect('portal:student_documents')
    return None


@_learner_required
def student_documents(request):
    """'My Documents' — everything the school has issued for this learner."""
    from certificates.models import Certificate, LeavingCertificate
    from portal.models import Assessment, ClearanceSession, Mark

    student = _learner(request)
    school = student.school

    assessments = list(
        Assessment.objects.filter(
            school=school,
            pk__in=(Mark.objects.filter(school=school, student=student)
                    .values('assessment_id')))
        .order_by('-academic_year', 'term', 'name'))
    transcript_years = sorted({a.academic_year for a in assessments}, reverse=True)

    certificates = (Certificate.objects
                    .filter(student=student, status=Certificate.Status.ISSUED)
                    .select_related('template'))
    leaving_certs = LeavingCertificate.objects.filter(
        student=student, status=LeavingCertificate.Status.ISSUED)
    clearance = (ClearanceSession.objects
                 .filter(student=student, is_deleted=False,
                         status=ClearanceSession.Status.APPROVED)
                 .order_by('-initiated_at').first())

    return render(request, 'portal/student_documents.html', {
        'student': student,
        'assessments': assessments,
        'transcript_years': transcript_years,
        'certificates': certificates,
        'leaving_certs': leaving_certs,
        'clearance': clearance,
    })


@_learner_required
def student_report(request, assessment_id):
    """The learner's own branded assessment report (report card) as HTML."""
    from portal.models import Assessment, Mark

    student = _learner(request)
    assessment = get_object_or_404(
        Assessment, pk=assessment_id, school=student.school)
    if not Mark.objects.filter(student=student, assessment=assessment).exists():
        messages.error(request, 'No report is available for that assessment yet.')
        return redirect('portal:student_documents')

    params = QueryDict(mutable=True)
    params.setlist('assessment_id', [str(assessment.pk)])
    params['student_id'] = str(student.pk)
    if student.grade_id:
        params['grade_id'] = str(student.grade_id)
    if student.stream_id:
        params['stream_id'] = str(student.stream_id)
    params['system'] = request.GET.get('system', 'CBC')
    request.GET = params

    from portal.views import generate_reports_html
    with _as_school_admin(request, student.school):
        return generate_reports_html(request)


@_learner_required
def student_transcript(request):
    """The learner's branded multi-term transcript for a chosen year."""
    student = _learner(request)
    year = request.GET.get('year') or timezone.now().year

    params = QueryDict(mutable=True)
    params['year'] = str(year)
    params['student_id'] = str(student.pk)
    params['system'] = 'CBC'
    request.GET = params

    from portal.views import transcripts_html_view
    with _as_school_admin(request, student.school):
        return transcripts_html_view(request)


@_learner_required
def student_progress_pdf(request):
    """One-page branded progress report PDF."""
    from portal.models import SchoolBranding
    from portal.progress_pdf import build_student_progress_pdf

    student = _learner(request)
    denied = _learner_pdf_denied(request, student)
    if denied:
        return denied

    school = student.school
    branding = SchoolBranding.objects.filter(school=school).first()
    data = build_student_progress_pdf(
        school, branding, student,
        base_url=request.build_absolute_uri('/').rstrip('/'))
    response = HttpResponse(data, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'inline; filename="Progress_Report_{student.admission_number}.pdf"')
    return response


@_learner_required
def student_certificate(request, pk):
    """An issued official certificate rendered as PDF for its own learner."""
    from certificates.models import Certificate
    from certificates.official import render_certificate_pdf

    student = _learner(request)
    cert = get_object_or_404(
        Certificate, pk=pk, student=student, status=Certificate.Status.ISSUED)
    denied = _learner_pdf_denied(request, student)
    if denied:
        return denied

    data = render_certificate_pdf(
        cert, request.build_absolute_uri('/').rstrip('/'))
    response = HttpResponse(data, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'inline; filename="{cert.number or "certificate"}.pdf"')
    return response


@_learner_required
def student_leaving_cert(request, pk):
    """Download the stored PDF of an issued leaving certificate."""
    from certificates.models import LeavingCertificate

    student = _learner(request)
    cert = get_object_or_404(
        LeavingCertificate, pk=pk, student=student,
        status=LeavingCertificate.Status.ISSUED)
    if not cert.pdf:
        messages.error(request, 'That certificate has not been printed yet.')
        return redirect('portal:student_documents')
    return FileResponse(cert.pdf.open('rb'),
                        filename=f'{cert.serial_no}.pdf')


@_learner_required
def student_clearance_certificate(request):
    """The printable clearance certificate once clearance is fully approved."""
    from portal.models import ClearanceSession

    student = _learner(request)
    session = (ClearanceSession.objects
               .filter(student=student, is_deleted=False,
                       status=ClearanceSession.Status.APPROVED)
               .select_related('student__grade', 'student__stream', 'initiated_by')
               .order_by('-initiated_at').first())
    if not session:
        messages.error(request, 'Your clearance is not complete yet.')
        return redirect('portal:student_documents')

    from portal.views import _clearance_print_context
    with _as_school_admin(request, student.school):
        context = _clearance_print_context(request, session)
    return render(request, 'portal/clearance/print_form.html', context)


# ---------------------------------------------------------------------------
# 4. Mwalimu Hub — public registration, admin approval, Shs. 100 one-time fee,
#    unlimited learning resources for approved+paid members.
# ---------------------------------------------------------------------------
HUB_SESSION = 'hub_member_id'


def _hub_member(request):
    mid = request.session.get(HUB_SESSION)
    if not mid:
        return None
    return HubMember.objects.filter(pk=mid).first()


def _hub_required(view_func):
    def _wrapped(request, *args, **kwargs):
        if _hub_member(request) is None:
            return redirect('portal:hub_landing')
        return view_func(request, *args, **kwargs)
    return _wrapped


def hub_landing(request):
    """Register (name/phone/email/PIN) or sign in (email + PIN)."""
    if _hub_member(request):
        return redirect('portal:hub_home')
    if request.method == 'POST':
        mode = request.POST.get('mode')
        if mode == 'register':
            name = (request.POST.get('name') or '').strip()
            phone = (request.POST.get('phone') or '').strip()
            email = (request.POST.get('email') or '').strip().lower()
            pin = (request.POST.get('pin') or '').strip()
            if not (name and email and pin):
                messages.error(request, 'Name, email and PIN are required.')
            elif not pin.isdigit() or not (4 <= len(pin) <= 8):
                messages.error(request, 'PIN must be 4–8 digits.')
            elif HubMember.objects.filter(email=email).exists():
                messages.error(request, 'An account with that email already exists — sign in instead.')
            else:
                member = HubMember(name=name, phone=phone, email=email)
                member.set_pin(pin)
                member.save()
                request.session[HUB_SESSION] = member.pk
                messages.success(request, 'Registered! Your membership is pending approval.')
                return redirect('portal:hub_home')
        else:
            email = (request.POST.get('email') or '').strip().lower()
            pin = (request.POST.get('pin') or '').strip()
            member = HubMember.objects.filter(email=email).first()
            if member and member.check_pin(pin):
                request.session.cycle_key()
                request.session[HUB_SESSION] = member.pk
                return redirect('portal:hub_home')
            messages.error(request, 'Wrong email or PIN.')
    return render(request, 'portal/hub_landing.html', {'fee': HubMember.FEE})


def hub_logout(request):
    request.session.pop(HUB_SESSION, None)
    return redirect('portal:hub_landing')


@_hub_required
def hub_home(request):
    member = _hub_member(request)
    resources = list(HubResource.objects.all()[:100]) if member.has_access else []
    # Group by resource-type category (choice order, uncategorised last) —
    # drives the "Browse by resource type" card grid + per-category sections.
    by_cat = {}
    for r in resources:
        by_cat.setdefault(r.category or 'OTHER', []).append(r)
    cat_sections = [
        {'key': c.value, 'name': c.label, 'items': by_cat.pop(c.value, []),
         'multimedia': c.value in HubResource.MULTIMEDIA_CATEGORIES}
        for c in HubResource.Category if by_cat.get(c.value)
    ]
    for key, items in by_cat.items():
        cat_sections.append({'key': key, 'name': 'Other', 'items': items,
                             'multimedia': False})
    doc_colors = ('blue', 'green', 'amber', 'rose')
    for i, sec in enumerate(cat_sections):
        sec['color'] = 'violet' if sec['multimedia'] else doc_colors[i % len(doc_colors)]
        sec['delay'] = i * 40
    grades = sorted({r.grade for r in resources if r.grade})
    member_docs = (HubMemberDocument.objects
                   .filter(Q(member=member) | Q(member__isnull=True))[:50]
                   if member.has_access else [])
    return render(request, 'portal/hub_home.html', {
        'member': member, 'resources': resources, 'fee': HubMember.FEE,
        'member_docs': member_docs, 'cat_sections': cat_sections,
        'grades': grades,
    })


@_hub_required
def hub_member_document(request, pk):
    """Serve a personal document uploaded for one Hub member — admins and
    the owning member only."""
    from django.http import Http404
    doc = get_object_or_404(HubMemberDocument.objects.select_related('member'),
                            pk=pk)
    member = _hub_member(request)
    is_admin = request.user.is_authenticated and (
        request.user.is_superuser or request.user.role == User.Role.ADMIN)
    owns_or_shared = (doc.member_id is None
                      or (member and member.pk == doc.member_id))
    if not (is_admin or (member and member.has_access and owns_or_shared)):
        raise Http404()
    if not doc.file or not doc.file.storage.exists(doc.file.name):
        raise Http404('Document file not found.')
    fh = doc.file.open('rb')
    try:
        validate_pdf_upload(fh)
    except ValidationError:
        fh.close()
        return HttpResponse(
            'This document file is damaged — the upload was incomplete. '
            'Please ask the administrator to re-upload it.',
            status=422, content_type='text/plain')
    resp = FileResponse(fh)
    disp = 'attachment' if request.GET.get('dl') == '1' else 'inline'
    resp['Content-Disposition'] = (
        f'{disp}; filename="{os.path.basename(doc.file.name)}"')
    return resp


@_hub_required
@require_POST
def hub_confirm_payment(request):
    """Member submits the payment reference after paying Shs. 100 —
    the platform desk verifies and marks paid."""
    member = _hub_member(request)
    if member.status != HubMember.Status.APPROVED:
        messages.error(request, 'Your membership must be approved first.')
    elif member.paid_at:
        messages.info(request, 'Your membership fee is already confirmed.')
    else:
        ref = (request.POST.get('reference') or '').strip()[:60]
        member.payment_reference = ref
        member.save(update_fields=['payment_reference'])
        messages.success(request, 'Payment reference received — we will confirm shortly.')
    return redirect('portal:hub_home')


@login_required
def hub_manage(request):
    """Platform desk (site superuser only): approve members,
    confirm payments and publish resources for hub members."""
    if not request.user.is_superuser:
        messages.error(request, 'Access Denied.')
        return redirect('portal:dashboard')
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add_resource':
            title = (request.POST.get('title') or '').strip()
            url = (request.POST.get('url') or '').strip()
            doc = request.FILES.get('document')
            if not title or not (doc or url):
                messages.error(request, 'A title and a file or link are required.')
            else:
                try:
                    validate_pdf_upload(doc)
                except ValidationError as exc:
                    messages.error(request, exc.messages[0])
                else:
                    try:
                        HubResource.objects.create(
                            title=title,
                            description=(request.POST.get('description') or '').strip(),
                            category=(request.POST.get('category') or '').strip()[:20],
                            source=(HubResource.Source.DOCUMENT if doc
                                    else HubResource.Source.LINK),
                            document=doc or '', url=url,
                            published_by=request.user)
                    except Exception as exc:
                        messages.error(request, f'Upload failed: {exc}')
                    else:
                        messages.success(request, f'"{title}" published to the Hub.')
            return redirect('portal:hub_manage')
        if action == 'delete_resource':
            resource = get_object_or_404(
                HubResource, pk=request.POST.get('resource_id'))
            title = resource.title
            resource.delete()
            messages.success(request, f'"{title}" removed from the Hub.')
            return redirect('portal:hub_manage')
        member = get_object_or_404(HubMember, pk=request.POST.get('member_id'))
        if action == 'approve' and member.status == HubMember.Status.PENDING:
            member.status = HubMember.Status.APPROVED
            member.approved_by = request.user
            member.approved_at = timezone.now()
            member.save(update_fields=['status', 'approved_by', 'approved_at'])
            messages.success(request, f'{member.name} approved.')
        elif action == 'suspend':
            member.status = HubMember.Status.SUSPENDED
            member.save(update_fields=['status'])
        elif action == 'pay' and member.status == HubMember.Status.APPROVED:
            member.paid_at = timezone.now()
            member.amount = HubMember.FEE
            member.save(update_fields=['paid_at', 'amount'])
            messages.success(request, f'Payment confirmed for {member.name}.')
        return redirect('portal:hub_manage')
    return render(request, 'portal/hub_manage.html', {
        'members': HubMember.objects.order_by('-created_at')[:200],
        'resources': HubResource.objects.select_related('school')[:100],
        'categories': HubResource.Category.choices,
        'fee': HubMember.FEE,
        'storage_notice': get_storage_status(),
    })


def hub_resource_file(request, pk):
    """Serve an uploaded hub document — paid members and admins."""
    from django.http import Http404
    resource = get_object_or_404(HubResource, pk=pk)
    member = _hub_member(request)
    is_admin = request.user.is_authenticated and (
        request.user.is_superuser or request.user.role == User.Role.ADMIN)
    if not (is_admin or (member and member.has_access)):
        if member:
            messages.error(request, 'Confirm your membership payment to open resources.')
        return redirect('portal:hub_home' if member else 'portal:hub_landing')
    if not resource.document:
        raise Http404('This resource has no file.')
    try:
        fh = resource.document.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('File not found on server.')
    try:
        validate_pdf_upload(fh)
    except ValidationError:
        fh.close()
        return HttpResponse(
            'This document file is damaged — the upload was incomplete. '
            'Please ask the administrator to re-upload it.',
            status=422, content_type='text/plain')
    return FileResponse(fh, as_attachment=request.GET.get('dl') == '1',
                        filename=resource.document.name.rsplit('/', 1)[-1])


def hub_member_doc(request, pk, kind):
    """Mwalimu Ease-branded payment receipt ('receipt') or acknowledgement
    note ('ack') PDF for a paid hub member — admin or the member themself."""
    from django.http import Http404
    if kind not in ('receipt', 'ack'):
        raise Http404()
    member = get_object_or_404(HubMember, pk=pk)
    me = _hub_member(request)
    is_admin = request.user.is_authenticated and (
        request.user.is_superuser or request.user.role == User.Role.ADMIN)
    if not (is_admin or (me and me.pk == member.pk)):
        return redirect('portal:hub_landing')
    if not member.paid_at:
        messages.error(request, 'Documents are issued once payment is confirmed.')
        return redirect('portal:hub_manage' if is_admin else 'portal:hub_home')

    from certificates.receipts import generate_document_pdf, amount_in_words
    confirmer = ''
    if member.approved_by:
        confirmer = (member.approved_by.get_full_name()
                     or member.approved_by.username)
    amount = member.amount or HubMember.FEE
    words = amount_in_words(amount)
    data = {
        'receipt_no': f'HUB/{member.paid_at:%Y}/{member.pk:04d}',
        'date': member.paid_at.strftime('%d/%m/%Y'),
        'received_from': member.name,
        'school_name': 'Mwalimu Hub member',
        'address': '',
        'phone': member.phone,
        'email': member.email,
        'payment_for': 'Mwalimu Hub membership fee',
        'description': (member.email
                        + (f' · M-Pesa ref {member.payment_reference}'
                           if member.payment_reference else '')),
        'payment_method': 'M-Pesa',
        'amount': f'{amount:,.0f}',
        'amount_in_words': words,
        'received_by': confirmer or 'Mwalimu Ease',
        'authorized_by': 'Mwalimu Ease',
    }
    doc_type = 'payment' if kind == 'receipt' else 'acknowledgment'
    buf = generate_document_pdf(doc_type, data)
    pdf_bytes = buf.getvalue()
    from certificates.receipts import record_issued_document
    record_issued_document(
        doc_type, data['receipt_no'],
        f'{member.name} — Mwalimu Hub', pdf_bytes, user=request.user)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="hub_{kind}_{member.pk}.pdf"'
    return resp


@login_required
@require_POST
def publish_to_hub(request, paper_id):
    """Publish a PUBLISHED assessment paper to the Mwalimu Hub so members get it."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, 'Access Denied: administrators only.')
        return redirect('portal:dashboard')
    from assessments.models import AssessmentPaper
    paper = get_object_or_404(AssessmentPaper, pk=paper_id, school=request.user.school)
    if paper.status != 'PUBLISHED':
        messages.error(request, 'Only published assessments can go to the Hub.')
    elif HubResource.objects.filter(school=request.user.school, assessment=paper).exists():
        messages.info(request, 'This assessment is already on the Hub.')
    else:
        HubResource.objects.create(
            school=request.user.school, assessment=paper,
            source=HubResource.Source.ASSESSMENT,
            title=f'{paper.title} ({paper.paper_code})',
            description=f'{paper.subject.name} — {paper.grade.name}, {paper.get_term_display()} {paper.academic_year}'.strip(' —'),
            url=reverse('assessments:verify_paper', kwargs={
                'school_code': request.user.school.code, 'paper_code': paper.paper_code}),
            published_by=request.user)
        log_activity(request, f'Published {paper.paper_code} to Mwalimu Hub', category='UPDATE')
        messages.success(request, f'{paper.paper_code} is now on the Mwalimu Hub.')
    return redirect('assessments:paper_detail', pk=paper.pk)


# ---------------------------------------------------------------------------
# 5. Public document verification — transcript / progress / assessment report
#    (certificates keep their own portal at /certificates/verify/).
# ---------------------------------------------------------------------------
VERIFY_DOCS = {
    'transcript': ('Transcript', VerifyToken.DocType.TRANSCRIPT),
    'progress': ('Progress Report', VerifyToken.DocType.PROGRESS),
    'assessment-report': ('Assessment Report', VerifyToken.DocType.ASSESSMENT_REPORT),
}


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    return (xff.split(',')[0].strip() if xff else request.META.get('REMOTE_ADDR'))


def mint_verify_token(school, doc_type, document_ref, label):
    """Get-or-mint a stable verification token for a document."""
    tok, _ = VerifyToken.objects.get_or_create(
        school=school, doc_type=doc_type, document_ref=str(document_ref),
        defaults={'label': label[:200]})
    if tok.label != label[:200]:
        tok.label = label[:200]
        tok.save(update_fields=['label'])
    return tok


def verify_home(request):
    return render(request, 'portal/verify_form.html', {
        'doc_key': None, 'doc_label': 'Official Document',
        'doc_types': VERIFY_DOCS, 'home': True,
    })


def verify_lookup(request, doc_key):
    if doc_key not in VERIFY_DOCS:
        return HttpResponseNotFound('Unknown document type.')
    label, _ = VERIFY_DOCS[doc_key]
    token = (request.GET.get('token') or request.POST.get('token') or '').strip()
    if token:
        return redirect(f'/verify/{doc_key}/{token}/')
    return render(request, 'portal/verify_form.html', {
        'doc_key': doc_key, 'doc_label': label, 'doc_types': VERIFY_DOCS,
    })


def verify_result(request, doc_key, token):
    if doc_key not in VERIFY_DOCS:
        return HttpResponseNotFound('Unknown document type.')
    label, dtype = VERIFY_DOCS[doc_key]
    tok = (VerifyToken.objects.filter(token=token, doc_type=dtype)
           .select_related('school').first())
    authentic = tok is not None and tok.status == 'ACTIVE'
    if tok:
        VerifyLog.objects.create(
            school=tok.school, token=tok,
            method=VerifyLog.Method.QR if request.GET.get('m') == 'qr' else VerifyLog.Method.LINK,
            result='AUTHENTIC' if authentic else 'INVALID',
            ip=_client_ip(request))
    return render(request, 'portal/verify_result.html', {
        'doc_label': label, 'token': tok, 'authentic': authentic,
    })
