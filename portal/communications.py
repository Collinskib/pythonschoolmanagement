"""Communication consent, privacy notices and platform invoice services.

The module deliberately separates two legal/operational purposes:

* administrative/service messages — contract performance and legitimate
  interests in operating the school account (not marketing consent); and
* promotional direct marketing — opt-in consent under Kenya's data-protection
  framework, withdrawable at any time.

The implementation is conservative: absence of a record means no marketing
permission, never inferred permission.
"""
import re
from decimal import Decimal
from urllib.parse import quote

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    CommunicationEvent, CommunicationProfile, MarketingSuppression,
    PaidFeature, PrivacyNoticeVersion, Student, StudentPaymentRequest, User,
)
from . import payments as payment_svc

PRIVACY_NOTICE_VERSION = '2026-12'
REGISTRATION_WORDING_VERSION = 'COMMS-REG-2026-12-v1'
MARKETING_WORDING_VERSION = 'COMMS-MARKETING-2026-12-v1'
INVOICE_WORDING_VERSION = 'COMMS-INVOICE-2026-12-v1'

LAWFUL_BASIS = {
    'ADMINISTRATIVE': (
        'Performance of the school service contract and MwalimuEase\'s legitimate '
        'interest in operating, securing and supporting the account. These messages '
        'are service communications, not direct marketing.'
    ),
    'MARKETING': (
        'Prior affirmative consent under the Kenya Data Protection Act, 2019. '
        'Consent is optional, granular and withdrawable at any time.'
    ),
    'PRIVACY_NOTICE': (
        'Transparency and accountability obligations under the Kenya Data Protection '
        'Act, 2019 and the Data Protection (General) Regulations, 2021.'
    ),
}

PRIVACY_NOTICE_BODY = """MwalimuEase processes school, staff, learner and administrator information to provide the school-management service. Administrator contact details are used to operate the account, respond to requests, prepare requested quotations or invoices, confirm payments and send essential service notifications.

WhatsApp may be used for service communications where the number has been provided for that purpose. Promotional WhatsApp messages about new features, products or offers are optional and require separate consent. You may decline promotional messages without losing access to MwalimuEase, and you may withdraw consent at any time from Communication Preferences or through the published STOP channel.

Information is protected using role-based access controls, tenant isolation, audit logging and retention limits appropriate to the purpose. You may request access, correction, deletion or object to processing through the contact details in the Privacy Policy. Acknowledging this notice is not consent to all processing; optional processing uses separate permission choices."""


class CommunicationValidationError(ValidationError):
    """Raised when a contact or communication action is not permitted."""


def normalize_kenyan_phone(raw):
    """Return a WhatsApp-ready Kenyan MSISDN (`2547...`/`2541...`) or ''.

    Accepts common local/international formatting but rejects non-mobile or
    malformed input instead of guessing. Stored output omits the plus sign
    because that is what wa.me expects.
    """
    digits = re.sub(r'\D', '', raw or '')
    if digits.startswith('00254'):
        digits = digits[2:]
    if digits.startswith('254'):
        rest = digits[3:]
    elif digits.startswith('0'):
        rest = digits[1:]
    else:
        rest = digits
    if re.fullmatch(r'[71]\d{8}', rest or ''):
        return '254' + rest
    return ''


def valid_kenyan_phone(raw):
    return bool(normalize_kenyan_phone(raw))


def active_notice():
    return PrivacyNoticeVersion.objects.filter(is_active=True).first()


def _number_clearance_recorded(user):
    return CommunicationEvent.objects.filter(
        user=user,
        purpose=CommunicationEvent.Purpose.CONTACT,
        action=CommunicationEvent.Action.UPDATED,
        phone_number='',
    ).exists()


def suggested_whatsapp_number(user, profile=None):
    """Return the stored number, or a school-phone suggestion for admins.

    The school phone is only a starting point for the admin to confirm, edit
    or clear. It is never treated as authorized merely because it was filled
    in, and a recorded clearance stops it from reappearing.
    """
    if profile and profile.whatsapp_number:
        return profile.whatsapp_number
    school = getattr(user, 'school', None)
    if not user.is_authenticated or user.role != User.Role.ADMIN or not school:
        return ''
    if _number_clearance_recorded(user):
        return ''
    return normalize_kenyan_phone(school.phone)


