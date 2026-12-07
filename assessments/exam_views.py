"""
Online exam engine (blueprint phase 2): learner sign-in with admission
number + PIN, assigned-exam dashboard, server-timed sittings with autosave,
automatic marking for objective items and the teacher marking queue.

The server owns the clock: an attempt's deadline is fixed at start time, so
refreshing or tampering with the device cannot extend the exam. Autosaved
answers survive dropped connections — the learner just logs back in.
"""
import json
import random
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.models import School, Student
from portal.notifications import notify
from portal.views import staff_required
from portal.models import Notification

from .models import (
    ExamAttempt, ExamGrant, ExamResponse, PaperAssignment, PaperItem, Question,
)

SESSION_STUDENT = 'learner_student_id'
SESSION_SCHOOL = 'learner_school_id'
MAX_LOGIN_TRIES = 6


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


# ----------------------------------------------------------------------
# Learner auth (admission number + PIN — not a Django User)
# ----------------------------------------------------------------------
def _learner(request):
    """Return the logged-in Student or None."""
    sid = request.session.get(SESSION_STUDENT)
    if not sid:
        return None
    return Student.objects.filter(
        pk=sid, school_id=request.session.get(SESSION_SCHOOL),
    ).select_related('school', 'grade', 'stream').first()


def learner_required(view_func):
    from functools import wraps

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        learner = _learner(request)
        if learner is None:
            return redirect('assessments:learner_login')
        request.learner = learner
        return view_func(request, *args, **kwargs)
    return _wrapped


def learner_login(request):
    if _learner(request):
        return redirect('assessments:learner_dashboard')

    tries = request.session.get('exam_login_tries', 0)
    if request.method == 'POST':
        if tries >= MAX_LOGIN_TRIES:
            messages.error(request, 'Too many wrong attempts. Ask your teacher to reset your PIN, or try again later.')
            return render(request, 'assessments/learner/login.html', {'locked': True})

        code = (request.POST.get('school_code') or '').strip().upper()
        adm = (request.POST.get('admission_number') or '').strip()
        pin = (request.POST.get('pin') or '').strip()

        school = School.objects.filter(code__iexact=code, approval_status='APPROVED').first()
        student = None
        if school and adm and pin:
            student = Student.objects.filter(
                school=school, admission_number__iexact=adm, is_alumni=False, is_removed=False,
            ).select_related('school', 'grade', 'stream').first()

        if student and student.check_exam_pin(pin):
            from portal.payments import student_has_feature
            if not student_has_feature(student, 'pro'):
                messages.error(
                    request,
                    'Online exams are a paid feature for this learner — ask your '
                    'school administrator to activate access.')
                return render(request, 'assessments/learner/login.html', {
                    'tries_left': max(0, MAX_LOGIN_TRIES - tries)})
            request.session.cycle_key()
            request.session[SESSION_STUDENT] = student.pk
            request.session[SESSION_SCHOOL] = student.school_id
            request.session.pop('exam_login_tries', None)
            return redirect('assessments:learner_dashboard')

        request.session['exam_login_tries'] = tries + 1
        messages.error(request, 'Wrong school code, admission number or PIN.')

    return render(request, 'assessments/learner/login.html', {
        'tries_left': max(0, MAX_LOGIN_TRIES - tries),
    })


def learner_logout(request):
    request.session.pop(SESSION_STUDENT, None)
    request.session.pop(SESSION_SCHOOL, None)
    return redirect('assessments:learner_login')


# ----------------------------------------------------------------------
# Learner dashboard & briefing
# ----------------------------------------------------------------------
def _grant_for(assignment, student):
    return ExamGrant.objects.filter(assignment=assignment, student=student).first()


def _attempts_for(assignment, student):
    return ExamAttempt.objects.filter(assignment=assignment, student=student)


