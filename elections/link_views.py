"""Voting station links — secure shareable voting URLs gated by a teacher PIN
(update blueprint §6, parallel to the assessment exam links).

Flow: admin creates a link for an election + assigns a teacher and prints the
personal PIN once. The teacher opens /vote/<token>/, types their PIN, and the
device unlocks into kiosk mode: each student enters their voter code, votes on
the shared ballot, and the station stays open for the next student until the
teacher ends the session.
"""
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.models import User, TeacherProfile
from .models import Election, VotingLink, VoterCode

logger = logging.getLogger(__name__)

MAX_PIN_TRIES = 5


def _admin_or_redirect(request):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage voting links.")
        return redirect('portal:dashboard')
    return None


def _election(request, pk):
    return get_object_or_404(Election, pk=pk, school=request.user.school)


# ----------------------------------------------------------------------
# Staff side — create/manage links on the election detail page
# ----------------------------------------------------------------------
@login_required
@require_POST
def voting_link_create(request, pk):
    """Create a voting station: assign a teacher, mint a personal PIN (shown once)."""
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election(request, pk)
    teacher = get_object_or_404(
        TeacherProfile, pk=request.POST.get('teacher'), school=request.user.school)
    label = request.POST.get('label', '').strip()[:100] or \
        f"Station {election.voting_links.count() + 1}"

    link = VotingLink.objects.create(
        school=election.school, election=election, teacher=teacher,
        label=label, created_by=request.user,
    )
    pin = VotingLink.new_pin()
    link.set_pin(pin)
    link.save(update_fields=['teacher_pin_hash'])

    # shown once on the election page — never stored in plaintext
    request.session[f'vlink_pin_{link.pk}'] = pin
    messages.success(
        request,
        f"Voting link created for {teacher.first_name} {teacher.last_name} — "
        f"their personal PIN is shown below. Note it now; it will not be shown again.")
    return redirect('elections:detail', pk=election.pk)


@login_required
@require_POST
def voting_link_action(request, pk, link_id):
    """pause / resume / close / delete a station, or reset the teacher PIN."""
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election(request, pk)
    link = get_object_or_404(VotingLink, pk=link_id, election=election)
    action = request.POST.get('action')

    if action == 'pause':
        link.status = VotingLink.Status.PAUSED
        link.save(update_fields=['status'])
        messages.info(request, "Voting link paused — the station is locked until resumed.")
    elif action == 'resume':
        link.status = VotingLink.Status.ACTIVE
        link.save(update_fields=['status'])
        messages.success(request, "Voting link re-activated.")
    elif action == 'close':
        link.status = VotingLink.Status.CLOSED
        link.save(update_fields=['status'])
        messages.info(request, "Voting link closed.")
    elif action == 'delete':
        link.delete()
        messages.info(request, "Voting link deleted.")
    elif action == 'reset_pin':
        pin = VotingLink.new_pin()
        link.set_pin(pin)
        link.save(update_fields=['teacher_pin_hash'])
        request.session[f'vlink_pin_{link.pk}'] = pin
        messages.success(request, "Teacher PIN reset — the new PIN is shown below.")
    return redirect('elections:detail', pk=election.pk)


# ----------------------------------------------------------------------
# Public station device — /vote/<token>/
# ----------------------------------------------------------------------
def _station_unlocked(request, link):
    return request.session.get(f'vote_station_{link.pk}') == link.pk


def voting_station(request, token):
    """Public: teacher-PIN gate, then a voter-code kiosk for that election."""
    link = get_object_or_404(
        VotingLink.objects.select_related('election', 'teacher'), token=token)
    election = link.election
    unlocked = _station_unlocked(request, link)
    tries_key = f'vlink_tries_{link.pk}'
    locked_out = request.session.get(tries_key, 0) >= MAX_PIN_TRIES

    if request.method == 'POST':
        act = request.POST.get('act')

        # Teacher PIN unlock — only while the link is ACTIVE
        if act == 'unlock' and not locked_out \
                and link.status == VotingLink.Status.ACTIVE:
            pin = request.POST.get('pin', '').strip()
            if link.check_pin(pin):
                request.session[f'vote_station_{link.pk}'] = link.pk
                request.session.pop(tries_key, None)
                unlocked = True
            else:
                tries = request.session.get(tries_key, 0) + 1
                request.session[tries_key] = tries
                locked_out = tries >= MAX_PIN_TRIES
                messages.error(request, "Wrong PIN." if not locked_out
                               else "Too many attempts — ask the returning officer to reset your PIN.")

        # Teacher ends the session (locks the device)
        elif act == 'lock' and unlocked:
            request.session.pop(f'vote_station_{link.pk}', None)
            unlocked = False

        # Student voter code — only while the station is unlocked AND active
        elif act == 'code' and unlocked and link.status != VotingLink.Status.ACTIVE:
            messages.error(request, "This voting station is paused — see the returning officer.")
        elif act == 'code' and unlocked:
            code = request.POST.get('code', '').strip().upper()
            vc = VoterCode.objects.filter(election=election, code__iexact=code).first()
            if not election.is_open:
                messages.error(request, "Voting is not open for this election.")
            elif not vc:
                messages.error(request, "Invalid voter code. Check the code and try again.")
            elif vc.is_used:
                messages.error(request, "This code has already been used to vote.")
            else:
                request.session['vote_code_id'] = vc.id
                request.session['vote_election_id'] = election.id
                request.session['vote_station_token'] = token
                return redirect('elections:ballot', pk=election.pk)

    return render(request, 'elections/vote_station.html', {
        'link': link, 'election': election,
        'unlocked': unlocked, 'locked_out': locked_out,
    })