def record_number_clearance(user, *, method, actor=None):
    return record_event(
        user=user, phone_number='',
        purpose=CommunicationEvent.Purpose.CONTACT,
        action=CommunicationEvent.Action.UPDATED,
        method=method, actor=actor or user,
        evidence_text='WhatsApp number removed by the account holder.',
        metadata={'cleared_prefilled_number': True},
    )


def profile_for(user, create=False):
    profile = getattr(user, 'communication_profile', None)
    if profile is None and create and user.is_authenticated:
        profile = CommunicationProfile.objects.create(
            user=user, school=getattr(user, 'school', None),
            contact_name=user.get_full_name() or user.username,
        )
    return profile


def record_event(*, user=None, school=None, phone_number='', purpose, action,
                 method, actor=None, notice_version=None, wording_version='',
                 evidence_text='', metadata=None):
    return CommunicationEvent.objects.create(
        user=user, school=school or getattr(user, 'school', None),
        phone_number=normalize_kenyan_phone(phone_number) or (phone_number or ''),
        purpose=purpose, action=action, collection_method=method, actor=actor,
        notice_version=notice_version, wording_version=wording_version,
        evidence_text=evidence_text, metadata=metadata or {},
    )


def active_suppression(phone_number):
    normalized = normalize_kenyan_phone(phone_number)
    if not normalized:
        return None
    return MarketingSuppression.objects.filter(
        phone_number=normalized, active=True).first()


def marketing_allowed(profile):
    """True only for a current affirmative opt-in with no active suppression."""
    if not profile or not profile.marketing_consent:
        return False
    if profile.marketing_withdrawn_at and (
            not profile.marketing_consent_at
            or profile.marketing_withdrawn_at >= profile.marketing_consent_at):
        return False
    if active_suppression(profile.whatsapp_number):
        return False
    return True


def administrative_contact_ready(profile):
    """Whether the number may be used for a requested transactional message."""
    if not profile or not profile.whatsapp_number:
        return False
    return profile.phone_authorization_status in (
        CommunicationProfile.AuthorizationStatus.CONFIRMED,
        CommunicationProfile.AuthorizationStatus.VERIFIED,
    )


@transaction.atomic
def acknowledge_notice(user, *, method, marketing_opt_in=False, phone_number=None,
                       contact_name='', authorization_confirmed=False, actor=None):
    """Record notice acknowledgement and independent marketing choice."""
    notice = active_notice()
    if notice is None:
        raise CommunicationValidationError('No active privacy notice is configured.')
    profile = profile_for(user, create=True)
    # None means keep the stored number; an empty form field is an explicit removal.
    raw_number = profile.whatsapp_number if phone_number is None else phone_number
    normalized = normalize_kenyan_phone(raw_number)
    if raw_number and not normalized:
        raise CommunicationValidationError('Enter a valid Kenyan WhatsApp number.')
    now = timezone.now()

    profile.notice_version = notice
    profile.notice_acknowledged_at = now
    if contact_name:
        profile.contact_name = contact_name.strip()
    old_number = profile.whatsapp_number
    if normalized != old_number:
        # A changed or removed number cannot inherit authorization or verification.
        profile.whatsapp_number = normalized
        profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.UNCONFIRMED
        profile.phone_authorized_at = None
        profile.phone_verified_at = None
        profile.phone_verified_by = None
        record_event(
            user=user, phone_number=normalized,
            purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.UPDATED,
            method=method, actor=actor or user,
            evidence_text=('WhatsApp number removed by the account holder.' if not normalized
                           else 'WhatsApp number updated by the account holder.'),
            metadata={'previous_number_present': bool(old_number)},
        )
    if normalized and authorization_confirmed:
        profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.CONFIRMED
        profile.phone_authorized_at = now
        record_event(
            user=user, phone_number=normalized,
            purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.GRANTED,
            method=method, actor=actor or user,
            wording_version=REGISTRATION_WORDING_VERSION,
            evidence_text='The user affirmed ownership or authorization to use this number for MwalimuEase communications.',
        )

    profile.save()
    record_event(
        user=user, phone_number=profile.whatsapp_number,
        purpose=CommunicationEvent.Purpose.PRIVACY_NOTICE,
        action=CommunicationEvent.Action.ACKNOWLEDGED,
        method=method, actor=actor or user, notice_version=notice,
        evidence_text='Privacy notice acknowledgement recorded separately from marketing consent.',
    )

    if marketing_opt_in:
        grant_marketing(profile, method=method, actor=actor or user)
    else:
        record_event(
            user=user, phone_number=profile.whatsapp_number,
            purpose=CommunicationEvent.Purpose.MARKETING,
            action=CommunicationEvent.Action.DECLINED,
            method=method, actor=actor or user,
            wording_version=MARKETING_WORDING_VERSION,
            evidence_text='Promotional WhatsApp checkbox was not selected.',
        )
    return profile


