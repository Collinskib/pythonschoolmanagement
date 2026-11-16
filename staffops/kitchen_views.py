"""Cook / Kitchen staff — shortage reporting (simple, mobile-first)."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from portal.middleware import log_activity
from portal.models import Notification, OpsRole, SupportStaffProfile
from portal.notifications import notify

from .models import InventoryItem, ShortageRequest
from .permissions import ops_required


def _dec(raw):
    try:
        return Decimal(str(raw).strip())
    except (InvalidOperation, TypeError, AttributeError):
        return None


@login_required
@ops_required(OpsRole.COOK)
def shortage_new(request):
    """One-screen shortage report: pick item → quantities → urgency → submit."""
    school = request.user.school
    items = InventoryItem.objects.filter(school=school, is_active=True)

    if request.method == 'POST':
        item = get_object_or_404(InventoryItem, pk=request.POST.get('item_id'),
                                 school=school, is_active=True)
        qty_needed = _dec(request.POST.get('quantity_requested'))
        kitchen_qty = _dec(request.POST.get('kitchen_quantity'))
        reason = request.POST.get('reason', '').strip()
        urgency = request.POST.get('urgency', ShortageRequest.Urgency.NORMAL)

        if qty_needed is None or qty_needed <= 0:
            messages.error(request, 'Enter how much you need (a number greater than zero).')
        elif urgency not in ShortageRequest.Urgency.values:
            messages.error(request, 'Pick a valid urgency.')
        else:
            req = ShortageRequest.objects.create(
                school=school, item=item, kitchen_quantity=kitchen_qty,
                quantity_requested=qty_needed,
                reason=reason or 'Stock running low in the kitchen',
                urgency=urgency, reported_by=request.user)
            log_activity(
                request,
                f'Kitchen shortage: {item.name} ×{qty_needed} '
                f'({req.get_urgency_display()})', category='CREATE')
            _notify_storekeepers(request, req)
            messages.success(
                request,
                f'Request sent to the storekeeper — {qty_needed} '
                f'{item.get_unit_display()} of {item.name}.')
            return redirect('staffops:kitchen_requests')

    return render(request, 'staffops/kitchen_new.html', {
        'items': items, 'urgencies': ShortageRequest.Urgency.choices,
        'active': 'ops_kitchen_new',
    })


def _notify_storekeepers(request, req):
    keepers = SupportStaffProfile.objects.filter(
        school=request.user.school, ops_role=OpsRole.STOREKEEPER,
        revoked_at__isnull=True).select_related('user')
    notify(request.user.school, list(keepers),
           title=f'Kitchen shortage: {req.item.name} ({req.get_urgency_display()})',
           body=(f'{request.user.get_full_name() or request.user.username} needs '
                 f'{req.quantity_requested} {req.item.get_unit_display()} of {req.item.name}. '
                 f'{req.reason}'),
           kind=Notification.Kind.GENERIC,
           link='', dedupe_key=f'shortage-new-{req.pk}', actor=request.user)


@login_required
@ops_required(OpsRole.COOK)
def my_requests(request):
    reqs = (ShortageRequest.objects.filter(school=request.user.school,
                                           reported_by=request.user)
            .select_related('item'))
    return render(request, 'staffops/kitchen_requests.html', {
        'reqs': reqs[:200], 'active': 'ops_kitchen',
    })


@login_required
@ops_required(OpsRole.COOK)
def request_detail(request, pk):
    req = get_object_or_404(
        ShortageRequest.objects.select_related('item', 'reviewed_by'),
        pk=pk, school=request.user.school, reported_by=request.user)
    return render(request, 'staffops/kitchen_detail.html', {
        'req': req, 'active': 'ops_kitchen',
    })
