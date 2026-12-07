import json
import logging
import os
import secrets
import string
from collections import defaultdict
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from portal.pdf_brand import add_pdf_watermark_and_footer
from portal.models import (
    User, Student, AcademicTerm, GradeDefinition, StreamDefinition, SchoolBranding,
    TeacherProfile,
)
from .models import (
    Election, ElectionPosition, ElectionCandidate, VoterCode, Vote,
    CampaignComment, VotingLink,
)
from portal.notifications import notify_election_closed, notify_election_declared

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _admin_or_redirect(request):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage elections.")
        return redirect('portal:dashboard')
    return None


def _station_key(student):
    """Polling station for a student: their stream, or the grade itself when the grade has no streams."""
    if student.stream_id:
        return f"stream:{student.stream_id}"
    return f"grade:{student.grade_id}"


def _station_label(student):
    if student.stream_id:
        stream = student.stream
        grade_name = stream.grade.name if stream and stream.grade else ''
        return f"{grade_name} {stream.name}".strip()
    return student.grade.name if student.grade else 'Unassigned'


def _school_stations(school):
    """All polling stations: every stream, plus grades that have no streams."""
    stations = []
    stream_grade_ids = set(
        StreamDefinition.objects.filter(school=school).values_list('grade_id', flat=True)
    )
    for stream in StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'):
        stations.append({
            'key': f"stream:{stream.id}",
            'label': f"{stream.grade.name} {stream.name}",
            'stream_id': stream.id,
            'grade_id': None,
        })
    for grade in GradeDefinition.objects.filter(school=school).exclude(id__in=stream_grade_ids).order_by('sequence'):
        stations.append({
            'key': f"grade:{grade.id}",
            'label': grade.name,
            'stream_id': None,
            'grade_id': grade.id,
        })
    return stations


def _election_or_404(request, pk):
    return get_object_or_404(Election, pk=pk, school=request.user.school)


def _school_display_name(school, branding):
    return (branding.report_card_name or school.name).upper() if branding else school.name.upper()


def _draw_signature_block(c, sig_path, line_x1, line_x2, line_y, label):
    """Draw a sign-off line with the signature image scaled and centred above
    it, and the signer label beneath it."""
    from reportlab.lib.units import inch
    from reportlab.lib.utils import ImageReader

    if sig_path and os.path.exists(sig_path):
        try:
            img = ImageReader(sig_path)
            iw, ih = img.getSize()
            scale = min((line_x2 - line_x1) * 0.8 / iw, 0.5 * inch / ih)
            sw, sh = iw * scale, ih * scale
            c.drawImage(img, (line_x1 + line_x2) / 2 - sw / 2, line_y + 3,
                        width=sw, height=sh, mask='auto')
        except Exception:
            pass
    c.line(line_x1, line_y, line_x2, line_y)
    c.drawCentredString((line_x1 + line_x2) / 2, line_y - 15, label)


def _draw_branding_header(c, school, branding, width, height):
    """Draw school logo, name and contact details at the top of a PDF page.

    Returns the y coordinate where document content can start.
    """
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.lib.utils import ImageReader

    y = height - 0.5 * inch
    logo_height = 0

    if branding and branding.logo:
        try:
            logo_path = branding.logo.path
            if logo_path and os.path.exists(logo_path):
                logo = ImageReader(logo_path)
                logo_w, logo_h = logo.getSize()
                scale = min(0.7 * inch / logo_h, 1.5 * inch / logo_w)
                scaled_h = logo_h * scale
                c.drawImage(logo, 0.5 * inch, y - scaled_h,
                            width=logo_w * scale, height=scaled_h, mask='auto')
                logo_height = scaled_h
        except Exception:
            pass

    text_y = y - (logo_height / 2) + 0.08 * inch if logo_height else y
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(width / 2, text_y, _school_display_name(school, branding))
    text_y -= 0.22 * inch

    detail_parts = []
    if school.motto:
        detail_parts.append(school.motto)
    if school.address:
        detail_parts.append(school.address.replace('\n', ' ').strip())
    if school.phone:
        detail_parts.append(f"Tel: {school.phone}")
    from portal.progress_pdf import _public_email
    public_email = _public_email(school.contact_email)
    if public_email:
        detail_parts.append(public_email)
    if detail_parts:
        c.setFont("Helvetica", 8)
        c.drawCentredString(width / 2, text_y, "  •  ".join(detail_parts))
        text_y -= 0.15 * inch

    c.setStrokeColor(colors.HexColor('#e2e8f0'))
    c.setLineWidth(0.5)
    c.line(0.5 * inch, text_y, width - 0.5 * inch, text_y)

    bottom = min(text_y, y - logo_height) if logo_height else text_y
    return bottom - 0.3 * inch


def _registry_queryset(election):
    """The voter registry: students issued a code; falls back to all active students."""
    codes = VoterCode.objects.filter(election=election)
    if codes.exists():
        return codes
    return None