def _learner_assignment_card(assignment, student):
    grant = _grant_for(assignment, student)
    attempts = list(_attempts_for(assignment, student))
    allowed = assignment.max_attempts + (grant.extra_attempts if grant else 0)
    open_attempt = next((a for a in attempts if a.status == ExamAttempt.Status.IN_PROGRESS), None)
    best = max((a for a in attempts if a.status in (
        ExamAttempt.Status.SUBMITTED, ExamAttempt.Status.MARKED, ExamAttempt.Status.RELEASED)),
        key=lambda a: a.score, default=None)
    released = next((a for a in attempts if a.status == ExamAttempt.Status.RELEASED), None)
    return {
        'assignment': assignment,
        'paper': assignment.paper,
        'window': assignment.window_status,
        'allowed': allowed,
        'used': len(attempts),
        'open_attempt': open_attempt,
        'can_start': assignment.window_status == 'OPEN' and len(attempts) < allowed and open_attempt is None,
        'best': best,
        'released': released,
        'grant': grant,
    }


@learner_required
def learner_dashboard(request):
    student = request.learner
    assignments = PaperAssignment.objects.filter(
        school=student.school, stream=student.stream,
    ).select_related('paper', 'paper__subject', 'paper__grade').order_by('-open_at')

    cards = [_learner_assignment_card(a, student) for a in assignments]
    open_now = [c for c in cards if c['window'] == 'OPEN']
    upcoming = [c for c in cards if c['window'] == 'UPCOMING']
    closed = [c for c in cards if c['window'] == 'CLOSED']
    done = [c for c in cards if c['best'] or c['released']]

    return render(request, 'assessments/learner/dashboard.html', {
        'student': student,
        'open_now': open_now, 'upcoming': upcoming, 'closed': closed, 'done': done,
    })


@learner_required
def exam_briefing(request, assignment_id):
    student = request.learner
    assignment = get_object_or_404(
        PaperAssignment.objects.select_related('paper', 'paper__subject', 'paper__grade'),
        pk=assignment_id, school=student.school, stream=student.stream,
    )
    card = _learner_assignment_card(assignment, student)
    if card['open_attempt']:
        return redirect('assessments:exam_take', attempt_id=card['open_attempt'].pk)
    return render(request, 'assessments/learner/briefing.html', {
        'student': student, 'assignment': assignment, 'paper': assignment.paper, 'card': card,
    })


def _build_attempt(request, assignment, student):
    """Create an attempt with a fixed server deadline and stored shuffle order."""
    grant = _grant_for(assignment, student)
    paper = assignment.paper
    duration = timedelta(minutes=paper.duration_minutes + (grant.extra_minutes if grant else 0))
    now = timezone.now()

    items = list(paper.items.select_related('question').order_by('order', 'pk'))
    item_ids = [it.pk for it in items]
    if assignment.shuffle_questions:
        random.shuffle(item_ids)

    option_order = {}
    for it in items:
        q = it.question
        if q.qtype == Question.Type.MCQ and assignment.shuffle_options and q.options:
            idx = list(range(len(q.options)))
            random.shuffle(idx)
            option_order[str(it.pk)] = idx
        elif q.qtype == Question.Type.MATCHING and assignment.shuffle_options and q.pairs:
            idx = list(range(len(q.pairs)))
            random.shuffle(idx)
            option_order[str(it.pk)] = idx

    attempt_no = _attempts_for(assignment, student).count() + 1
    return ExamAttempt.objects.create(
        school=student.school, assignment=assignment, student=student,
        attempt_no=attempt_no, deadline=now + duration,
        question_order=item_ids, option_order=option_order,
        start_ip=_client_ip(request), last_ip=_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
    )


@require_POST
@learner_required
def exam_start(request, assignment_id):
    student = request.learner
    assignment = get_object_or_404(
        PaperAssignment.objects.select_related('paper'), pk=assignment_id,
        school=student.school, stream=student.stream,
    )
    card = _learner_assignment_card(assignment, student)
    if card['open_attempt']:
        return redirect('assessments:exam_take', attempt_id=card['open_attempt'].pk)
    if not card['can_start']:
        messages.error(request, 'This exam is not available to you right now.')
        return redirect('assessments:exam_briefing', assignment_id=assignment.pk)

    with transaction.atomic():
        attempt = _build_attempt(request, assignment, student)
    return redirect('assessments:exam_take', attempt_id=attempt.pk)


