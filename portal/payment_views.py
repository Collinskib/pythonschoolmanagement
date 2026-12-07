"""School-facing selective student payment views — /payments/.
Admin-role only, strictly scoped to request.user.school."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (
    GradeDefinition, PaidFeature, Student, StudentEntitlement,
    StudentPaymentRequest, StreamDefinition, User,
)
from . import payments as svc


def _admin(request):
    if request.user.role != User.Role.ADMIN:
        return HttpResponseForbidden('Only school admins can manage payments.')
    return None


@login_required
def payments_dashboard(request):
    """Payment overview: coverage stats, buyable features, request history."""
    deny = _admin(request)
    if deny:
        return deny
    school = request.user.school
    requests = (StudentPaymentRequest.objects
                .filter(school=school)
                .select_related('feature')
                .annotate(item_n=Count('items')))
    features = []
    for f in PaidFeature.objects.filter(
            is_active=True, scope=PaidFeature.Scope.STUDENT):
        summary = svc.coverage_summary(school, f)
        features.append({'feature': f, **summary})
    entitlements = (StudentEntitlement.objects
                    .filter(school=school, status=StudentEntitlement.Status.ACTIVE)
                    .select_related('student', 'feature'))
    today = timezone.now().date()
    live = [e for e in entitlements if e.expires_on is None or e.expires_on >= today]
    return render(request, 'portal/payments/dashboard.html', {
        'active': 'payments',
        'features': features,
        'requests': requests[:50],
        'entitlements': live[:200],
        'total_covered': len({e.student_id for e in live}),
        'open_requests': sum(1 for r in requests if r.status in svc.OPEN_STATUSES),
        'paid_total': sum(
            r.total_amount for r in requests
            if r.status == StudentPaymentRequest.Status.PAID),
    })


def _feature_or_404(code):
    return get_object_or_404(
        PaidFeature, code=code, is_active=True, scope=PaidFeature.Scope.STUDENT)


def _student_state_map(school, feature):
    covered = svc.live_entitlement_ids(school, feature)
    pending = svc.open_request_student_ids(school, feature)
    return covered, pending


@login_required
def payment_select_students(request, feature_code):
    """Student picker — GET renders, POST creates the payment request."""
    deny = _admin(request)
    if deny:
        return deny
    school = request.user.school
    feature = _feature_or_404(feature_code)

    if request.method == 'POST':
        ids = request.POST.getlist('students')
        try:
            req = svc.create_payment_request(
                school, feature, request.user, ids,
                select_all_eligible=bool(request.POST.get('select_all_eligible')))
        except ValidationError as exc:
            for m in exc.messages:
                messages.error(request, m)
            return redirect('portal:payment_select', feature_code=feature.code)
        return redirect('portal:payment_request_detail', reference=req.reference)

    covered, pending = _student_state_map(school, feature)
    return render(request, 'portal/payments/select_students.html', {
        'active': 'payments',
        'feature': feature,
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'streams': StreamDefinition.objects.filter(school=school)
                                           .select_related('grade')
                                           .order_by('grade__sequence', 'name'),
        'summary': svc.coverage_summary(school, feature),
    })


@login_required
def payment_students_json(request, feature_code):
    """Picker data — school-scoped learners with access state badges.
    ?q= matches name/admission, ?grade_id=, ?stream_id= filter the set."""
    deny = _admin(request)
    if deny:
        return deny
    school = request.user.school
    feature = _feature_or_404(feature_code)

    qs = (Student.objects.filter(school=school, is_alumni=False, is_removed=False)
          .select_related('grade', 'stream'))
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q)
                       | Q(admission_number__icontains=q))
    if request.GET.get('grade_id'):
        qs = qs.filter(grade_id=request.GET['grade_id'])
    if request.GET.get('stream_id'):
        qs = qs.filter(stream_id=request.GET['stream_id'])

    covered, pending = _student_state_map(school, feature)
    rows = []
    for s in qs.order_by('first_name', 'last_name')[:500]:
        if s.pk in covered:
            state = 'covered'
        elif s.pk in pending:
            state = 'pending'
        else:
            state = 'eligible'
        rows.append({
            'id': s.pk,
            'name': f'{s.first_name} {s.last_name}'.strip(),
            'adm': s.admission_number,
            'cls': f'{s.grade.name if s.grade else ""} {s.stream.name if s.stream else ""}'.strip(),
            'grade_id': s.grade_id,
            'state': state,
        })
    return JsonResponse({'students': rows, 'unit_price': str(feature.unit_price)})


@login_required
def payment_request_detail(request, reference):
    """Summary page with the WhatsApp payment CTA and the student list."""
    deny = _admin(request)
    if deny:
        return deny
    req = get_object_or_404(
        StudentPaymentRequest.objects.select_related('feature', 'school'),
        reference=reference, school=request.user.school)
    items = req.items.order_by('student_name')
    return render(request, 'portal/payments/request_detail.html', {
        'active': 'payments',
        'req': req,
        'items': items,
        'whatsapp_url': svc.build_whatsapp_url(req),
        'is_open': req.status in svc.OPEN_STATUSES,
    })


@login_required
def payment_request_doc(request, reference, kind):
    """Mwalimu Ease-branded receipt ('receipt') or acknowledgement note
    ('ack') PDF for a verified (PAID) student payment request."""
    from django.http import Http404
    if kind not in ('receipt', 'ack'):
        raise Http404()
    deny = _admin(request)
    if deny:
        return deny
    req = get_object_or_404(
        StudentPaymentRequest.objects.select_related(
            'feature', 'school', 'verified_by'),
        reference=reference, school=request.user.school)
    if req.status != StudentPaymentRequest.Status.PAID:
        messages.error(request, 'Documents are issued once payment is verified.')
        return redirect('portal:payment_request_detail', reference=reference)

    school = req.school
    paid_on = req.verified_at or req.created_at
    confirmer = ''
    if req.verified_by:
        confirmer = (req.verified_by.get_full_name()
                     or req.verified_by.username)
    feature_label = req.feature.name if req.feature else 'Premium feature'
    amount = req.total_amount
    from certificates.receipts import generate_document_pdf, amount_in_words
    data = {
        'receipt_no': req.reference,
        'date': paid_on.strftime('%d/%m/%Y'),
        'received_from': school.name,
        'school_name': school.name,
        'address': school.address or '',
        'phone': school.phone or '',
        'email': school.contact_email or '',
        'payment_for': f'{feature_label} — {req.student_count} learner'
                       + ('s' if req.student_count != 1 else ''),
        'description': (f'{feature_label} — {req.reference}'
                        + (f' · M-Pesa ref {req.payment_note}'
                           if req.payment_note else '')),
        'payment_method': 'M-Pesa',
        'amount': f'{amount:,.2f}',
        'amount_in_words': amount_in_words(amount),
        'received_by': confirmer or 'Mwalimu Ease',
        'authorized_by': 'Mwalimu Ease',
    }
    doc_type = 'payment' if kind == 'receipt' else 'acknowledgment'
    buf = generate_document_pdf(doc_type, data)
    pdf_bytes = buf.getvalue()
    from certificates.receipts import record_issued_document
    record_issued_document(
        doc_type, req.reference,
        f'{school.name} — {feature_label}', pdf_bytes,
        school=school, user=request.user)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = (
        f'attachment; filename="{req.reference}_{kind}.pdf"')
    return resp


@login_required
@require_POST
def payment_whatsapp_open(request, reference):
    """Beacon hit when the school clicks the WhatsApp button — records the
    open and returns the URL. Never marks anything as paid."""
    deny = _admin(request)
    if deny:
        return deny
    req = get_object_or_404(StudentPaymentRequest, reference=reference,
                            school=request.user.school)
    svc.mark_whatsapp_opened(req)
    return JsonResponse({'ok': True, 'url': svc.build_whatsapp_url(req)})


@login_required
@require_POST
def payment_request_cancel(request, reference):
    deny = _admin(request)
    if deny:
        return deny
    req = get_object_or_404(StudentPaymentRequest, reference=reference,
                            school=request.user.school)
    try:
        svc.cancel_request(req, request.user)
        messages.success(request, f'Payment request {req.reference} cancelled.')
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
    return redirect('portal:payment_request_detail', reference=req.reference)
