"""Privacy notice, communication preferences and public STOP views."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import communications as comms
from .models import MarketingSuppression


def _active_notice_or_none():
    return comms.active_notice()


@login_required
def privacy_review(request):
    """Versioned privacy update shown to migrated existing users.

    Acknowledgement is transparency-only. The promotional checkbox is optional,
    unchecked by default and independent of access to the service.
    """
    notice = _active_notice_or_none()
    profile = comms.profile_for(request.user, create=True)
    prefilled_number = '' if profile.whatsapp_number else comms.suggested_whatsapp_number(request.user, profile)
    if notice is None:
        messages.error(request, 'Privacy notice configuration is missing. Please contact support.')
        return redirect('portal:dashboard')

    if request.method == 'POST':
        try:
            comms.acknowledge_notice(
                request.user,
                method=comms.CommunicationEvent.Method.PRIVACY_PROMPT,
                marketing_opt_in=bool(request.POST.get('marketing_consent')),
                phone_number=request.POST.get('whatsapp_number', ''),
                contact_name=request.POST.get('contact_name', ''),
                authorization_confirmed=bool(request.POST.get('confirm_contact')),
                actor=request.user,
            )
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
        else:
            if prefilled_number and not comms.normalize_kenyan_phone(request.POST.get('whatsapp_number', '')):
                comms.record_number_clearance(
                    request.user, method=comms.CommunicationEvent.Method.PRIVACY_PROMPT,
                    actor=request.user)
            request.session.pop('privacy_notice_later', None)
            messages.success(request, 'Privacy notice acknowledged and communication preferences saved.')
            return redirect('portal:dashboard')

    return render(request, 'portal/communications/privacy_review.html', {
        'notice': notice,
        'profile': profile,
        'lawful_basis': comms.LAWFUL_BASIS,
        'whatsapp_number_display': comms.suggested_whatsapp_number(request.user, profile),
    })


@login_required
@require_POST
def privacy_review_later(request):
    """Do not lock users out: defer the migration prompt for this session."""
    notice = _active_notice_or_none()
    if notice:
        request.session['privacy_notice_later'] = notice.version
    return redirect(request.POST.get('next') or 'portal:dashboard')


@login_required
def communication_settings(request):
    """Permanent user settings page for WhatsApp and marketing preferences."""
    profile = comms.profile_for(request.user, create=True)
    prefilled_number = '' if profile.whatsapp_number else comms.suggested_whatsapp_number(request.user, profile)
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        try:
            if action == 'withdraw':
                comms.withdraw_marketing(
                    profile,
                    source=MarketingSuppression.Source.SETTINGS,
                    actor=request.user,
                    reason='Promotional consent withdrawn from account settings.',
                )
                success_message = 'Promotional WhatsApp consent withdrawn. Service messages are unaffected.'
            else:
                comms.update_preferences(
                    request.user,
                    phone_number=request.POST.get('whatsapp_number', ''),
                    contact_name=request.POST.get('contact_name', ''),
                    authorization_confirmed=bool(request.POST.get('confirm_contact')),
                    marketing_opt_in=bool(request.POST.get('marketing_consent')),
                )
                if prefilled_number and not comms.normalize_kenyan_phone(request.POST.get('whatsapp_number', '')):
                    comms.record_number_clearance(
                        request.user, method=comms.CommunicationEvent.Method.SETTINGS,
                        actor=request.user)
                success_message = 'Communication preferences saved.'
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
            return redirect('portal:communication_settings')
        messages.success(request, success_message)
        return redirect('portal:dashboard')

    events = []
    if profile:
        events = list(profile.user.communication_events.select_related('notice_version')[:12])
    suppression = comms.active_suppression(profile.whatsapp_number) if profile else None
    return render(request, 'portal/communications/settings.html', {
        'profile': profile,
        'events': events,
        'suppression': suppression,
        'marketing_allowed': comms.marketing_allowed(profile),
        'lawful_basis': comms.LAWFUL_BASIS,
        'notice': _active_notice_or_none(),
        'whatsapp_number_display': comms.suggested_whatsapp_number(request.user, profile),
    })


def marketing_stop(request):
    """Public no-login STOP page for WhatsApp marketing opt-outs.

    Opting out is intentionally low-friction. A STOP affects only promotional
    messaging; essential service communication remains governed by the school
    contract and account operation needs.
    """
    done = False
    phone = ''
    if request.method == 'POST':
        phone = request.POST.get('phone_number', '').strip()
        try:
            comms.withdraw_marketing(
                phone_number=phone,
                source=MarketingSuppression.Source.STOP_FORM,
                reason=request.POST.get('reason', '').strip() or 'STOP submitted through the public opt-out page.',
            )
            done = True
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
    return render(request, 'portal/communications/stop.html', {
        'done': done, 'phone': phone,
    })


def communication_policy(request):
    return render(request, 'portal/public/communication_policy.html', {
        'lawful_basis': comms.LAWFUL_BASIS,
    })
