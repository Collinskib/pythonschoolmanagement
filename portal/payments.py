"""Selective student payments — service layer.

Schools buy a PaidFeature for individual learners via a
StudentPaymentRequest. Verification is manual (site admin marks the
request paid) — the WhatsApp redirect is never proof of payment.

Precedence rule for access checks: a Pro school (school.is_paid) covers
every learner for every feature, so existing behaviour is untouched.
Per-student gating only applies to features a site admin creates with
enforce_paywall=True.
"""
from decimal import Decimal
from urllib.parse import quote

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import (
    PaidFeature, PaymentReferenceSequence, Student,
    StudentEntitlement, StudentPaymentRequest, StudentPaymentRequestItem,
)

WHATSAPP_NUMBER = '254746677888'

# Default per-student Pro tier — seeded by data migration.
PRO_FEATURE_CODE = 'pro'

OPEN_STATUSES = (
    StudentPaymentRequest.Status.PENDING,
    StudentPaymentRequest.Status.AWAITING_VERIFICATION,
)


class PaymentValidationError(ValidationError):
    """Raised when a payment request cannot be created or advanced."""


# ----------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------
def live_entitlement_ids(school, feature):
    """Student PKs with a live entitlement for `feature` in `school`."""
    today = timezone.now().date()
    return set(StudentEntitlement.objects.filter(
        school=school, feature=feature, status=StudentEntitlement.Status.ACTIVE,
    ).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today))
        .values_list('student_id', flat=True))


def open_request_student_ids(school, feature):
    """Student PKs already sitting on an open payment request."""
    return set(StudentPaymentRequestItem.objects.filter(
        request__school=school, request__feature=feature,
        request__status__in=OPEN_STATUSES,
    ).values_list('student_id', flat=True))


def paid_feature(code):
    return PaidFeature.objects.filter(code=code, is_active=True).first()


def student_has_feature(student, feature_code):
    """True when `student` may use the gated feature.

    Pro schools always pass (precedence rule). A feature that does not
    exist as an enforced PaidFeature is not gated at all, so access is
    unchanged until a site admin opts the feature in."""
    if student.school and student.school.is_paid:
        return True
    feature = paid_feature(feature_code)
    if feature is None or not feature.enforce_paywall:
        return True
    today = timezone.now().date()
    return StudentEntitlement.objects.filter(
        student=student, feature=feature,
        status=StudentEntitlement.Status.ACTIVE,
    ).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today)).exists()


def student_is_pro(student):
    """Per-student Pro tier — the school's Pro flag OR a live 'pro'
    entitlement. Unlike student_has_feature this is False when the 'pro'
    feature is unconfigured, so benefit grants (e.g. clean report cards)
    stay locked until learners are actually paid for."""
    if student.school and student.school.is_paid:
        return True
    feature = paid_feature(PRO_FEATURE_CODE)
    if feature is None:
        return False
    today = timezone.now().date()
    return StudentEntitlement.objects.filter(
        student=student, feature=feature,
        status=StudentEntitlement.Status.ACTIVE,
    ).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today)).exists()


def uncovered_students(school, students):
    """Learners lacking Pro coverage — a school-wide `is_paid` covers all;
    otherwise each learner needs a live 'pro' entitlement. Two queries
    regardless of list size."""
    students = list(students)
    if school.is_paid or not students:
        return []
    feature = paid_feature(PRO_FEATURE_CODE)
    if feature is None:
        return students
    today = timezone.now().date()
    covered = set(
        StudentEntitlement.objects.filter(
            student_id__in=[s.pk for s in students], feature=feature,
            status=StudentEntitlement.Status.ACTIVE,
        ).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today))
        .values_list('student_id', flat=True))
    return [s for s in students if s.pk not in covered]


def pro_pdf_denied(request, uncovered=None):
    """403 paywall page for PDF downloads — sends the school to the
    per-learner payment picker."""
    from django.shortcuts import render
    from django.urls import reverse
    uncovered = uncovered or []
    return render(request, 'portal/pro_required.html', {
        'uncovered': uncovered,
        'uncovered_count': len(uncovered),
        'select_url': reverse(
            'portal:payment_select', kwargs={'feature_code': PRO_FEATURE_CODE}),
        'payments_url': reverse('portal:payments_dashboard'),
        'upgrade_url': reverse('portal:upgrade'),
    }, status=403)