# ----------------------------------------------------------------------
# Exam screen, autosave, submit
# ----------------------------------------------------------------------
def _load_attempt(request, attempt_id):
    attempt = get_object_or_404(
        ExamAttempt.objects.select_related('assignment', 'assignment__paper', 'student'),
        pk=attempt_id, student=request.learner, school=request.learner.school,
    )
    return attempt


def _attempt_items(attempt):
    """PaperItems in the attempt's display order."""
    items = {it.pk: it for it in PaperItem.objects.filter(pk__in=attempt.question_order)
             .select_related('question', 'section')}
    return [items[i] for i in attempt.question_order if i in items]


def _display_question(attempt, item):
    """Question + display-ordered options for the exam screen."""
    q = item.question
    order = attempt.option_order.get(str(item.pk))
    display_options = None
    if q.qtype == Question.Type.MCQ:
        idx = order if order else list(range(len(q.options)))
        display_options = [q.options[i] for i in idx]
    elif q.qtype == Question.Type.MATCHING:
        idx = order if order else list(range(len(q.pairs)))
        display_options = [q.pairs[i]['right'] for i in idx]
    return display_options


def _to_original_index(attempt, item, display_idx):
    """Map a displayed option/match index back to the original index."""
    try:
        display_idx = int(display_idx)
    except (TypeError, ValueError):
        return None
    order = attempt.option_order.get(str(item.pk))
    if order:
        return order[display_idx] if 0 <= display_idx < len(order) else None
    return display_idx


def _clean_answer(attempt, item, raw):
    """Validate/normalise one answer payload for a question type. Returns data dict."""
    q = item.question
    t = q.qtype
    if t == Question.Type.MCQ:
        return {'option': _to_original_index(attempt, item, raw.get('option'))} if raw.get('option') not in (None, '') else {}
    if t == Question.Type.TRUE_FALSE:
        val = raw.get('bool')
        return {'bool': bool(val)} if val in (True, False, 'true', 'false') else {}
    if t == Question.Type.MATCHING:
        pairs = {}
        for left_i, right_display in (raw.get('pairs') or {}).items():
            if right_display in (None, ''):
                continue
            orig = _to_original_index(attempt, item, right_display)
            try:
                pairs[str(int(left_i))] = orig
            except (TypeError, ValueError):
                continue
        return {'pairs': pairs}
    if t in (Question.Type.SHORT_ANSWER, Question.Type.STRUCTURED, Question.Type.ESSAY):
        text = str(raw.get('text') or '')[:5000]
        return {'text': text} if text.strip() else {}
    return {}


def _saved_display(attempt):
    """Saved answers translated to display indices for the exam screen's JS."""
    out = {}
    for r in attempt.responses.select_related('item__question'):
        q = r.item.question
        order = attempt.option_order.get(str(r.item_id))
        entry = {'flagged': r.is_flagged}
        if q.qtype == Question.Type.MCQ and r.data.get('option') is not None:
            orig = r.data['option']
            entry['option'] = order.index(orig) if order and orig in order else orig
        elif q.qtype == Question.Type.TRUE_FALSE:
            entry['bool'] = r.data.get('bool')
        elif q.qtype == Question.Type.MATCHING:
            pairs = {}
            for left_i, right_orig in (r.data.get('pairs') or {}).items():
                if right_orig is None:
                    continue
                pairs[left_i] = order.index(right_orig) if order and right_orig in order else right_orig
            entry['pairs'] = pairs
        elif 'text' in r.data:
            entry['text'] = r.data.get('text')
        out[str(r.item_id)] = entry
    return out


