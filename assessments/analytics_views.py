"""
Results & analytics (blueprint phase 4): per-assignment scoreboard, CBC
performance levels, question-by-question item analysis, export of released
exam scores into the school marks book, and parent result notifications.
"""
import math
from collections import Counter

from django.contrib import messages
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.middleware import log_activity
from portal.models import (
    Assessment as ReportCardAssessment, Mark, Notification, ParentStudentLink,
)
from portal.notifications import notify
from portal.views import staff_required

from .models import ExamAttempt, ExamResponse, PaperAssignment, Question

DONE_STATUSES = [
    ExamAttempt.Status.SUBMITTED,
    ExamAttempt.Status.MARKED,
    ExamAttempt.Status.RELEASED,
]

# Kenyan CBC performance levels (blueprint phase 4)
CBC_LEVELS = [
    (80, 'EE', 'Exceeding Expectation', 'as-badge-green', '#5CB335'),
    (60, 'ME', 'Meets Expectation', 'as-badge-sky', '#0066CB'),
    (40, 'AE', 'Approaching Expectation', 'as-badge-amber', '#E09A00'),
    (0, 'BE', 'Below Expectation', 'as-badge-rose', '#E11D48'),
]


def cbc_level(pct):
    for threshold, code, label, badge, _color in CBC_LEVELS:
        if pct >= threshold:
            return code, label, badge
    return 'BE', 'Below Expectation', 'as-badge-rose'


def _difficulty_label(avg_pct):
    if avg_pct >= 70:
        return 'Easy', 'as-badge-green'
    if avg_pct >= 40:
        return 'Moderate', 'as-badge-amber'
    return 'Hard', 'as-badge-rose'


def _item_analysis(assignment):
    """Per-item stats across finished attempts."""
    done_ids = assignment.attempts.filter(status__in=DONE_STATUSES).values_list('pk', flat=True)
    rows = []
    for item in assignment.paper.items.select_related('question', 'section').order_by('order', 'pk'):
        responses = list(ExamResponse.objects.filter(
            item=item, attempt_id__in=done_ids,
        ).exclude(data={}))
        n = len(responses)
        marked = [r for r in responses if r.marks_awarded is not None]
        avg_marks = sum(r.marks_awarded for r in marked) / len(marked) if marked else None
        avg_pct = (float(avg_marks) / float(item.marks) * 100) if avg_marks and item.marks else None
        full = sum(1 for r in marked if r.marks_awarded == item.marks)
        row = {
            'item': item, 'question': item.question,
            'answered': n, 'avg_marks': avg_marks, 'avg_pct': avg_pct,
            'full_pct': (full / len(marked) * 100) if marked else None,
            'flagged': sum(1 for r in responses if r.is_flagged),
            'option_dist': None,
        }
        if item.question.qtype == Question.Type.MCQ:
            dist = Counter(r.data.get('option') for r in responses
                           if r.data.get('option') is not None)
            row['option_dist'] = [
                {'letter': 'ABCDEFGH'[i], 'text': opt, 'n': dist.get(i, 0),
                 'pct': (dist.get(i, 0) / n * 100) if n else 0,
                 'correct': i == item.question.correct_option}
                for i, opt in enumerate(item.question.options)
            ]
        label, badge = _difficulty_label(avg_pct or 0)
        row['difficulty'], row['difficulty_badge'] = label, badge
        rows.append(row)
    return rows


def _score_stats(scores_pct):
    if not scores_pct:
        return {}
    s = sorted(scores_pct)
    n = len(s)
    median = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    dist = {code: sum(1 for p in s if cbc_level(p)[0] == code)
            for _, code, _, _, _ in CBC_LEVELS}
    return {
        'mean': sum(s) / n, 'median': median,
        'highest': s[-1], 'lowest': s[0],
        'dist': dist,
        'dist_list': [
            {'code': code, 'label': label, 'color': color,
             'count': dist.get(code, 0),
             'width': dist.get(code, 0) / n * 100 if n else 0}
            for _, code, label, _, color in CBC_LEVELS
        ],
    }