def pdf_gate_school(request):
    """None when the school may emit school-wide PDFs, else the prompt."""
    if request.user.school.is_paid:
        return None
    return pro_pdf_denied(request)


def pdf_gate_students(request, students):
    """None when every learner in scope is covered, else the prompt."""
    uncovered = uncovered_students(request.user.school, students)
    if uncovered:
        return pro_pdf_denied(request, uncovered)
    return None


def coverage_summary(school, feature):
    """Counts driving the picker + dashboard cards."""
    total = Student.objects.filter(school=school, is_alumni=False, is_removed=False).count()
    covered = live_entitlement_ids(school, feature)
    pending = open_request_student_ids(school, feature)
    return {
        'total': total,
        'covered': len(covered),
        'pending': len(pending),
        'eligible': max(total - len(covered) - len(pending), 0),
    }


# ----------------------------------------------------------------------
# Reference numbers
# ----------------------------------------------------------------------
def _next_reference():
    """SPR-YYYY-NNNNN — global per-year sequence, safe under concurrency."""
    year = timezone.now().year
    seq, _ = PaymentReferenceSequence.objects.get_or_create(year=year)
    PaymentReferenceSequence.objects.filter(pk=seq.pk).update(
        last_number=F('last_number') + 1)
    seq.refresh_from_db(fields=['last_number'])
    return f'SPR-{year}-{seq.last_number:05d}'


# ----------------------------------------------------------------------
# Request lifecycle
# ----------------------------------------------------------------------
@transaction.atomic
def create_payment_request(school, feature, user, student_ids,
                           select_all_eligible=False):
    """Validate eligibility, snapshot prices, and store the request +
    items in one transaction. Never trusts browser-supplied amounts."""
    if feature.scope != PaidFeature.Scope.STUDENT:
        raise PaymentValidationError('This feature is not billed per student.')
    if feature.unit_price is None:
        raise PaymentValidationError(
            'This feature has no per-student price yet — contact support for a quote.')

    ids = {int(i) for i in (student_ids or [])}
    if not ids and not select_all_eligible:
        raise PaymentValidationError('Select at least one student first.')

    if select_all_eligible:
        students = list(Student.objects.filter(
            school=school, is_alumni=False, is_removed=False).select_related('grade', 'stream'))
    else:
        students = list(Student.objects.filter(
            school=school, is_alumni=False, is_removed=False, pk__in=ids)
            .select_related('grade', 'stream'))
        if len(students) != len(ids):
            raise PaymentValidationError(
                'Some selected students could not be found for this school.')

    covered = live_entitlement_ids(school, feature)
    pending = open_request_student_ids(school, feature)
    if select_all_eligible:
        students = [s for s in students
                    if s.pk not in covered and s.pk not in pending]
        if not students:
            raise PaymentValidationError(
                'Every learner is already covered or awaiting payment.')

    already = [s for s in students if s.pk in covered]
    if already:
        names = ', '.join(f'{s.first_name} {s.last_name}' for s in already[:5])
        raise PaymentValidationError(
            f'{len(already)} selected student(s) already have active access: {names}.')

    dup = [s for s in students if s.pk in pending]
    if dup:
        names = ', '.join(f'{s.first_name} {s.last_name}' for s in dup[:5])
        raise PaymentValidationError(
            f'{len(dup)} selected student(s) are already on an open request: {names}.')

    request = StudentPaymentRequest.objects.create(
        school=school, feature=feature, requested_by=user,
        reference=_next_reference(),
        student_count=len(students),
        unit_price=feature.unit_price,
        total_amount=feature.unit_price * len(students),
    )
    StudentPaymentRequestItem.objects.bulk_create([
        StudentPaymentRequestItem(
            request=request, student=s,
            student_name=f'{s.first_name} {s.last_name}'.strip(),
            admission_number=s.admission_number)
        for s in students
    ])
    return request