def finalize_attempt(attempt, auto=False):
    """Lock the paper and auto-mark objective items (idempotent)."""
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        return attempt
    responses = {r.item_id: r for r in attempt.responses.select_related('item__question')}
    items = {it.pk: it for it in PaperItem.objects.filter(pk__in=attempt.question_order)
             .select_related('question')}

    with transaction.atomic():
        for item in items.values():
            q = item.question
            resp = responses.get(item.pk)
            if resp is None:
                resp = ExamResponse.objects.create(attempt=attempt, item=item, data={})
                responses[item.pk] = resp
            if q.is_objective:
                resp.marks_awarded = _mark_objective(item, resp.data)
                resp.needs_marking = False
            else:
                resp.needs_marking = True
                resp.marks_awarded = None
            resp.save(update_fields=['marks_awarded', 'needs_marking', 'updated_at'])

        attempt.recompute_score()
        attempt.status = ExamAttempt.Status.SUBMITTED
        attempt.submitted_at = timezone.now()
        attempt.auto_submitted = auto
        attempt.save(update_fields=['status', 'submitted_at', 'auto_submitted', 'score'])

    # Exam links: "Hide results" off + fully auto-marked -> release instantly.
    link = attempt.assignment.exam_link
    if link and not link.hide_results and not attempt.pending_marks_count:
        attempt.status = ExamAttempt.Status.RELEASED
        attempt.save(update_fields=['status'])

    # Tell the paper owner there is subjective work to mark (once per assignment).
    if attempt.pending_marks_count and attempt.assignment.created_by:
        notify(
            attempt.school, [attempt.assignment.created_by],
            title=f'{attempt.assignment.paper.title}: answers awaiting marking',
            body=f'{attempt.student.first_name} {attempt.student.last_name} submitted {attempt.assignment.paper.paper_code}; structured/essay items need your marks.',
            kind=Notification.Kind.ASSESSMENT,
            link=f'/assessments/marking/{attempt.assignment_id}/',
            dedupe_key=f'exam-pending-{attempt.assignment_id}',
        )
    return attempt


def _mark_objective(item, data):
    """Auto-mark an objective response. Returns Decimal marks."""
    q = item.question
    full = item.marks
    if not data:
        return Decimal('0')
    if q.qtype == Question.Type.MCQ:
        return full if data.get('option') == q.correct_option else Decimal('0')
    if q.qtype == Question.Type.TRUE_FALSE:
        return full if data.get('bool') == q.correct_bool else Decimal('0')
    if q.qtype == Question.Type.SHORT_ANSWER:
        norm = ' '.join(str(data.get('text') or '').strip().casefold().split())
        accepted = {' '.join(str(a).strip().casefold().split()) for a in q.accepted_answers}
        return full if norm and norm in accepted else Decimal('0')
    if q.qtype == Question.Type.MATCHING:
        pairs = data.get('pairs') or {}
        if not q.pairs:
            return Decimal('0')
        correct = sum(1 for left_i, right_i in pairs.items()
                      if right_i is not None and str(right_i) == str(left_i))
        share = (Decimal(correct) / Decimal(len(q.pairs))) * full
        return (share * 2).quantize(Decimal('1')) / 2  # nearest half mark
    return Decimal('0')


@learner_required
def exam_take(request, attempt_id):
    attempt = _load_attempt(request, attempt_id)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        return redirect('assessments:exam_result', attempt_id=attempt.pk)
    if attempt.seconds_left <= 0:
        finalize_attempt(attempt, auto=True)
        return redirect('assessments:exam_result', attempt_id=attempt.pk)

    items = _attempt_items(attempt)
    cards = []
    for pos, item in enumerate(items):
        cards.append({
            'pos': pos + 1,
            'item_id': item.pk,
            'qtype': item.question.qtype,
            'text': item.question.text,
            'marks': item.marks,
            'section': item.section.title if item.section else '',
            'options': _display_question(attempt, item),
            'pairs_left': [p['left'] for p in item.question.pairs] if item.question.qtype == Question.Type.MATCHING else None,
        })

    return render(request, 'assessments/learner/take.html', {
        'student': request.learner,
        'attempt': attempt,
        'assignment': attempt.assignment,
        'exam_link': attempt.assignment.exam_link,
        'paper': attempt.assignment.paper,
        'cards': cards,
        'saved_json': json.dumps(_saved_display(attempt)),
        'tab_switches': attempt.tab_switches,
    })