@transaction.atomic
def grant_marketing(profile, *, method, actor=None):
    """Grant marketing consent through a fresh affirmative user action.

    If a suppression exists, only these direct user-controlled methods can lift
    it. Imports/admin edits never silently resubscribe the number.
    """
    normalized = normalize_kenyan_phone(profile.whatsapp_number)
    if not normalized:
        raise CommunicationValidationError('Add and confirm a valid WhatsApp number before opting in to marketing.')
    if profile.phone_authorization_status not in (
            CommunicationProfile.AuthorizationStatus.CONFIRMED,
            CommunicationProfile.AuthorizationStatus.VERIFIED):
        raise CommunicationValidationError('Confirm that you own or are authorized to use this number before opting in.')
    now = timezone.now()
    profile.marketing_consent = True
    profile.marketing_consent_at = now
    profile.marketing_withdrawn_at = None
    profile.save(update_fields=[
        'marketing_consent', 'marketing_consent_at', 'marketing_withdrawn_at', 'updated_at'])

    suppression = MarketingSuppression.objects.filter(phone_number=normalized, active=True).first()
    if suppression and method in (
            CommunicationEvent.Method.REGISTRATION,
            CommunicationEvent.Method.PRIVACY_PROMPT,
            CommunicationEvent.Method.SETTINGS):
        suppression.active = False
        suppression.lifted_at = now
        suppression.lifted_by = actor or profile.user
        suppression.save(update_fields=['active', 'lifted_at', 'lifted_by'])
    elif suppression:
        raise CommunicationValidationError('This number is on the marketing suppression list. A fresh user action is required to re-subscribe.')

    record_event(
        user=profile.user, phone_number=normalized,
        purpose=CommunicationEvent.Purpose.MARKETING,
        action=CommunicationEvent.Action.GRANTED,
        method=method, actor=actor or profile.user,
        wording_version=MARKETING_WORDING_VERSION,
        evidence_text='User affirmatively opted in to promotional WhatsApp communications.',
    )
    return profile


@transaction.atomic
def withdraw_marketing(profile=None, *, phone_number='', source, actor=None, reason=''):
    """Immediately withdraw marketing consent and write a suppression marker."""
    normalized = normalize_kenyan_phone(phone_number or getattr(profile, 'whatsapp_number', ''))
    if not normalized and profile is None:
        raise CommunicationValidationError('Enter a valid Kenyan phone number.')

    profiles = []
    if profile is not None:
        profiles = [profile]
    elif normalized:
        profiles = list(CommunicationProfile.objects.filter(whatsapp_number=normalized))

    now = timezone.now()
    for prof in profiles:
        prof.marketing_consent = False
        prof.marketing_withdrawn_at = now
        prof.save(update_fields=['marketing_consent', 'marketing_withdrawn_at', 'updated_at'])

    first = profiles[0] if profiles else None
    normalized = normalized or (first.whatsapp_number if first else '')
    if not normalized:
        raise CommunicationValidationError('No valid WhatsApp number is available to suppress.')

    suppression, created = MarketingSuppression.objects.get_or_create(
        phone_number=normalized,
        defaults={
            'user': getattr(first, 'user', None), 'school': getattr(first, 'school', None),
            'source': source, 'reason': reason, 'active': True,
        })
    if not created:
        suppression.active = True
        suppression.lifted_at = None
        suppression.lifted_by = None
        if reason:
            suppression.reason = reason
        suppression.source = source
        suppression.save(update_fields=['active', 'lifted_at', 'lifted_by', 'reason', 'source'])

    method = {
        MarketingSuppression.Source.SETTINGS: CommunicationEvent.Method.SETTINGS,
        MarketingSuppression.Source.STOP_FORM: CommunicationEvent.Method.STOP_FORM,
        MarketingSuppression.Source.WHATSAPP: CommunicationEvent.Method.WHATSAPP,
        MarketingSuppression.Source.EMAIL: CommunicationEvent.Method.EMAIL,
    }.get(source, CommunicationEvent.Method.SYSTEM)
    for prof in profiles or [None]:
        record_event(
            user=getattr(prof, 'user', None), school=getattr(prof, 'school', None),
            phone_number=normalized, purpose=CommunicationEvent.Purpose.MARKETING,
            action=CommunicationEvent.Action.STOPPED, method=method, actor=actor,
            wording_version=MARKETING_WORDING_VERSION,
            evidence_text=reason or 'Marketing withdrawal/STOP recorded.',
        )
    return suppression


