from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def kes(value):
    """Format a decimal as KES with thousands separators: 12,500.00"""
    try:
        return f"{Decimal(str(value)):,.2f}"
    except Exception:
        return "0.00"


@register.filter
def status_color(status):
    """Bootstrap-ish color token for payroll/leave statuses."""
    return {
        'DRAFT': 'slate',
        'PENDING': 'amber',
        'APPROVED': 'sky',
        'RELEASED': 'emerald',
        'PAID': 'green',
        'REJECTED': 'rose',
        'CANCELLED': 'slate',
        'PRESENT': 'emerald',
        'ABSENT': 'rose',
        'HALF_DAY': 'amber',
        'ON_LEAVE': 'sky',
        'HOLIDAY': 'violet',
    }.get(status, 'slate')


@register.filter
def can_approve_payroll(user):
    from payroll.models import is_payroll_approver
    return user.is_authenticated and is_payroll_approver(user)
