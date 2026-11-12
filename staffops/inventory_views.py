"""Storekeeper — inventory catalogue, stock movements and shortage fulfilment."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction as db_transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import Notification, OpsRole, SupportStaffProfile
from portal.notifications import notify

from .models import (
    InventoryDepartment, InventoryItem, InventoryTransaction, ShortageRequest,
)
from .permissions import ops_required


def _dec(raw, default=None):
    try:
        return Decimal(str(raw).strip())
    except (InvalidOperation, TypeError, AttributeError):
        return default


def _departments(school):
    InventoryDepartment.seed_defaults(school)
    return InventoryDepartment.objects.filter(school=school, is_active=True)


# ----------------------------------------------------------------------
# Catalogue
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.STOREKEEPER, OpsRole.COOK)
def item_list(request):
    """Store catalogue — cooks get read-only access (they report shortages)."""
    school = request.user.school
    from .permissions import can_inventory
    read_only = not can_inventory(request.user)
    q = request.GET.get('q', '').strip()
    cat = request.GET.get('category', '').strip()
    items = InventoryItem.objects.filter(school=school, is_active=True)
    if q:
        items = items.filter(Q(name__icontains=q) | Q(code__icontains=q))
    if cat:
        items = items.filter(category=cat)
    categories = (InventoryItem.objects.filter(school=school, is_active=True)
                  .exclude(category='').values_list('category', flat=True).distinct())
    items = list(items[:500])
    low = [i for i in items if i.is_low]
    return render(request, 'staffops/inv_items.html', {
        'items': items, 'low': low, 'q': q, 'cat': cat,
        'categories': sorted(categories), 'read_only': read_only,
        'active': 'ops_inventory',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def item_form(request, pk=None):
    school = request.user.school
    item = get_object_or_404(InventoryItem, pk=pk, school=school) if pk else None

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        quantity = _dec(request.POST.get('quantity'), Decimal('0'))
        if not name:
            messages.error(request, 'Item name is required.')
        elif quantity is None or quantity < 0:
            messages.error(request, 'Quantity must be zero or more.')
        else:
            creating = item is None
            if creating:
                item = InventoryItem(school=school)
            item.name = name
            item.code = request.POST.get('code', '').strip()
            item.category = request.POST.get('category', '').strip()
            item.unit = request.POST.get('unit', InventoryItem.Unit.PCS)
            item.min_level = _dec(request.POST.get('min_level'), Decimal('0')) or Decimal('0')
            item.max_level = _dec(request.POST.get('max_level'))
            item.location = request.POST.get('location', '').strip()
            item.supplier = request.POST.get('supplier', '').strip()
            item.unit_cost = _dec(request.POST.get('unit_cost'))
            item.expiry_date = parse_date(request.POST.get('expiry_date', '') or '')
            item.save()
            if creating and quantity and quantity > 0:
                _record(item, InventoryTransaction.Kind.RECEIVE, quantity, request.user,
                        remarks='Opening stock')
            elif creating:
                item.quantity = quantity
                item.save(update_fields=['quantity'])
            log_activity(request,
                         f'{"Created" if creating else "Updated"} inventory item {item.name}',
                         category='CREATE' if creating else 'UPDATE')
            messages.success(request, f'{item.name} saved.')
            return redirect('staffops:inv_items')

    return render(request, 'staffops/inv_item_form.html', {
        'item': item, 'units': InventoryItem.Unit.choices,
        'active': 'ops_inventory',
    })


@login_required
@require_POST
@ops_required(OpsRole.STOREKEEPER)
def item_delete(request, pk):
    item = get_object_or_404(InventoryItem, pk=pk, school=request.user.school)
    item.is_active = False
    item.save(update_fields=['is_active'])
    log_activity(request, f'Archived inventory item {item.name}', category='DELETE')
    messages.success(request, f'{item.name} archived.')
    return redirect('staffops:inv_items')


# ----------------------------------------------------------------------
# Stock movements
# ----------------------------------------------------------------------

def _record(item, kind, quantity, user, *, department=None, requested_by='',
            reason='', remarks='', shortage_request=None):
    """Write one ledger row and update the item balance atomically."""
    with db_transaction.atomic():
        item = InventoryItem.objects.select_for_update().get(pk=item.pk)
        before = item.quantity
        if kind == InventoryTransaction.Kind.RECEIVE:
            after = before + quantity
        elif kind == InventoryTransaction.Kind.ISSUE:
            if quantity > before:
                raise ValueError(f'Only {before} {item.get_unit_display()} of {item.name} in stock.')
            after = before - quantity
        else:  # ADJUST — signed quantity
            after = before + quantity
        item.quantity = after
        item.save(update_fields=['quantity', 'updated_at'])
        return InventoryTransaction.objects.create(
            school=item.school, item=item, kind=kind, quantity=quantity,
            balance_before=before, balance_after=after,
            department=department, requested_by=requested_by,
            shortage_request=shortage_request,
            reason=reason, remarks=remarks, recorded_by=user)


@login_required
@ops_required(OpsRole.STOREKEEPER)
def stock_receive(request):
    school = request.user.school
    if request.method == 'POST':
        item = get_object_or_404(InventoryItem, pk=request.POST.get('item_id'),
                                 school=school, is_active=True)
        qty = _dec(request.POST.get('quantity'))
        if qty is None or qty <= 0:
            messages.error(request, 'Enter a quantity greater than zero.')
        else:
            _record(item, InventoryTransaction.Kind.RECEIVE, qty, request.user,
                    remarks=request.POST.get('remarks', '').strip())
            log_activity(request, f'Received {qty} {item.get_unit_display()} of {item.name}',
                         category='CREATE')
            messages.success(request, f'Received {qty} {item.get_unit_display()} of {item.name}.')
            return redirect('staffops:inv_items')
    return render(request, 'staffops/inv_receive.html', {
        'items': InventoryItem.objects.filter(school=school, is_active=True),
        'active': 'ops_receive',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def stock_issue(request):
    school = request.user.school
    if request.method == 'POST':
        item = get_object_or_404(InventoryItem, pk=request.POST.get('item_id'),
                                 school=school, is_active=True)
        department = get_object_or_404(InventoryDepartment, pk=request.POST.get('department_id'),
                                       school=school)
        qty = _dec(request.POST.get('quantity'))
        requested_by = request.POST.get('requested_by', '').strip()
        if qty is None or qty <= 0:
            messages.error(request, 'Enter a quantity greater than zero.')
        elif not requested_by:
            messages.error(request, 'Enter who is requesting the items.')
        else:
            try:
                _record(item, InventoryTransaction.Kind.ISSUE, qty, request.user,
                        department=department, requested_by=requested_by,
                        remarks=request.POST.get('remarks', '').strip())
            except ValueError as e:
                messages.error(request, str(e))
            else:
                log_activity(request, f'Issued {qty} {item.get_unit_display()} of {item.name} to {department.name}',
                             category='CREATE')
                messages.success(request, f'Issued {qty} {item.get_unit_display()} of {item.name} to {department.name}.')
                # _record updated the balance on a locked copy — refresh before checking
                item.refresh_from_db(fields=['quantity'])
                if item.is_low:
                    _notify_low_stock(request, item)
                return redirect('staffops:inv_items')
    return render(request, 'staffops/inv_issue.html', {
        'items': InventoryItem.objects.filter(school=school, is_active=True),
        'departments': _departments(school),
        'active': 'ops_issue',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def stock_adjust(request):
    school = request.user.school
    if request.method == 'POST':
        item = get_object_or_404(InventoryItem, pk=request.POST.get('item_id'),
                                 school=school, is_active=True)
        qty = _dec(request.POST.get('quantity'))
        reason = request.POST.get('reason', '').strip()
        if qty is None or qty == 0:
            messages.error(request, 'Enter a non-zero signed adjustment (e.g. -2 or 5).')
        elif not reason:
            messages.error(request, 'A reason is required for every adjustment.')
        elif item.quantity + qty < 0:
            messages.error(request, f'Adjustment would take {item.name} below zero.')
        else:
            _record(item, InventoryTransaction.Kind.ADJUST, qty, request.user, reason=reason)
            log_activity(request, f'Adjusted {item.name} by {qty} ({reason})', category='UPDATE')
            messages.success(request, f'{item.name} adjusted by {qty}.')
            return redirect('staffops:inv_items')
    return render(request, 'staffops/inv_adjust.html', {
        'items': InventoryItem.objects.filter(school=school, is_active=True),
        'active': 'ops_adjust',
    })


def _notify_low_stock(request, item):
    keepers = SupportStaffProfile.objects.filter(
        school=request.user.school, ops_role=OpsRole.STOREKEEPER,
        revoked_at__isnull=True).select_related('user')
    notify(request.user.school, list(keepers),
           title=f'Low stock: {item.name}',
           body=f'{item.name} is down to {item.quantity} {item.get_unit_display()} '
                f'(minimum {item.min_level}).',
           kind=Notification.Kind.GENERIC,
           dedupe_key=f'low-stock-{item.pk}-{timezone.localdate()}',
           actor=request.user)


# ----------------------------------------------------------------------
# History & reports
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.STOREKEEPER)
def stock_history(request):
    school = request.user.school
    kind = request.GET.get('kind', '')
    item_id = request.GET.get('item', '')
    day_from = parse_date(request.GET.get('from', '') or '')
    day_to = parse_date(request.GET.get('to', '') or '')
    txns = (InventoryTransaction.objects.filter(school=school)
            .select_related('item', 'department', 'recorded_by'))
    if kind in InventoryTransaction.Kind.values:
        txns = txns.filter(kind=kind)
    if item_id:
        txns = txns.filter(item_id=item_id)
    if day_from:
        txns = txns.filter(created_at__date__gte=day_from)
    if day_to:
        txns = txns.filter(created_at__date__lte=day_to)
    return render(request, 'staffops/inv_history.html', {
        'txns': txns[:500], 'kind': kind, 'item_id': item_id,
        'items': InventoryItem.objects.filter(school=school, is_active=True),
        'kinds': InventoryTransaction.Kind.choices,
        'day_from': day_from, 'day_to': day_to,
        'active': 'ops_history',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def stock_reports(request):
    school = request.user.school
    items = list(InventoryItem.objects.filter(school=school, is_active=True))
    low = [i for i in items if i.is_low]
    total_value = sum(i.stock_value for i in items if i.stock_value is not None)
    per_dept = (InventoryTransaction.objects
                .filter(school=school, kind=InventoryTransaction.Kind.ISSUE)
                .values('department__name')
                .annotate(total=Sum('quantity'), count=Count('id'))
                .order_by('-total'))
    return render(request, 'staffops/inv_reports.html', {
        'items': items, 'low': low, 'total_value': total_value,
        'per_dept': per_dept, 'active': 'ops_reports',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def department_add(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if name:
            _, created = InventoryDepartment.objects.get_or_create(
                school=request.user.school, name=name)
            messages.success(request, f'Department "{name}" {"added" if created else "already exists"}.')
        return redirect('staffops:inv_issue')
    return redirect('staffops:inv_issue')


# ----------------------------------------------------------------------
# Shortage request queue (storekeeper side)
# ----------------------------------------------------------------------

@login_required
@ops_required(OpsRole.STOREKEEPER)
def shortage_queue(request):
    school = request.user.school
    status = request.GET.get('status', 'OPEN')
    reqs = (ShortageRequest.objects.filter(school=school)
            .select_related('item', 'reported_by'))
    if status == 'OPEN':
        reqs = reqs.filter(status__in=ShortageRequest.OPEN_STATUSES)
    elif status in ShortageRequest.Status.values:
        reqs = reqs.filter(status=status)
    order = {'CRITICAL': 0, 'HIGH': 1, 'NORMAL': 2, 'LOW': 3}
    reqs = sorted(reqs[:300], key=lambda r: (order.get(r.urgency, 4), -r.created_at.timestamp()))
    return render(request, 'staffops/inv_shortages.html', {
        'reqs': reqs, 'status': status, 'active': 'ops_shortages',
    })


@login_required
@ops_required(OpsRole.STOREKEEPER)
def shortage_review(request, pk):
    school = request.user.school
    req = get_object_or_404(
        ShortageRequest.objects.select_related('item', 'reported_by'), pk=pk, school=school)

    if request.method == 'POST':
        action = request.POST.get('action')
        remarks = request.POST.get('remarks', '').strip()
        notify_cook = True

        if action == 'reject':
            req.status = ShortageRequest.Status.REJECTED
            req.reviewed_by = request.user
            req.reviewed_at = timezone.now()
            req.remarks = remarks
            req.save()
            log_activity(request, f'Rejected shortage request #{req.pk} ({req.item.name})', category='UPDATE')
            messages.success(request, 'Request rejected.')

        elif action in ('approve', 'issue'):
            approved = _dec(request.POST.get('approved_quantity'), req.quantity_requested)
            if action == 'approve':
                req.status = ShortageRequest.Status.APPROVED
                req.approved_quantity = approved
                req.reviewed_by = request.user
                req.reviewed_at = timezone.now()
                req.remarks = remarks
                req.save()
                log_activity(request, f'Approved shortage request #{req.pk} — {approved} of {req.item.name}', category='UPDATE')
                messages.success(request, f'Approved {approved} {req.item.get_unit_display()} of {req.item.name}.')
            else:
                issue_qty = _dec(request.POST.get('issue_quantity'))
                if issue_qty is None or issue_qty <= 0:
                    messages.error(request, 'Enter the quantity being issued.')
                    return redirect('staffops:shortage_review', pk=pk)
                kitchen = InventoryDepartment.objects.filter(
                    school=school, name='Kitchen').first()
                try:
                    _record(req.item, InventoryTransaction.Kind.ISSUE, issue_qty,
                            request.user, department=kitchen,
                            requested_by=req.reported_by.get_full_name() if req.reported_by else 'Kitchen',
                            remarks=f'Shortage request #{req.pk}', shortage_request=req)
                except ValueError as e:
                    messages.error(request, str(e))
                    return redirect('staffops:shortage_review', pk=pk)
                req.issued_quantity = (req.issued_quantity or Decimal('0')) + issue_qty
                base = req.approved_quantity if req.approved_quantity is not None else req.quantity_requested
                req.status = (ShortageRequest.Status.FULFILLED if req.issued_quantity >= base
                              else ShortageRequest.Status.PARTIAL)
                req.reviewed_by = request.user
                req.reviewed_at = req.reviewed_at or timezone.now()
                req.remarks = remarks or req.remarks
                req.save()
                log_activity(request, f'Issued {issue_qty} {req.item.get_unit_display()} of {req.item.name} for shortage #{req.pk} → {req.get_status_display()}', category='UPDATE')
                messages.success(request, f'Issued {issue_qty} {req.item.get_unit_display()} — request is now {req.get_status_display()}.')
                req.item.refresh_from_db(fields=['quantity'])
                if req.item.is_low:
                    _notify_low_stock(request, req.item)

        elif action == 'review':
            req.status = ShortageRequest.Status.REVIEWED
            req.reviewed_by = request.user
            req.reviewed_at = timezone.now()
            req.remarks = remarks
            req.save()
            notify_cook = False
            messages.success(request, 'Marked as reviewed.')

        else:
            notify_cook = False
            messages.error(request, 'Unknown action.')

        if notify_cook and req.reported_by:
            notify(school, [req.reported_by],
                   title=f'Shortage request {req.get_status_display().lower()}: {req.item.name}',
                   body=(f'{req.item.name}: requested {req.quantity_requested}, '
                         f'issued {req.issued_quantity}. {remarks}').strip(),
                   kind=Notification.Kind.GENERIC,
                   dedupe_key=f'shortage-{req.pk}-{req.status}-{req.issued_quantity}',
                   actor=request.user)
        return redirect('staffops:shortage_queue')

    return render(request, 'staffops/inv_shortage_review.html', {
        'req': req, 'active': 'ops_shortages',
    })