@transaction.atomic
def update_preferences(user, *, phone_number, contact_name,
                       authorization_confirmed, marketing_opt_in):
    """Save permanent account communication settings.

    Unchecking marketing after a prior opt-in is treated as withdrawal and
    creates a suppression marker; leaving it unchecked when never opted in is
    merely a decline/no-consent state.
    """
    profile = profile_for(user, create=True)
    normalized = normalize_kenyan_phone(phone_number)
    if phone_number and not normalized:
        raise CommunicationValidationError('Enter a valid Kenyan WhatsApp number.')
    now = timezone.now()
    old_number = profile.whatsapp_number

    if normalized != old_number:
        profile.whatsapp_number = normalized
        profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.UNCONFIRMED
        profile.phone_authorized_at = None
        profile.phone_verified_at = None
        profile.phone_verified_by = None
        record_event(
            user=user, phone_number=normalized,
            purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.UPDATED,
            method=CommunicationEvent.Method.SETTINGS, actor=user,
            evidence_text='WhatsApp number updated in Communication Preferences.',
            metadata={'previous_number_present': bool(old_number)},
        )
    if contact_name is not None:
        profile.contact_name = contact_name.strip()
    if normalized and authorization_confirmed:
        profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.CONFIRMED
        profile.phone_authorized_at = now
        record_event(
            user=user, phone_number=normalized,
            purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.GRANTED,
            method=CommunicationEvent.Method.SETTINGS, actor=user,
            wording_version=REGISTRATION_WORDING_VERSION,
            evidence_text='The user affirmed ownership or authorization to use this number.',
        )
    elif normalized and profile.phone_authorization_status == CommunicationProfile.AuthorizationStatus.UNCONFIRMED:
        raise CommunicationValidationError('Confirm that you own or are authorized to use the WhatsApp number.')
    profile.save()

    if marketing_opt_in and not marketing_allowed(profile):
        grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS, actor=user)
    elif not marketing_opt_in and profile.marketing_consent:
        withdraw_marketing(
            profile, source=MarketingSuppression.Source.SETTINGS,
            actor=user, reason='Promotional consent withdrawn in Communication Preferences.')
    elif not marketing_opt_in:
        record_event(
            user=user, phone_number=profile.whatsapp_number,
            purpose=CommunicationEvent.Purpose.MARKETING,
            action=CommunicationEvent.Action.DECLINED,
            method=CommunicationEvent.Method.SETTINGS, actor=user,
            wording_version=MARKETING_WORDING_VERSION,
            evidence_text='Promotional WhatsApp checkbox was not selected.',
        )
    return profile


def registration_preferences(user, school, *, phone_number, contact_name,
                             owner_type, marketing_opt_in):
    """Capture registration-time contact authorization and optional marketing
    consent. Administrative authorization is recorded, but administrative
    messaging itself relies on contract/legitimate interests rather than consent."""
    if owner_type not in ('mine', 'authorized'):
        raise CommunicationValidationError('Confirm whether the WhatsApp number is yours or authorized by its owner.')
    if not normalize_kenyan_phone(phone_number):
        raise CommunicationValidationError('Enter a valid Kenyan WhatsApp number.')
    if owner_type == 'authorized' and not contact_name.strip():
        raise CommunicationValidationError('Name the contact person who authorized use of this number.')
    return acknowledge_notice(
        user, method=CommunicationEvent.Method.REGISTRATION,
        marketing_opt_in=marketing_opt_in,
        phone_number=phone_number,
        contact_name=contact_name or (user.get_full_name() or user.username),
        authorization_confirmed=True,
        actor=user,
    )