def _results_data(election, station_key=None):
    """Compute the full results picture for an election (optionally one station)."""
    codes = list(
        VoterCode.objects.filter(election=election)
        .select_related('student__stream__grade', 'student__grade')
    )
    if not codes:
        # Registry = whole student registry when codes were never generated
        students = Student.objects.filter(
            school=election.school, is_alumni=False, is_removed=False
        ).select_related('stream__grade', 'grade')
        codes = [{'student': s, 'is_used': False} for s in students]

    def in_station(code):
        if station_key is None:
            return True
        return _station_key(code.student if isinstance(code, VoterCode) else code['student']) == station_key

    registry_rows = [c for c in codes if in_station(c)]
    registry = len(registry_rows)
    ballots = sum(1 for c in registry_rows if (c.is_used if isinstance(c, VoterCode) else c['is_used']))

    votes = Vote.objects.filter(election=election).select_related('candidate__student')
    if station_key:
        if station_key.startswith('stream:'):
            votes = votes.filter(station_stream_id=int(station_key.split(':')[1]))
        else:
            votes = votes.filter(station_grade_id=int(station_key.split(':')[1]), station_stream__isnull=True)

    vote_counts = defaultdict(int)
    for v in votes:
        vote_counts[v.candidate_id] += 1

    positions = []
    for position in election.positions.prefetch_related('candidates__student__stream__grade', 'candidates__student__grade'):
        candidates = [
            c for c in position.candidates.all()
            if c.status == ElectionCandidate.Status.SHORTLISTED
        ]
        if position.scope == ElectionPosition.Scope.STATION and station_key:
            candidates = [c for c in candidates if _station_key(c.student) == station_key]

        rows = []
        total_votes = 0
        for cand in candidates:
            count = vote_counts.get(cand.id, 0)
            total_votes += count
            rows.append({'candidate': cand, 'votes': count})
        rows.sort(key=lambda r: -r['votes'])

        top = rows[0]['votes'] if rows else 0
        tied = [r for r in rows if r['votes'] == top and top > 0]
        unopposed = [r for r in rows if r['candidate'].declared_unopposed]
        abstained = max(ballots - total_votes, 0)

        positions.append({
            'position': position,
            'rows': [{
                'candidate': r['candidate'],
                'votes': r['votes'],
                'pct_cast': round(100 * r['votes'] / total_votes, 1) if total_votes else 0,
                'pct_registry': round(100 * r['votes'] / registry, 1) if registry else 0,
                'winner': (top > 0 and r['votes'] == top and len(tied) == 1)
                          or r['candidate'].declared_unopposed,
                'unopposed': r['candidate'].declared_unopposed,
                'tied': top > 0 and r['votes'] == top and len(tied) > 1,
            } for r in rows],
            'total_votes': total_votes,
            'abstained': abstained,
            'not_voted': max(registry - ballots, 0),
            'winner': (unopposed[0]['candidate'] if unopposed
                       else (tied[0]['candidate'] if len(tied) == 1 and top > 0 else None)),
            'is_tie': len(tied) > 1 and not unopposed,
        })

    return {
        'registry': registry,
        'ballots': ballots,
        'turnout_pct': round(100 * ballots / registry, 1) if registry else 0,
        'positions': positions,
    }


def _station_stats(election):
    """Turnout per polling station (stream, or stream-less grade)."""
    codes = list(
        VoterCode.objects.filter(election=election)
        .select_related('student__stream__grade', 'student__grade')
    )
    if not codes:
        # Fall back to the raw student registry before codes are generated
        codes = [
            {'student': s, 'is_used': False}
            for s in Student.objects.filter(school=election.school, is_alumni=False, is_removed=False)
            .select_related('stream__grade', 'grade')
        ]

    def _student(c):
        return c.student if isinstance(c, VoterCode) else c['student']

    rows = []
    for station in _school_stations(election.school):
        if station['stream_id']:
            members = [c for c in codes if _student(c).stream_id == station['stream_id']]
        else:
            members = [c for c in codes
                       if _student(c).grade_id == station['grade_id'] and not _student(c).stream_id]
        registry = len(members)
        cast = sum(1 for c in members if (c.is_used if isinstance(c, VoterCode) else c['is_used']))
        rows.append({
            **station,
            'registry': registry,
            'cast': cast,
            'pct': round(100 * cast / registry, 1) if registry else 0,
        })
    return rows


def _tally_series(election):
    """Cumulative ballots over time + linear projection to the voting close."""
    used = list(
        VoterCode.objects.filter(election=election, is_used=True, used_at__isnull=False)
        .values_list('used_at', flat=True).order_by('used_at')
    )
    if not used:
        return {'points': [], 'projected': None}

    start = election.voting_opens or used[0]
    end = election.voting_closes or used[-1]
    now = timezone.now()
    span = max((end - start).total_seconds(), 3600)

    buckets = []
    for u in used:
        frac = min(max((u - start).total_seconds() / span, 0), 1)
        buckets.append(frac)

    points, seen = [], {}
    for i, frac in enumerate(buckets, start=1):
        seen[round(frac, 4)] = i
    points = sorted(seen.items())

    elapsed = min(max((now - start).total_seconds() / span, 0.01), 1)
    projected = round(len(used) / elapsed)
    return {'points': points, 'projected': min(projected, VoterCode.objects.filter(election=election).count() or projected)}