@require_POST
@learner_required
def exam_save(request, attempt_id):
    """Bulk autosave — answers stay on the server every ~30s."""
    attempt = _load_attempt(request, attempt_id)
    attempt.last_ip = _client_ip(request)

    if attempt.status != ExamAttempt.Status.IN_PROGRESS or attempt.seconds_left <= 0:
        finalize_attempt(attempt, auto=True)
        return JsonResponse({'ok': False, 'finalized': True,
                             'redirect': f'/assessments/exam/{attempt.pk}/result/'})

    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'bad payload'}, status=400)

    answers = payload.get('answers') or {}
    flags = payload.get('flags') or {}
    tab_switches = payload.get('tab_switches')

    items = {it.pk: it for it in PaperItem.objects.filter(pk__in=attempt.question_order)
             .select_related('question')}
    existing = {r.item_id: r for r in attempt.responses.all()}

    to_save = []
    for item_id_str, raw in answers.items():
        try:
            item = items[int(item_id_str)]
        except (KeyError, ValueError):
            continue
        resp = existing.get(item.pk)
        if resp is None:
            resp = ExamResponse(attempt=attempt, item=item)
            existing[item.pk] = resp
        resp.data = _clean_answer(attempt, item, raw if isinstance(raw, dict) else {})
        if item_id_str in flags:
            resp.is_flagged = bool(flags[item_id_str])
        to_save.append(resp)

    for item_id_str, flag in flags.items():
        try:
            item = items[int(item_id_str)]
        except (KeyError, ValueError):
            continue
        resp = existing.get(item.pk)
        if resp is None:
            resp = ExamResponse(attempt=attempt, item=item, data={})
            existing[item.pk] = resp
        resp.is_flagged = bool(flag)
        if resp not in to_save:
            to_save.append(resp)

    with transaction.atomic():
        for resp in to_save:
            resp.save()
        if isinstance(tab_switches, int) and 0 <= tab_switches <= 500:
            attempt.tab_switches = max(attempt.tab_switches, tab_switches)
        attempt.save(update_fields=['last_ip', 'tab_switches'])

    return JsonResponse({'ok': True, 'seconds_left': attempt.seconds_left,
                         'saved_at': timezone.now().isoformat()})


@require_POST
@learner_required
def exam_submit(request, attempt_id):
    attempt = _load_attempt(request, attempt_id)
    auto = attempt.seconds_left <= 0
    finalize_attempt(attempt, auto=auto)
    if attempt.pending_marks_count:
        messages.success(request, 'Exam submitted — your written answers go to your teacher for marking.')
    else:
        messages.success(request, 'Exam submitted and marked.')
    return redirect('assessments:exam_result', attempt_id=attempt.pk)


# ----------------------------------------------------------------------
# Learner result (released only)
# ----------------------------------------------------------------------
def _answer_display(attempt, item, data):
    """Readable form of a stored response."""
    q = item.question
    if not data:
        return '—'
    if q.qtype == Question.Type.MCQ:
        idx = data.get('option')
        return q.options[idx] if isinstance(idx, int) and 0 <= idx < len(q.options) else '—'
    if q.qtype == Question.Type.TRUE_FALSE:
        return 'True' if data.get('bool') else 'False'
    if q.qtype == Question.Type.MATCHING:
        out = []
        for left_i, right_i in (data.get('pairs') or {}).items():
            try:
                left = q.pairs[int(left_i)]['left']
                right = q.pairs[int(right_i)]['right'] if right_i is not None else '—'
            except (IndexError, KeyError, ValueError):
                continue
            out.append(f'{left} → {right}')
        return ' ; '.join(out) or '—'
    return str(data.get('text') or '—')