@staff_required
def assignment_analytics(request, assignment_id):
    assignment = get_object_or_404(
        PaperAssignment.objects.select_related(
            'paper', 'paper__subject', 'paper__grade', 'stream', 'stream__grade'),
        pk=assignment_id, school=request.user.school,
    )
    paper = assignment.paper
    total = paper.total_marks

    attempts = list(assignment.attempts.filter(status__in=DONE_STATUSES)
                    .select_related('student').annotate(
                        pending=Count('responses', filter=Q(
                            responses__needs_marking=True,
                            responses__marks_awarded__isnull=True))))
    attempts.sort(key=lambda a: (-float(a.score), a.student.admission_number))

    scores_pct = [float(a.score) / float(total) * 100 for a in attempts] if total else []
    stats = _score_stats(scores_pct)
    ranking = [{
        'rank': i + 1, 'attempt': a,
        'pct': float(a.score) / float(total) * 100 if total else 0,
        'cbc': cbc_level(float(a.score) / float(total) * 100 if total else 0),
    } for i, a in enumerate(attempts)]

    # Export targets = the school's marks-entry periods
    report_assessments = ReportCardAssessment.objects.filter(
        school=request.user.school).order_by('-id')[:20]

    return render(request, 'assessments/assignment_analytics.html', {
        'active': 'assessments', 'assignment': assignment, 'paper': paper,
        'total': total, 'stats': stats, 'ranking': ranking,
        'items': _item_analysis(assignment),
        'in_progress': assignment.attempts.filter(
            status=ExamAttempt.Status.IN_PROGRESS).count(),
        'report_assessments': report_assessments,
        'cbc_levels': CBC_LEVELS,
    })


@require_POST
@staff_required
def export_to_marks(request, assignment_id):
    """Push finished exam scores into the school marks book."""
    assignment = get_object_or_404(
        PaperAssignment.objects.select_related('paper', 'paper__subject'),
        pk=assignment_id, school=request.user.school,
    )
    target = get_object_or_404(
        ReportCardAssessment, pk=request.POST.get('report_assessment'),
        school=request.user.school,
    )
    paper = assignment.paper
    total = paper.total_marks
    max_score = math.ceil(float(total))

    created = updated = 0
    attempts = assignment.attempts.filter(status__in=DONE_STATUSES).exclude(
        responses__needs_marking=True, responses__marks_awarded__isnull=True,
    ).distinct()
    for attempt in attempts:
        mark = Mark.objects.filter(
            school=request.user.school, student=attempt.student,
            assessment=target, subject=paper.subject,
        ).first()
        if mark:
            mark.score = attempt.score
            mark.max_score = max_score
            mark.save()
            updated += 1
        else:
            Mark.objects.create(
                school=request.user.school, student=attempt.student,
                assessment=target, subject=paper.subject,
                max_score=max_score, score=attempt.score,
            )
            created += 1

    log_activity(
        request,
        f'Exported exam scores from {paper.paper_code} to "{target.name}"',
        details=f'{created} created, {updated} updated',
    )
    messages.success(
        request,
        f'Exported {created + updated} scores to “{target.name}” '
        f'({created} new, {updated} updated).'
    )
    return redirect('assessments:assignment_analytics', assignment_id=assignment.pk)


def notify_parents_of_release(attempt):
    """In-app alert to linked parents when results go out (blueprint module 5)."""
    links = ParentStudentLink.objects.filter(
        school=attempt.school, student=attempt.student, is_verified=True,
    ).select_related('parent')
    parents = list({l.parent for l in links})
    if not parents:
        return
    a = attempt.student
    notify(
        attempt.school, parents,
        title=f'{a.first_name}\'s results are out — {attempt.assignment.paper.title}',
        body=(f'{attempt.assignment.paper.subject.name} '
              f'({attempt.assignment.paper.paper_code}): '
              f'{float(attempt.score):g}/{attempt.assignment.paper.total_marks:g}.'),
        kind=Notification.Kind.ASSESSMENT,
        link='/parent/',
        dedupe_key=f'exam-result-{attempt.pk}',
    )


def notify_parents_of_assignment(assignment):
    """Alert linked parents that their child's class has a new assessment."""
    links = ParentStudentLink.objects.filter(
        school=assignment.school, student__stream=assignment.stream,
        is_verified=True,
    ).select_related('parent')
    parents = list({l.parent for l in links})
    if not parents:
        return
    p = assignment.paper
    notify(
        assignment.school, parents,
        title=f'New assessment assigned — {p.title}',
        body=(f'{p.subject.name} · {assignment.stream.grade.name} {assignment.stream.name} · '
              f'opens {assignment.open_at:%d %b %Y, %H:%M} · {p.duration_minutes} min.'),
        kind=Notification.Kind.ASSESSMENT,
        link='/parent/',
        dedupe_key=f'exam-assigned-{assignment.pk}',
    )