@transaction.atomic
def verify_contact(profile, verifier, *, phone_number='', evidence_note=''):
    """Independent platform verification of a contact number.

    This does not create marketing consent. It only confirms that the number is
    an authorized contact for service communication, with the verification
    method written to append-only history.
    """
    normalized = normalize_kenyan_phone(phone_number or profile.whatsapp_number)
    if not normalized:
        raise CommunicationValidationError('A valid Kenyan WhatsApp number is required before verification.')
    if not evidence_note.strip():
        raise CommunicationValidationError('Record how the recipient and number were verified.')
    now = timezone.now()
    if normalized != profile.whatsapp_number:
        record_event(
            user=profile.user, phone_number=normalized,
            purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.UPDATED,
            method=CommunicationEvent.Method.ADMIN_VERIFICATION,
            actor=verifier,
            evidence_text='Number corrected during independent recipient verification.',
        )
    profile.whatsapp_number = normalized
    profile.contact_name = profile.contact_name or profile.user.get_full_name() or profile.user.username
    profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.VERIFIED
    profile.phone_authorized_at = profile.phone_authorized_at or now
    profile.phone_verified_at = now
    profile.phone_verified_by = verifier
    profile.save()
    record_event(
        user=profile.user, phone_number=normalized,
        purpose=CommunicationEvent.Purpose.CONTACT,
        action=CommunicationEvent.Action.VERIFIED,
        method=CommunicationEvent.Method.ADMIN_VERIFICATION,
        actor=verifier, evidence_text=evidence_note.strip(),
    )
    return profile


# ----------------------------------------------------------------------
# Platform-prepared student licence invoices
# ----------------------------------------------------------------------
def pro_feature():
    return payment_svc.paid_feature(payment_svc.PRO_FEATURE_CODE)


def recipient_profiles(school):
    """Admin users in a school together with any communication profile."""
    users = (User.objects.filter(school=school, role=User.Role.ADMIN, is_active=True)
             .select_related('communication_profile').order_by('date_joined', 'id'))
    return list(users)


def best_recipient(school):
    users = recipient_profiles(school)
    with_profile = [u for u in users if getattr(u, 'communication_profile', None)]
    ready = [u for u in with_profile if administrative_contact_ready(u.communication_profile)]
    return (ready[0] if ready else (with_profile[0] if with_profile else (users[0] if users else None)))


def invoice_readiness(profile, quotation_requested=False):
    """Return a list of blocking problems for sharing a platform invoice."""
    problems = []
    if profile is None:
        return ['No administrator communication profile exists for this school yet.']
    if not profile.whatsapp_number:
        problems.append('No WhatsApp number is recorded for the selected administrator.')
    elif not normalize_kenyan_phone(profile.whatsapp_number):
        problems.append('The recorded WhatsApp number is not a valid Kenyan mobile number.')
    if not administrative_contact_ready(profile):
        problems.append('The recipient has not confirmed ownership/authorization for this number.')
    if not quotation_requested:
        problems.append('The school has not been recorded as requesting this quotation or invoice.')
    return problems


@transaction.atomic
def create_platform_invoice(school, actor, student_ids, *, recipient_user,
                            quotation_requested=False, quotation_request_note='',
                            select_all_eligible=False):
    """Create the existing payment-request record as a platform invoice.

    Prices and eligibility still come from `payments.create_payment_request`;
    this wrapper only adds recipient and communication-compliance metadata.
    """
    feature = pro_feature()
    if feature is None or feature.unit_price is None:
        raise CommunicationValidationError('The central per-learner Pro feature price is not configured.')
    profile = profile_for(recipient_user, create=True)
    req = payment_svc.create_payment_request(
        school, feature, actor, student_ids,
        select_all_eligible=select_all_eligible)
    req.initiated_by = StudentPaymentRequest.Initiator.PLATFORM
    req.recipient_name = profile.contact_name or recipient_user.get_full_name() or recipient_user.username
    req.recipient_phone = profile.whatsapp_number
    req.quotation_requested = bool(quotation_requested)
    req.quotation_request_note = quotation_request_note.strip()
    req.marketing_allowed = marketing_allowed(profile)
    req.save(update_fields=[
        'initiated_by', 'recipient_name', 'recipient_phone', 'quotation_requested',
        'quotation_request_note', 'marketing_allowed'])
    return req


def format_kes(amount):
    amount = Decimal(amount or 0)
    if amount == amount.to_integral_value():
        return f'{int(amount):,}'
    return f'{amount:,.2f}'


