"""Mwalimu Darasa — parent (view-only) and secretary views."""
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from portal.models import Student

from .access import (
    darasa_required, learner, parent_children, staff_required,
)
from .models import (
    Assignment, SpaceProgress, SubjectSpace, Submission, Unit,
    VcAttendance, VcSession, DarasaSettings,
)
from .services import ensure_spaces, space_progress_map, student_alerts


def _child_or_404(request, pk):
    children = parent_children(request)
    return children.filter(pk=pk, school=request.user.school).first()


# ---------------------------------------------------------------------------
# Parent — sees their children's spaces, sessions, attendance, marks (VC-43)
# ---------------------------------------------------------------------------
@darasa_required('PARENT')
def parent_home(request):
    children = parent_children(request)
    cards = []
    for child in children:
        spaces = list(SubjectSpace.objects.filter(
            school=request.user.school, stream=child.stream))
        next_session = (VcSession.objects
                        .filter(stream=child.stream,
                                status__in=[VcSession.Status.SCHEDULED,
                                            VcSession.Status.LIVE],
                                end_at__gte=timezone.now())
                        .order_by('start_at').first())
        att = VcAttendance.objects.filter(student=child)
        total = att.count()
        present = att.filter(status__in=[
            VcAttendance.Status.PRESENT, VcAttendance.Status.LATE,
            VcAttendance.Status.EXCUSED]).count()
        cards.append({
            'child': child, 'spaces': spaces, 'next': next_session,
            'pct': round(present / total * 100) if total else None})
    return render(request, 'darasa/parent/home.html', {'cards': cards})


@darasa_required('PARENT')
def parent_child(request, pk):
    child = _child_or_404(request, pk)
    if child is None:
        messages.error(request, 'That learner is not linked to your account.')
        return redirect('darasa:parent_home')
    school = request.user.school
    ensure_spaces(school)
    spaces = []
    for space in SubjectSpace.objects.filter(
            school=school, stream=child.stream).select_related(
                'subject', 'term'):
        prog = space_progress_map(space, child)
        spaces.append({
            'space': space, 'prog': prog,
            'teachers': space.teachers()})
    sessions = (VcSession.objects
                .filter(stream=child.stream)
                .exclude(status=VcSession.Status.DRAFT)
                .select_related('subject')[:30])
    attendance = (VcAttendance.objects
                  .filter(student=child)
                  .select_related('session', 'session__subject'))
    subs = (Submission.objects
            .filter(student=child, released_at__isnull=False)
            .select_related('assignment', 'assignment__item',
                            'assignment__item__unit__space__subject'))
    return render(request, 'darasa/parent/child.html', {
        'child': child, 'spaces': spaces, 'sessions': sessions,
        'attendance': attendance, 'subs': subs,
        'alerts': student_alerts(child, limit=20)})


# ---------------------------------------------------------------------------
# Secretary — read-only schedule + counts (VC-43)
# ---------------------------------------------------------------------------
@darasa_required('SECRETARY', 'ADMIN')
def schedule(request):
    """Whole-school schedule view — one week ahead for the office."""
    school = request.darasa_school
    now = timezone.now()
    sessions = (VcSession.objects
                .filter(school=school, start_at__gte=now - timedelta(days=1))
                .exclude(status=VcSession.Status.DRAFT)
                .select_related('stream', 'subject', 'host')
                .order_by('start_at'))
    if request.GET.get('date'):
        sessions = sessions.filter(start_at__date=request.GET['date'])
    if request.GET.get('stream'):
        sessions = sessions.filter(stream_id=request.GET['stream'])
    counts = (VcSession.objects.filter(school=school)
              .values('status').annotate(n=Count('pk')))
    return render(request, 'darasa/public/schedule.html', {
        'sessions': sessions[:300],
        'counts': {c['status']: c['n'] for c in counts},
        'live_now': VcSession.objects.filter(
            school=school, status=VcSession.Status.LIVE).count(),
        'params': request.GET})


@darasa_required('SECRETARY', 'ADMIN')
def summary(request):
    """Counts the office asks for: sessions, attendance, spaces."""
    school = request.darasa_school
    ensure_spaces(school)
    return render(request, 'darasa/public/summary.html', {
        'spaces': SubjectSpace.objects.filter(school=school).count(),
        'sessions_held': VcSession.objects.filter(
            school=school, status=VcSession.Status.ENDED).count(),
        'attendance': {
            r['status']: r['n'] for r in VcAttendance.objects
            .filter(school=school).values('status').annotate(n=Count('pk'))},
        'spaces_list': SubjectSpace.objects.filter(
            school=school).select_related('subject', 'stream', 'term')[:100],
    })