@learner_required
def exam_result(request, attempt_id):
    attempt = _load_attempt(request, attempt_id)
    if attempt.status == ExamAttempt.Status.IN_PROGRESS:
        if attempt.seconds_left <= 0:
            finalize_attempt(attempt, auto=True)
        else:
            return redirect('assessments:exam_take', attempt_id=attempt.pk)

    released = attempt.status == ExamAttempt.Status.RELEASED
    rows = []
    if released:
        items = _attempt_items(attempt)
        responses = {r.item_id: r for r in attempt.responses.all()}
        for pos, item in enumerate(items):
            resp = responses.get(item.pk)
            rows.append({
                'num': pos + 1,
                'question': item.question,
                'item': item,
                'response': resp,
                'answer': _answer_display(attempt, item, resp.data if resp else {}),
                'correct': item.question.correct_answer_text,
                'is_objective': item.question.is_objective,
            })

    return render(request, 'assessments/learner/result.html', {
        'student': request.learner,
        'attempt': attempt, 'assignment': attempt.assignment,
        'paper': attempt.assignment.paper, 'released': released, 'rows': rows,
    })


# ----------------------------------------------------------------------
# Teacher marking queue + results
# ----------------------------------------------------------------------
def _school_assignments(school):
    return PaperAssignment.objects.filter(school=school).select_related(
        'paper', 'paper__subject', 'paper__grade', 'stream', 'stream__grade',
    )


def _expire_attempts(assignment):
    """Auto-submit any in-progress attempts past their deadline."""
    now = timezone.now()
    for a in assignment.attempts.filter(status=ExamAttempt.Status.IN_PROGRESS, deadline__lt=now):
        finalize_attempt(a, auto=True)


@staff_required
def marking_queue(request):
    school = request.user.school
    base = _school_assignments(school)
    for a in base.filter(attempts__status=ExamAttempt.Status.IN_PROGRESS,
                         attempts__deadline__lt=timezone.now()):
        _expire_attempts(a)
    assignments = base.annotate(
        n_attempts=Count('attempts', filter=~Q(attempts__status=ExamAttempt.Status.IN_PROGRESS)),
        n_pending=Count('attempts__responses',
                        filter=Q(attempts__responses__needs_marking=True,
                                 attempts__responses__marks_awarded__isnull=True),
                        distinct=True),
    ).filter(n_attempts__gt=0)
    return render(request, 'assessments/marking_queue.html', {
        'active': 'assessments', 'assignments': assignments,
    })


@staff_required
def assignment_results(request, assignment_id):
    assignment = get_object_or_404(_school_assignments(request.user.school), pk=assignment_id)
    _expire_attempts(assignment)
    attempts = list(assignment.attempts.select_related('student', 'student__stream').annotate(
        pending=Count('responses', filter=Q(responses__needs_marking=True,
                                            responses__marks_awarded__isnull=True)),
    ))
    grants = {g.student_id: g for g in ExamGrant.objects.filter(assignment=assignment)}
    attempt_rows = [(a, grants.get(a.student_id)) for a in attempts]
    total = assignment.paper.total_marks
    return render(request, 'assessments/assignment_results.html', {
        'active': 'assessments', 'assignment': assignment, 'attempt_rows': attempt_rows,
        'total': total,
    })


@require_POST
@staff_required
def grant_save(request, assignment_id):
    assignment = get_object_or_404(_school_assignments(request.user.school), pk=assignment_id)
    student = get_object_or_404(Student, pk=request.POST.get('student'), school=request.user.school)
    try:
        extra_attempts = max(0, int(request.POST.get('extra_attempts') or 0))
        extra_minutes = max(0, int(request.POST.get('extra_minutes') or 0))
    except ValueError:
        extra_attempts = extra_minutes = 0
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'Record a reason for the exception.')
        return redirect('assessments:assignment_results', assignment_id=assignment.pk)
    if extra_attempts == 0 and extra_minutes == 0:
        messages.error(request, 'Grant must add attempts or minutes.')
        return redirect('assessments:assignment_results', assignment_id=assignment.pk)
    grant, _ = ExamGrant.objects.update_or_create(
        school=request.user.school, assignment=assignment, student=student,
        defaults={'extra_attempts': extra_attempts, 'extra_minutes': extra_minutes,
                  'reason': reason, 'created_by': request.user},
    )
    messages.success(request, f'Exception saved for {student.first_name} {student.last_name}.')
    return redirect('assessments:assignment_results', assignment_id=assignment.pk)


def _staff_attempt(request, attempt_id):
    return get_object_or_404(
        ExamAttempt.objects.select_related('assignment', 'assignment__paper', 'student'),
        pk=attempt_id, school=request.user.school,
    )