# ----------------------------------------------------------------------
# Admin — elections list & creation
# ----------------------------------------------------------------------
@login_required
def election_list(request):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    school = request.user.school

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        term_id = request.POST.get('academic_term') or None
        if not title:
            messages.error(request, "Election title is required.")
        else:
            election = Election.objects.create(
                school=school, title=title, academic_term_id=term_id
            )
            for i, (name, scope) in enumerate(Election.DEFAULT_POSITIONS):
                ElectionPosition.objects.create(
                    school=school, election=election, name=name, scope=scope, order=i
                )
            messages.success(request, f"Election '{title}' created with default positions. Add candidates to get started.")
            return redirect('elections:detail', pk=election.pk)

    elections = Election.objects.filter(school=school).annotate(
        candidate_count=Count('candidates', distinct=True),
        vote_count=Count('votes', distinct=True),
        voter_count=Count('voter_codes', distinct=True),
    ).prefetch_related('positions')
    terms = AcademicTerm.objects.filter(school=school).order_by('-year', '-id')
    return render(request, 'elections/list.html', {
        'elections': elections, 'terms': terms, 'active': 'elections',
    })


@login_required
def election_detail(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    school = request.user.school

    positions = election.positions.prefetch_related(
        'candidates__student__stream__grade', 'candidates__student__grade'
    )
    # A candidate can be declared winner unopposed when they are the only
    # non-rejected candidate for the position.
    for position in positions:
        active_cands = [
            c for c in position.candidates.all()
            if c.status != ElectionCandidate.Status.REJECTED
        ]
        position.unopposed_candidate = active_cands[0] if len(active_cands) == 1 else None

    candidates = ElectionCandidate.objects.filter(election=election).select_related(
        'student__stream__grade', 'student__grade', 'position'
    )
    funnel = {s: candidates.filter(status=s).count() for s, _ in ElectionCandidate.Status.choices}
    vetting_schedule = candidates.filter(
        vetting_at__isnull=False
    ).exclude(status=ElectionCandidate.Status.REJECTED).order_by('vetting_at')

    students = Student.objects.filter(school=school, is_alumni=False, is_removed=False).select_related('grade', 'stream').order_by('first_name', 'last_name')
    codes = VoterCode.objects.filter(election=election)
    stations = _school_stations(school)

    # Voting station links + one-time PIN reveals from create/reset
    voting_links = election.voting_links.select_related('teacher')
    vlink_pins = {}
    for vl in voting_links:
        pin = request.session.pop(f'vlink_pin_{vl.pk}', None)
        if pin:
            vlink_pins[vl.pk] = pin

    # Shareable public booth link (update2 blueprint §2)
    booth_url = request.build_absolute_uri(f'/v/{election.ensure_vote_token()}/')

    return render(request, 'elections/detail.html', {
        'election': election,
        'positions': positions,
        'candidates': candidates,
        'funnel': funnel,
        'vetting_schedule': vetting_schedule,
        'students': students,
        'codes_count': codes.count(),
        'codes_used': codes.filter(is_used=True).count(),
        'stations': stations,
        'voting_links': voting_links,
        'vlink_pins': vlink_pins,
        'booth_url': booth_url,
        'booth_qr': _vote_qr_data_uri(booth_url),
        'turnout_used': codes.filter(is_used=True).count(),
        'turnout_total': codes.count(),
        'terms': AcademicTerm.objects.filter(school=school).order_by('-year', '-id'),
        'teachers': TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name'),
        'statuses': ElectionCandidate.Status.choices,
        'active': 'elections',
    })


@login_required
@require_POST
def election_status(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    action = request.POST.get('action')

    transitions = {
        'open': (Election.Status.DRAFT, Election.Status.OPEN),
        'close': (Election.Status.OPEN, Election.Status.CLOSED),
        'declare': (Election.Status.CLOSED, Election.Status.DECLARED),
        'reopen': (Election.Status.CLOSED, Election.Status.OPEN),
        'back_to_draft': (Election.Status.OPEN, Election.Status.DRAFT),
    }
    if action not in transitions:
        messages.error(request, "Unknown action.")
        return redirect('elections:detail', pk=pk)

    expected, new_status = transitions[action]
    if election.status != expected:
        messages.error(request, f"Cannot {action} an election in '{election.get_status_display()}' state.")
        return redirect('elections:detail', pk=pk)

    if action == 'open':
        shortlisted = ElectionCandidate.objects.filter(
            election=election, status=ElectionCandidate.Status.SHORTLISTED
        ).exists()
        if not shortlisted:
            messages.error(request, "Shortlist at least one candidate before opening the vote.")
            return redirect('elections:detail', pk=pk)
        election.voting_opens = election.voting_opens or timezone.now()
    if action == 'close':
        election.voting_closes = election.voting_closes or timezone.now()

    election.status = new_status
    election.save()

    if action == 'close':
        notify_election_closed(election, actor=request.user)
    elif action == 'declare':
        notify_election_declared(election, actor=request.user)

    messages.success(request, f"Election is now {election.get_status_display()}.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def vote_link_action(request, pk):
    """Admin: enable/disable the public shareable voting link or rotate its
    token (revokes the old link if it leaked)."""
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    action = request.POST.get('action')
    if action == 'toggle':
        election.vote_link_enabled = not election.vote_link_enabled
        election.save(update_fields=['vote_link_enabled'])
        state = 'enabled' if election.vote_link_enabled else 'disabled'
        messages.success(request, f"Public voting link {state}.")
    elif action == 'regenerate':
        election.rotate_vote_token()
        messages.success(request, "Voting link regenerated — the previous link now returns Not Found.")
    return redirect('elections:detail', pk=pk)


def _vote_qr_data_uri(absolute_url):
    """QR PNG for the share link, as a data URI (no static file needed)."""
    import base64
    import io
    import qrcode
    qr = qrcode.QRCode(box_size=6, border=1)
    qr.add_data(absolute_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color='black', back_color='white')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


@login_required
@require_POST
def election_update(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    election.title = request.POST.get('title', election.title).strip() or election.title
    term_id = request.POST.get('academic_term') or None
    election.academic_term_id = term_id
    officer_id = request.POST.get('returning_officer') or None
    election.returning_officer = TeacherProfile.objects.filter(
        pk=officer_id, school=request.user.school
    ).first() if officer_id else None
    for field in ('voting_opens', 'voting_closes'):
        raw = request.POST.get(field)
        setattr(election, field, parse_datetime(raw) if raw else None)
    election.save()
    messages.success(request, "Election settings updated.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def election_delete(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    if election.votes.exists():
        messages.error(request, "Cannot delete an election that already has votes in the ballot box.")
        return redirect('elections:detail', pk=pk)
    election.delete()
    messages.success(request, "Election deleted.")
    return redirect('elections:list')


# ----------------------------------------------------------------------
# Admin — positions
# ----------------------------------------------------------------------
@login_required
@require_POST
def position_add(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    name = request.POST.get('name', '').strip()
    scope = request.POST.get('scope', ElectionPosition.Scope.SCHOOL)
    if not name:
        messages.error(request, "Position name is required.")
    elif scope not in ElectionPosition.Scope.values:
        messages.error(request, "Invalid scope.")
    elif ElectionPosition.objects.filter(election=election, name__iexact=name).exists():
        messages.error(request, f"A position named '{name}' already exists.")
    else:
        ElectionPosition.objects.create(
            school=request.user.school, election=election, name=name,
            scope=scope, order=election.positions.count(),
        )
        messages.success(request, f"Position '{name}' added.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def position_delete(request, pk, position_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    position = get_object_or_404(ElectionPosition, pk=position_id, election__pk=pk, election__school=request.user.school)
    if position.votes.exists():
        messages.error(request, "Cannot delete a position that already has votes.")
    else:
        position.delete()
        messages.success(request, "Position removed.")
    return redirect('elections:detail', pk=pk)


# ----------------------------------------------------------------------
# Admin — candidates pipeline
# ----------------------------------------------------------------------
@login_required
@require_POST
def candidate_add(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    position = get_object_or_404(ElectionPosition, pk=request.POST.get('position'), election=election)
    student = get_object_or_404(Student, pk=request.POST.get('student'), school=request.user.school, is_alumni=False, is_removed=False)

    if position.scope == ElectionPosition.Scope.STATION and not (student.stream_id or student.grade_id):
        messages.error(request, "This student has no polling station (stream or grade).")
        return redirect('elections:detail', pk=pk)

    _, created = ElectionCandidate.objects.get_or_create(
        school=request.user.school, election=election, position=position, student=student
    )
    if created:
        messages.success(request, f"{student.first_name} {student.last_name} added to {position.name}.")
    else:
        messages.error(request, "That student is already a candidate for this position.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def candidate_status(request, pk, candidate_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    candidate = get_object_or_404(
        ElectionCandidate, pk=candidate_id, election__pk=pk, election__school=request.user.school
    )
    action = request.POST.get('action')
    if action == 'advance':
        nxt = candidate.next_status()
        if nxt:
            candidate.status = nxt
            if nxt == ElectionCandidate.Status.VETTED and not candidate.vetting_at:
                candidate.vetting_at = timezone.now()
            candidate.save()
            messages.success(request, f"{candidate.student.first_name} → {candidate.get_status_display()}.")
    elif action == 'reject':
        candidate.status = ElectionCandidate.Status.REJECTED
        candidate.declared_unopposed = False
        candidate.save()
        messages.success(request, f"{candidate.student.first_name} rejected.")
    elif action == 'reset':
        candidate.status = ElectionCandidate.Status.APPLIED
        candidate.declared_unopposed = False
        candidate.save()
        messages.success(request, f"{candidate.student.first_name} moved back to Applied.")
    elif action == 'declare_unopposed':
        opponents = candidate.position.candidates.exclude(pk=candidate.pk).exclude(
            status=ElectionCandidate.Status.REJECTED
        )
        if opponents.exists():
            messages.error(request, f"{candidate.position.name} still has other candidates — cannot declare unopposed.")
        else:
            candidate.declared_unopposed = True
            candidate.status = ElectionCandidate.Status.SHORTLISTED
            candidate.save()
            messages.success(request, f"{candidate.student.first_name} declared winner of {candidate.position.name} — unopposed.")
    elif action == 'revoke_unopposed':
        candidate.declared_unopposed = False
        candidate.save()
        messages.success(request, "Unopposed declaration revoked.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def candidate_update(request, pk, candidate_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    candidate = get_object_or_404(
        ElectionCandidate, pk=candidate_id, election__pk=pk, election__school=request.user.school
    )
    candidate.manifesto = request.POST.get('manifesto', candidate.manifesto)
    candidate.campaign_message = request.POST.get('campaign_message', candidate.campaign_message)
    raw_vetting = request.POST.get('vetting_at')
    candidate.vetting_at = parse_datetime(raw_vetting) if raw_vetting else None
    if request.FILES.get('photo'):
        candidate.photo = request.FILES['photo']
    if request.FILES.get('poster'):
        candidate.poster = request.FILES['poster']
    if request.POST.get('remove_photo') == 'true':
        candidate.photo = None
    if request.POST.get('remove_poster') == 'true':
        candidate.poster = None
    candidate.save()
    messages.success(request, "Candidate updated.")
    return redirect('elections:detail', pk=pk)


@login_required
@require_POST
def candidate_delete(request, pk, candidate_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    candidate = get_object_or_404(
        ElectionCandidate, pk=candidate_id, election__pk=pk, election__school=request.user.school
    )
    if candidate.votes.exists():
        messages.error(request, "Cannot remove a candidate who already has votes.")
    else:
        candidate.delete()
        messages.success(request, "Candidate removed.")
    return redirect('elections:detail', pk=pk)


# ----------------------------------------------------------------------
# Admin — voter codes
# ----------------------------------------------------------------------
@login_required
@require_POST
def codes_generate(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    school = request.user.school

    existing = set(VoterCode.objects.filter(election=election).values_list('student_id', flat=True))
    students = Student.objects.filter(school=school, is_alumni=False, is_removed=False).exclude(id__in=existing)

    used_codes = set(VoterCode.objects.values_list('code', flat=True))
    created = 0
    for student in students.iterator():
        code = VoterCode.generate_code()
        while code in used_codes:
            code = VoterCode.generate_code()
        used_codes.add(code)
        VoterCode.objects.create(school=school, election=election, student=student, code=code)
        created += 1

    messages.success(request, f"Generated {created} new voter code(s). Total: {election.voter_codes.count()}.")
    return redirect('elections:detail', pk=pk)


@login_required
def codes_print(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)
    codes = VoterCode.objects.filter(election=election).select_related(
        'student__stream__grade', 'student__grade'
    ).order_by('student__grade__sequence', 'student__stream__name', 'student__admission_number')
    rows = [{'code': c, 'station': _station_label(c.student)} for c in codes]
    branding = SchoolBranding.objects.filter(school=election.school).first()
    return render(request, 'elections/codes_print.html', {
        'election': election, 'rows': rows, 'branding': branding,
    })


# ----------------------------------------------------------------------
# Admin — candidate application form (printable)
# ----------------------------------------------------------------------
@login_required
def candidate_application(request, pk, candidate_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    candidate = get_object_or_404(
        ElectionCandidate.objects.select_related(
            'student__grade', 'student__stream', 'position', 'election'
        ),
        pk=candidate_id, election__pk=pk, election__school=request.user.school,
    )
    branding = SchoolBranding.objects.filter(school=candidate.election.school).first()
    return render(request, 'elections/application_form.html', {
        'candidate': candidate, 'election': candidate.election, 'branding': branding,
    })


# ----------------------------------------------------------------------
# Public — voting
# ----------------------------------------------------------------------
def _get_voter(request, election):
    code_id = request.session.get('vote_code_id')
    if not code_id:
        return None
    return VoterCode.objects.filter(
        pk=code_id, election=election, is_used=False
    ).select_related('student__stream__grade', 'student__grade').first()


def _vote_gate(request, election):
    """Shared code-entry logic for the public booth — includes a per-device
    lockout after 5 bad codes (update2 blueprint §2 security rule)."""
    tries_key = f'vote_tries_{election.pk}'
    locked_out = request.session.get(tries_key, 0) >= 5

    if request.method == 'POST' and not locked_out:
        code = request.POST.get('code', '').strip().upper()
        vc = VoterCode.objects.filter(election=election, code__iexact=code).first()
        if not vc:
            # Harmonized sign-in (FB-2026-00092): a learner may also enter
            # their admission number + portal PIN — resolves to their
            # one-time voter code for this election.
            adm = (request.POST.get('admission_number') or '').strip()
            pin = (request.POST.get('pin') or '').strip()
            if adm and pin:
                student = Student.objects.filter(
                    school=election.school, admission_number__iexact=adm,
                    is_alumni=False, is_removed=False).first()
                if student and student.check_exam_pin(pin):
                    vc = VoterCode.objects.filter(election=election, student=student).first()
        if not election.is_open:
            messages.error(request, "Voting is not open for this election.")
        elif not vc or vc.is_used:
            tries = request.session.get(tries_key, 0) + 1
            request.session[tries_key] = tries
            if tries >= 5:
                locked_out = True
                messages.error(request, "Too many wrong codes. This device is locked — ask an official for help.")
            elif not vc:
                messages.error(request, "Invalid credentials. Check and try again.")
            else:
                messages.error(request, "This code has already been used to vote.")
        else:
            request.session.pop(tries_key, None)
            request.session['vote_code_id'] = vc.id
            request.session['vote_election_id'] = election.id
            logger.info("vote-code-ok election=%s", election.pk)
            return redirect('elections:ballot', pk=election.pk)

    return render(request, 'elections/vote_gate.html', {
        'election': election, 'locked_out': locked_out,
    })


def vote_gate(request, pk):
    """Legacy URL — forwards to the shareable token booth."""
    election = get_object_or_404(Election, pk=pk)
    return redirect('elections:booth', token=election.ensure_vote_token())


def vote_booth(request, token):
    """Public shareable voting booth — /v/<token>/ — code-only, no account.
    Disabled or leaked links are cut off here (enable toggle + regenerate)."""
    election = get_object_or_404(Election, vote_token=token)
    if not election.vote_link_enabled:
        return render(request, 'elections/vote_disabled.html',
                      {'election': election}, status=403)
    return _vote_gate(request, election)


def vote_ballot(request, pk):
    """Public: the ballot — institution-wide posts plus the voter's own station posts."""
    election = get_object_or_404(Election, pk=pk)

    # Access gate: booth voters are governed by the shareable-link toggle;
    # station voters (kiosk) by that station's live status. Disabling the
    # link or pausing a station stops in-flight sessions too.
    station_token = request.session.get('vote_station_token')
    if station_token:
        station_open = VotingLink.objects.filter(
            election=election, token=station_token,
            status=VotingLink.Status.ACTIVE).exists()
        if not station_open:
            return render(request, 'elections/vote_disabled.html',
                          {'election': election}, status=403)
    elif not election.vote_link_enabled:
        return render(request, 'elections/vote_disabled.html',
                      {'election': election}, status=403)

    voter = _get_voter(request, election)
    if not voter:
        messages.error(request, "Enter your voter code first.")
        return redirect('elections:vote', pk=pk)
    if not election.is_open:
        messages.error(request, "Voting is not open for this election.")
        return redirect('elections:vote', pk=pk)

    voter_station = _station_key(voter.student)
    school_posts, station_posts, presented_positions = [], [], []
    for position in election.positions.prefetch_related('candidates__student__stream__grade', 'candidates__student__grade'):
        candidates = [c for c in position.candidates.all() if c.status == ElectionCandidate.Status.SHORTLISTED]
        if position.scope == ElectionPosition.Scope.STATION:
            candidates = [c for c in candidates if _station_key(c.student) == voter_station]
            if not candidates:
                continue  # station post not on this voter's ballot — no selection required
            station_posts.append({'position': position, 'candidates': candidates})
        else:
            school_posts.append({'position': position, 'candidates': candidates})
        presented_positions.append(position)

    if request.method == 'POST':
        errors = []
        selections = {}
        for position in presented_positions:
            raw = request.POST.get(f'pos_{position.id}')
            if not raw:
                errors.append(f"Make a choice for {position.name} (or select Abstain).")
                continue
            selections[position.id] = raw

        if not errors:
            try:
                with transaction.atomic():
                    vc = VoterCode.objects.select_for_update().get(pk=voter.pk)
                    if vc.is_used:
                        raise ValueError("This code has already been used.")

                    for position in presented_positions:
                        raw = selections.get(position.id)
                        if raw == 'abstain':
                            continue
                        candidate = ElectionCandidate.objects.filter(
                            pk=raw, position=position, election=election,
                            status=ElectionCandidate.Status.SHORTLISTED,
                        ).select_related('student').first()
                        if not candidate:
                            raise ValueError("Invalid selection submitted.")
                        if position.scope == ElectionPosition.Scope.STATION \
                                and _station_key(candidate.student) != voter_station:
                            raise ValueError("Invalid selection submitted.")
                        Vote.objects.create(
                            school=election.school, election=election, position=position,
                            candidate=candidate,
                            station_stream=voter.student.stream,
                            station_grade=voter.student.grade if not voter.student.stream_id else None,
                        )

                    vc.is_used = True
                    vc.used_at = timezone.now()
                    vc.save(update_fields=['is_used', 'used_at'])
                    # Event log only — never which candidate a code picked.
                    logger.info(
                        "vote-cast election=%s station=%s", election.pk, voter_station)
            except ValueError as exc:
                errors.append(str(exc))

        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            request.session.pop('vote_code_id', None)
            request.session.pop('vote_election_id', None)
            return redirect('elections:vote_done', pk=pk)

    return render(request, 'elections/ballot.html', {
        'election': election,
        'voter': voter,
        'station_label': _station_label(voter.student),
        'school_posts': school_posts,
        'station_posts': station_posts,
    })


def vote_done(request, pk):
    election = get_object_or_404(Election, pk=pk)
    # Station kiosk mode: offer a straight return to the voter-code entry for
    # the next student while the teacher's unlock session is still active.
    token = request.session.get('vote_station_token')
    station_url = f'/vote/{token}/' if token else None
    return render(request, 'elections/vote_done.html', {
        'election': election, 'station_url': station_url,
    })


# ----------------------------------------------------------------------
# Public — campaign corner
# ----------------------------------------------------------------------
def campaign(request, pk):
    election = get_object_or_404(Election, pk=pk)
    candidates = ElectionCandidate.objects.filter(
        election=election, status=ElectionCandidate.Status.SHORTLISTED
    ).select_related('student__grade', 'student__stream', 'position')

    if request.method == 'POST':
        name = request.POST.get('author_name', '').strip()[:100]
        body = request.POST.get('body', '').strip()
        candidate_id = request.POST.get('candidate') or None
        if name and body:
            CampaignComment.objects.create(
                school=election.school, election=election,
                candidate_id=candidate_id, author_name=name, body=body,
            )
            messages.success(request, "Your comment has been posted.")
            return redirect('elections:campaign', pk=pk)
        messages.error(request, "Name and comment are required.")

    comments = election.comments.filter(is_hidden=False).select_related('candidate__student', 'candidate__position')
    return render(request, 'elections/campaign.html', {
        'election': election, 'candidates': candidates, 'comments': comments,
    })


@login_required
@require_POST
def comment_toggle(request, pk, comment_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    comment = get_object_or_404(CampaignComment, pk=comment_id, election__pk=pk, election__school=request.user.school)
    comment.is_hidden = not comment.is_hidden
    comment.save(update_fields=['is_hidden'])
    return redirect('elections:detail', pk=pk)


# ----------------------------------------------------------------------
# Admin — results dashboard, PDFs, certificates
# ----------------------------------------------------------------------
@login_required
def results(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    election = _election_or_404(request, pk)

    station_filter = request.GET.get('station') or None
    data = _results_data(election, station_filter)
    stations = _school_stations(election.school)
    station_rows = _station_stats(election)
    series = _tally_series(election)
    comments = election.comments.select_related('candidate__student')

    return render(request, 'elections/results.html', {
        'election': election,
        'data': data,
        'stations': stations,
        'station_rows': station_rows,
        'station_filter': station_filter,
        'tally_series': json.dumps(series['points']),
        'projected_total': series['projected'],
        'comments': comments,
        'active': 'elections',
    })


def _results_pdf(request, election, station=None):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors

    buffer_key = station or 'compiled'
    data = _results_data(election, station)
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="election_results_{election.pk}_{buffer_key}.pdf"'

    c = canvas.Canvas(response, pagesize=A4)
    width, height = A4
    school = election.school
    branding = SchoolBranding.objects.filter(school=school).first()

    y = _draw_branding_header(c, school, branding, width, height)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, f"Election Results — {election.title}")
    y -= 18
    c.setFont("Helvetica", 10)
    station_label = 'All Polling Stations' if not station else next(
        (s['label'] for s in _school_stations(school) if s['key'] == station), station)
    c.drawString(50, y, f"Scope: {station_label}   |   Generated: {timezone.now():%d %b %Y %H:%M}")
    y -= 14
    c.drawString(50, y, f"Registry: {data['registry']}   Ballots cast: {data['ballots']}   Turnout: {data['turnout_pct']}%")
    y -= 10
    c.setStrokeColor(colors.lightgrey)
    c.line(50, y, width - 50, y)
    y -= 25

    for block in data['positions']:
        position = block['position']
        if y < 160:
            add_pdf_watermark_and_footer(c, school)
            c.showPage()
            y = height - 50
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, y, position.name)
        c.setFont("Helvetica-Oblique", 9)
        c.drawRightString(width - 50, y, position.get_scope_display())
        y -= 8
        c.line(50, y, width - 50, y)
        y -= 18

        if not block['rows']:
            c.setFont("Helvetica-Oblique", 10)
            c.drawString(60, y, "No shortlisted candidates.")
            y -= 20
            continue

        for row in block['rows']:
            cand = row['candidate']
            name = f"{cand.student.first_name} {cand.student.last_name}"
            c.setFont("Helvetica-Bold" if row['winner'] else "Helvetica", 10)
            label = f"{name} — {row['votes']} vote(s) ({row['pct_cast']}% of cast, {row['pct_registry']}% of registry)"
            if row['winner'] and row['unopposed']:
                label += "  ★ WINNER — UNOPPOSED"
            elif row['winner']:
                label += "  ★ WINNER"
            elif row['tied']:
                label += "  (tied)"
            c.drawString(60, y, label)
            y -= 15
        c.setFont("Helvetica-Oblique", 9)
        c.drawString(60, y, f"Abstained: {block['abstained']}   Not voted: {block['not_voted']}")
        y -= 25

    # Declaration signatures — Returning Officer (teacher) + Head of Institution
    if y < 140:
        add_pdf_watermark_and_footer(c, school)
        c.showPage()
        y = height - 50
    y = max(y - 20, 120)
    officer = election.returning_officer
    c.setFont("Helvetica", 10)
    c.setFillColor(colors.HexColor('#0f172a'))

    officer_label = "Returning Officer"
    if officer:
        officer_label = f"{officer.first_name} {officer.last_name} — {officer_label}"
    _draw_signature_block(
        c,
        officer.signature.path if officer and officer.signature else None,
        50, 240, y, officer_label,
    )

    head_title = branding.get_head_designation_display() if branding else "Head of Institution"
    head_label = head_title
    if branding and branding.head_name:
        head_label = f"{branding.head_name} — {head_title}"
    _draw_signature_block(
        c,
        branding.head_signature.path if branding and branding.head_signature else None,
        width - 240, width - 50, y, head_label,
    )

    c.setFont("Helvetica-Oblique", 8)
    c.drawString(50, 40, "Generated by Mwalimu Ease — Election Management")
    add_pdf_watermark_and_footer(c, school)
    c.showPage()
    c.save()
    return response


@login_required
def results_pdf(request, pk):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    from portal.payments import pdf_gate_school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    election = _election_or_404(request, pk)
    return _results_pdf(request, election, station=request.GET.get('station') or None)


@login_required
def certificate_pdf(request, pk, position_id):
    redirect_resp = _admin_or_redirect(request)
    if redirect_resp:
        return redirect_resp
    from portal.payments import pdf_gate_school
    denied = pdf_gate_school(request)
    if denied:
        return denied
    election = _election_or_404(request, pk)
    if election.status not in (Election.Status.CLOSED, Election.Status.DECLARED):
        messages.error(request, "Certificates are available after voting closes.")
        return redirect('elections:results', pk=pk)

    position = get_object_or_404(ElectionPosition, pk=position_id, election=election)
    station = request.GET.get('station') or None
    data = _results_data(election, station)
    block = next((b for b in data['positions'] if b['position'].id == position.id), None)
    winner = block['winner'] if block else None
    if not winner:
        messages.error(request, "No clear winner for this position yet.")
        return redirect('elections:results', pk=pk)

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import inch
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="certificate_{position.name.replace(" ", "_")}.pdf"'
    c = canvas.Canvas(response, pagesize=landscape(A4))
    width, height = landscape(A4)
    school = election.school
    branding = SchoolBranding.objects.filter(school=school).first()

    c.setStrokeColor(colors.HexColor('#4f46e5'))
    c.setLineWidth(6)
    c.rect(30, 30, width - 60, height - 60)
    c.setLineWidth(1.5)
    c.rect(42, 42, width - 84, height - 84)

    y = height - 60
    if branding and branding.logo:
        try:
            logo_path = branding.logo.path
            if logo_path and os.path.exists(logo_path):
                logo = ImageReader(logo_path)
                logo_w, logo_h = logo.getSize()
                scale = min(0.7 * inch / logo_h, 1.6 * inch / logo_w)
                scaled_w, scaled_h = logo_w * scale, logo_h * scale
                c.drawImage(logo, (width - scaled_w) / 2, y - scaled_h,
                            width=scaled_w, height=scaled_h, mask='auto')
                y -= scaled_h + 22
        except Exception:
            pass

    c.setFont("Helvetica-Bold", 15)
    c.setFillColor(colors.HexColor('#64748b'))
    c.drawCentredString(width / 2, y, _school_display_name(school, branding))
    y -= 18
    if school.motto:
        c.setFont("Helvetica-Oblique", 10)
        c.drawCentredString(width / 2, y, school.motto)
        y -= 18
    y -= 30

    c.setFont("Helvetica-Bold", 34)
    c.setFillColor(colors.HexColor('#4f46e5'))
    c.drawCentredString(width / 2, y, "CERTIFICATE OF ELECTION")
    y -= 40

    c.setFont("Helvetica", 13)
    c.setFillColor(colors.HexColor('#334155'))
    c.drawCentredString(width / 2, y, "This is to certify that")
    y -= 45

    student = winner.student
    c.setFont("Helvetica-Bold", 30)
    c.setFillColor(colors.HexColor('#0f172a'))
    c.drawCentredString(width / 2, y, f"{student.first_name} {student.last_name}")
    y -= 35

    votes = next(r['votes'] for r in block['rows'] if r['candidate'].id == winner.id)
    c.setFont("Helvetica", 13)
    c.setFillColor(colors.HexColor('#334155'))
    c.drawCentredString(width / 2, y,
                        f"was duly elected {position.name} in the {election.title}")
    y -= 22
    if winner.declared_unopposed:
        c.drawCentredString(width / 2, y, "having been elected UNOPPOSED")
    else:
        c.drawCentredString(width / 2, y, f"with {votes} vote(s)")

    officer = election.returning_officer

    c.setFillColor(colors.HexColor('#0f172a'))
    c.setFont("Helvetica", 10)

    # Returning Officer — a teacher appointed by the admin for this election
    officer_label = "Returning Officer"
    if officer:
        officer_label = f"{officer.first_name} {officer.last_name} — {officer_label}"
    _draw_signature_block(
        c,
        officer.signature.path if officer and officer.signature else None,
        90, 290, 105, officer_label,
    )

    # Head of Institution — general authority
    head_title = branding.get_head_designation_display() if branding else "Head of Institution"
    head_label = head_title
    if branding and branding.head_name:
        head_label = f"{branding.head_name} — {head_title}"
    _draw_signature_block(
        c,
        branding.head_signature.path if branding and branding.head_signature else None,
        width - 290, width - 90, 105, head_label,
    )

    c.setFont("Helvetica", 11)
    c.drawString(90, 62, f"Date: {timezone.now():%d %B %Y}")

    if branding and branding.school_stamp:
        try:
            if os.path.exists(branding.school_stamp.path):
                c.drawImage(branding.school_stamp.path, width / 2 - 0.55 * inch, 50,
                            width=1.1 * inch, height=1.1 * inch,
                            preserveAspectRatio=True, mask='auto')
        except Exception:
            pass

    add_pdf_watermark_and_footer(c, school)
    c.showPage()
    c.save()
    return response