def mark_whatsapp_opened(request):
    """Records that the school opened WhatsApp. A PENDING request moves to
    AWAITING_VERIFICATION — this is informational only, never proof of pay."""
    if request.status == StudentPaymentRequest.Status.PENDING:
        request.status = StudentPaymentRequest.Status.AWAITING_VERIFICATION
    request.whatsapp_opened_at = timezone.now()
    request.save(update_fields=['status', 'whatsapp_opened_at'])


def build_whatsapp_url(request):
    items = request.items.order_by('student_name')
    student_lines = '\n'.join(
        f'- {i.student_name} ({i.admission_number})' for i in items)
    if len(student_lines) > 1500:  # keep the wa.me URL a sane length
        student_lines = student_lines[:1500] + '\n- …'
    message = (
        'Hello MwalimuEase Team,\n\n'
        'We would like to purchase access to the following premium feature.\n\n'
        f'School: {request.school.name} ({request.school.code})\n'
        f'Feature: {request.feature.name}\n'
        f'Payment Reference: {request.reference}\n'
        f'Number of Students: {request.student_count}\n'
        f'Total Amount: KES {request.total_amount:,.2f}\n\n'
        f'Selected Students:\n{student_lines}\n\n'
        'Please assist us with payment instructions.\n\nThank you.'
    )
    return f'https://wa.me/{WHATSAPP_NUMBER}?text={quote(message)}'


def cancel_request(request, user):
    """School-side cancellation — only open requests, only own school."""
    if request.status not in OPEN_STATUSES:
        raise PaymentValidationError('Only open requests can be cancelled.')
    request.status = StudentPaymentRequest.Status.CANCELLED
    request.save(update_fields=['status'])
    return request


@transaction.atomic
def verify_payment(request, admin_user, payment_note='', admin_notes=''):
    """Mark the request paid and activate entitlements atomically +
    idempotently. Repeating verification is a no-op for entitlements."""
    req = (StudentPaymentRequest.objects
           .select_for_update()
           .select_related('school', 'feature')
           .get(pk=request.pk))
    if req.status == StudentPaymentRequest.Status.PAID:
        return req  # already verified — nothing to do
    if req.status not in OPEN_STATUSES:
        raise PaymentValidationError(
            f'Request {req.reference} is {req.get_status_display()} and cannot be paid.')

    today = timezone.now().date()
    expires = (today + timezone.timedelta(days=req.feature.billing_days)
               if req.feature.billing_days else None)
    activated = 0
    for item in req.items.select_related('student'):
        student = item.student
        if student.school_id != req.school_id or student.is_alumni:
            # Transferred/graduated learners are skipped rather than paid for.
            continue
        ent, created = StudentEntitlement.objects.get_or_create(
            student=student, feature=req.feature,
            defaults={
                'school': req.school, 'source_request': req,
                'status': StudentEntitlement.Status.ACTIVE,
                'starts_on': today, 'expires_on': expires,
                'granted_by': admin_user,
            })
        if not created:
            # Existing row: reactivate/extend in place — no duplicates.
            ent.school = req.school
            ent.source_request = req
            ent.status = StudentEntitlement.Status.ACTIVE
            ent.granted_by = admin_user
            if ent.starts_on is None or ent.starts_on > today:
                ent.starts_on = today
            if ent.expires_on is None or ent.expires_on < expires:
                ent.expires_on = expires
            ent.save()
        activated += 1

    req.status = StudentPaymentRequest.Status.PAID
    req.verified_by = admin_user
    req.verified_at = timezone.now()
    if payment_note:
        req.payment_note = payment_note
    if admin_notes:
        req.admin_notes = admin_notes
    req.save()
    return req


def reject_payment(request, admin_user, admin_notes=''):
    req = StudentPaymentRequest.objects.select_for_update().get(pk=request.pk)
    if req.status not in OPEN_STATUSES:
        raise PaymentValidationError(
            f'Request {req.reference} cannot be rejected from its current status.')
    req.status = StudentPaymentRequest.Status.REJECTED
    req.verified_by = admin_user
    req.verified_at = timezone.now()
    if admin_notes:
        req.admin_notes = admin_notes
    req.save()
    return req
