"""Login Update blueprint v1.1 — PIN role portals, student portal,
Mwalimu Hub member area and public document verification."""
import secrets

from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from assessments.exam_views import SESSION_SCHOOL, SESSION_STUDENT
from assessments.models import ExamAttempt, PaperAssignment
from portal.middleware import log_activity
from portal.models import OpsRole, School, Student, User, Newsletter
from portal.models_portals import (
    HubMember, HubResource, PortalAccount, VerifyLog, VerifyToken,
)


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
    return (Student.objects.filter(pk=sid, is_alumni=False)
            .select_related('school', 'grade', 'stream').first())


def _learner_required(view_func):
    def _wrapped(request, *args, **kwargs):
        if _learner(request) is None:
            return redirect('portal:student_signin')
        return view_func(request, *args, **kwargs)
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
                school=school, admission_number__iexact=adm, is_alumni=False).first()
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
    newsletters = Newsletter.live_qs(student.school)[:5]
    return render(request, 'portal/student_home.html', {
        'student': student,
        'attempts': attempts,
        'assignments': assignments,
        'newsletters': newsletters,
    })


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
    resources = HubResource.objects.all()[:50] if member.has_access else []
    return render(request, 'portal/hub_home.html', {
        'member': member, 'resources': resources, 'fee': HubMember.FEE,
    })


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
    """Platform desk (site superuser): approve members and confirm payments."""
    if not request.user.is_superuser:
        messages.error(request, 'Access Denied: platform administrators only.')
        return redirect('portal:dashboard')
    if request.method == 'POST':
        member = get_object_or_404(HubMember, pk=request.POST.get('member_id'))
        action = request.POST.get('action')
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
        'fee': HubMember.FEE,
    })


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