def build_invoice_message(req, include_marketing=None):
    """Build the human-reviewed WhatsApp invoice message.

    Promotional value copy is included only when permission is currently valid.
    Otherwise the message stays transactional. `req.marketing_allowed` is the
    stored audit snapshot; callers re-check live preferences before sharing.
    """
    items = list(req.items.select_related('student__grade', 'student__stream')
                 .order_by('student_name'))
    recipient = req.recipient_name or 'there'
    school = req.school
    total = format_kes(req.total_amount)
    unit = format_kes(req.unit_price)
    date = timezone.localtime(req.created_at).strftime('%d %b %Y')

    lines = [
        f'Hello *{recipient}*,',
        '',
        'Thank you for your interest in MwalimuEase. Here is the student licence quotation for '
        f'*{school.name}*.',
        '',
        '*STUDENT LICENCE INVOICE*',
        f'Invoice number: *{req.reference}*',
        f'Invoice date: {date}',
        f'Students selected: *{req.student_count}*',
        f'Cost per student: *KSh {unit}*',
        'Payment type: *one-time student licence payment*',
        f'*TOTAL PAYABLE: KSh {total}*',
        '',
        '*Selected learners*',
    ]
    for item in items:
        student = item.student
        cls = ' '.join(x for x in [
            getattr(getattr(student, 'grade', None), 'name', ''),
            getattr(getattr(student, 'stream', None), 'name', '')] if x)
        suffix = f' — {cls}' if cls else ''
        lines.append(f'- {item.student_name} ({item.admission_number}){suffix}')
    lines.extend([
        '',
        '*What this invoice covers*',
        'Each selected learner receives a permanent student licence after verified payment. There is no recurring per-student licence fee, and your school can license learners gradually.',
        '',
        '*Important pricing distinction*',
        'This invoice covers only the one-time student licences listed above. School-wide maintenance is separate under the published pricing: Year 1 maintenance is waived, then KSh 5,000 per year from Year 2 covers the whole school.',
    ])

    marketing_copy_allowed = req.marketing_allowed if include_marketing is None else include_marketing
    if marketing_copy_allowed:
        lines.extend([
            '',
            '*Why schools choose MwalimuEase*',
            'MwalimuEase brings CBC and 8-4-4 academics, examinations and automated report cards, student records and attendance, fees and digital receipts, timetables, staff management, library, inventory and other school-office work into one integrated platform.',
            'You do not need to license every learner at once. Start with the learners above and expand coverage when your school is ready.',
        ])

    lines.extend([
        '',
        'Please use the invoice number as your payment reference. Opening or receiving this message does not activate licences; access is activated only after payment is verified through the existing MwalimuEase payment process.',
        '',
        'Website: https://mwalimuease.com/',
        'Support: 0743 720 443',
        '',
        '*MwalimuEase Team*',
    ])
    return '\n'.join(lines)


def build_invoice_whatsapp_url(req, include_marketing=None):
    phone = normalize_kenyan_phone(req.recipient_phone)
    if not phone:
        raise CommunicationValidationError('A valid recipient WhatsApp number is required.')
    return f'https://wa.me/{phone}?text={quote(build_invoice_message(req, include_marketing))}'


def invoice_recipient_profile(req):
    return CommunicationProfile.objects.filter(
        whatsapp_number=normalize_kenyan_phone(req.recipient_phone),
        school=req.school,
    ).select_related('user').first()


def current_invoice_marketing_permission(req):
    return marketing_allowed(invoice_recipient_profile(req))


@transaction.atomic
def mark_invoice_shared(req, actor, *, resend=False):
    req.share_count = (req.share_count or 0) + 1
    req.shared_at = timezone.now()
    req.marketing_allowed = current_invoice_marketing_permission(req)
    if req.status == StudentPaymentRequest.Status.PENDING:
        req.status = StudentPaymentRequest.Status.AWAITING_VERIFICATION
    req.save(update_fields=['share_count', 'shared_at', 'status', 'marketing_allowed'])
    record_event(
        user=None, school=req.school, phone_number=req.recipient_phone,
        purpose=CommunicationEvent.Purpose.INVOICE,
        action=CommunicationEvent.Action.RESENT if resend else CommunicationEvent.Action.SHARED,
        method=CommunicationEvent.Method.SYSTEM, actor=actor,
        wording_version=INVOICE_WORDING_VERSION,
        evidence_text=f'Invoice {req.reference} opened in WhatsApp by platform staff for manual review and sending. This is not proof of sending or payment.',
        metadata={'reference': req.reference, 'student_count': req.student_count,
                  'total_amount': str(req.total_amount), 'share_count': req.share_count},
    )
    return req