@staff_required
def attempt_mark(request, attempt_id):
    attempt = _staff_attempt(request, attempt_id)
    if attempt.status == ExamAttempt.Status.IN_PROGRESS:
        if attempt.seconds_left <= 0:
            finalize_attempt(attempt, auto=True)
        else:
            messages.error(request, 'This attempt is still in progress.')
            return redirect('assessments:assignment_results', assignment_id=attempt.assignment_id)

    items = _attempt_items(attempt)
    responses = {r.item_id: r for r in attempt.responses.all()}

    if request.method == 'POST':
        for item in items:
            if not item.question.is_objective:
                resp = responses.get(item.pk)
                if resp is None:
                    continue
                raw = (request.POST.get(f'marks_{item.pk}') or '').strip()
                if raw == '':
                    continue
                try:
                    val = Decimal(raw)
                    if not (0 <= val <= item.marks):
                        raise ValueError
                    resp.marks_awarded = val
                except (ValueError, ArithmeticError):
                    messages.error(request, f'Invalid marks for question {item.order} (max {item.marks}).')
                    return redirect('assessments:attempt_mark', attempt_id=attempt.pk)
                resp.marker_comment = (request.POST.get(f'comment_{item.pk}') or '').strip()[:255]
                resp.needs_marking = False
                resp.save(update_fields=['marks_awarded', 'marker_comment', 'needs_marking', 'updated_at'])

        attempt.recompute_score()
        if attempt.pending_marks_count == 0 and attempt.status == ExamAttempt.Status.SUBMITTED:
            attempt.status = ExamAttempt.Status.MARKED
        attempt.save(update_fields=['score', 'status'])
        messages.success(request, f'Marks saved — {attempt.recompute_score()}/{attempt.assignment.paper.total_marks}.')
        return redirect('assessments:assignment_results', assignment_id=attempt.assignment_id)

    rows = []
    for pos, item in enumerate(items):
        resp = responses.get(item.pk)
        rows.append({
            'num': pos + 1, 'item': item, 'question': item.question,
            'response': resp,
            'answer': _answer_display(attempt, item, resp.data if resp else {}),
            'is_objective': item.question.is_objective,
        })
    return render(request, 'assessments/attempt_mark.html', {
        'active': 'assessments', 'attempt': attempt, 'rows': rows,
        'paper': attempt.assignment.paper,
    })


@require_POST
@staff_required
def attempt_release(request, attempt_id):
    attempt = _staff_attempt(request, attempt_id)
    if attempt.pending_marks_count:
        messages.error(request, 'Finish marking the written answers before releasing.')
    elif attempt.status in (ExamAttempt.Status.SUBMITTED, ExamAttempt.Status.MARKED):
        attempt.status = ExamAttempt.Status.RELEASED
        attempt.released_at = timezone.now()
        attempt.save(update_fields=['status', 'released_at'])
        from .analytics_views import notify_parents_of_release
        notify_parents_of_release(attempt)
        messages.success(request, f'Results released for {attempt.student.first_name} {attempt.student.last_name}.')
    else:
        messages.error(request, 'This attempt cannot be released.')
    return redirect('assessments:assignment_results', assignment_id=attempt.assignment_id)


@require_POST
@staff_required
def assignment_release_all(request, assignment_id):
    assignment = get_object_or_404(_school_assignments(request.user.school), pk=assignment_id)
    _expire_attempts(assignment)
    released = 0
    for a in assignment.attempts.filter(
            status__in=[ExamAttempt.Status.SUBMITTED, ExamAttempt.Status.MARKED]):
        if not a.pending_marks_count:
            a.status = ExamAttempt.Status.RELEASED
            a.released_at = timezone.now()
            a.save(update_fields=['status', 'released_at'])
            released += 1
            from .analytics_views import notify_parents_of_release
            notify_parents_of_release(a)
    messages.success(request, f'Released {released} result{"s" if released != 1 else ""}.')
    return redirect('assessments:assignment_results', assignment_id=assignment.pk)
