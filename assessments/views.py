"""
Assessment Portal — Phase 1 & 2 (blueprint): assessment library (question bank)
and assessment builder for teachers, plus learner exam-PIN management.

The online exam engine, auto-marking and branded PDF generator land in later
phases; assignments created here are the data those phases will consume.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.models import (
    GradeDefinition, Notification, StreamDefinition, Student, Subject, User,
)
from portal.notifications import notify
from portal.views import admin_required, staff_required, _grade_subject_map

from portal.richtext import html_to_text, looks_like_html, sanitize_html
from .models import (
    AssessmentModerator, AssessmentPaper, PaperAssignment, PaperItem,
    PaperSection, Question, TERM_CHOICES, generate_exam_pin, user_can_moderate,
)


def _school_questions(school):
    """Questions this school can see: its own plus the central library."""
    return Question.objects.filter(Q(school=school) | Q(school__isnull=True))


def _question_filters(request, qs, prefix=''):
    """Apply shared bank filters from GET params."""
    get = request.GET.get
    q = (get(f'{prefix}q') or '').strip()
    if q:
        qs = qs.filter(Q(text__icontains=q) | Q(topic__icontains=q) | Q(strand__icontains=q))
    if get(f'{prefix}subject'):
        qs = qs.filter(subject_id=get(f'{prefix}subject'))
    if get(f'{prefix}grade'):
        qs = qs.filter(grade_id=get(f'{prefix}grade'))
    if get(f'{prefix}qtype'):
        qs = qs.filter(qtype=get(f'{prefix}qtype'))
    if get(f'{prefix}difficulty'):
        qs = qs.filter(difficulty=get(f'{prefix}difficulty'))
    if get(f'{prefix}term'):
        qs = qs.filter(term=get(f'{prefix}term'))
    if (get(f'{prefix}strand') or '').strip():
        qs = qs.filter(strand__icontains=get(f'{prefix}strand').strip())
    if (get(f'{prefix}topic') or '').strip():
        qs = qs.filter(topic__icontains=get(f'{prefix}topic').strip())
    return qs


def _filter_context(school):
    return {
        'subjects': Subject.objects.filter(school=school, is_active=True).order_by('name'),
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'grade_subject_map': _grade_subject_map(school),
        'qtypes': Question.Type.choices,
        'difficulties': Question.Difficulty.choices,
        'terms': TERM_CHOICES,
    }


# ----------------------------------------------------------------------
# Library
# ----------------------------------------------------------------------
@staff_required
def library(request, tab=None):
    """Blueprint 'Assessment library': papers and question bank in one view."""
    school = request.user.school
    tab = tab or request.GET.get('tab', 'papers')

    papers = AssessmentPaper.objects.filter(school=school).select_related('subject', 'grade', 'created_by')
    ptype = request.GET.get('ptype')
    pstatus = request.GET.get('pstatus')
    if request.GET.get('psubject'):
        papers = papers.filter(subject_id=request.GET['psubject'])
    if request.GET.get('pgrade'):
        papers = papers.filter(grade_id=request.GET['pgrade'])
    if ptype:
        papers = papers.filter(type=ptype)
    if pstatus:
        papers = papers.filter(status=pstatus)
    pq = (request.GET.get('pq') or '').strip()
    if pq:
        papers = papers.filter(Q(title__icontains=pq) | Q(paper_code__icontains=pq))
    papers = papers.annotate(n_items=Count('items'), marks_total=Sum('items__marks'))

    questions = _question_filters(request, _school_questions(school).select_related('subject', 'grade'))
    central_count = _school_questions(school).filter(school__isnull=True).count()

    return render(request, 'assessments/library.html', {
        'active': 'assessments',
        'tab': tab,
        'papers': papers,
        'questions': questions[:300],
        'question_total': questions.count(),
        'central_count': central_count,
        'paper_statuses': AssessmentPaper.Status.choices,
        'paper_types': AssessmentPaper.Type.choices,
        **_filter_context(school),
    })


# ----------------------------------------------------------------------
# Question bank CRUD
# ----------------------------------------------------------------------
def _rich_cell(value):
    """One option / matching-pair cell: plain text stays untouched, HTML is
    allowlist-sanitized. Empty markup ('<p>&nbsp;</p>') counts as empty."""
    v = (value or '').strip()
    if not v:
        return ''
    if looks_like_html(v):
        if not (html_to_text(v).strip() or '<img' in v):
            return ''
        return sanitize_html(v)
    return v


def _parse_question_post(request, question=None):
    """Validate POST data into a field dict for a Question. Returns (fields, errors)."""
    p = request.POST
    errors = []

    qtype = p.get('qtype')
    if qtype not in Question.Type.values:
        errors.append('Choose a valid question type.')
        qtype = Question.Type.MCQ

    text = (p.get('text') or '').strip()
    fields = {
        'qtype': qtype,
        'text': sanitize_html(text) if looks_like_html(text) else text,
        'subject_id': p.get('subject') or None,
        'grade_id': p.get('grade') or None,
        'difficulty': p.get('difficulty') or Question.Difficulty.MEDIUM,
        'strand': (p.get('strand') or '').strip(),
        'topic': (p.get('topic') or '').strip(),
        'term': p.get('term') or '',
        'expected_answer': (p.get('expected_answer') or '').strip(),
        'marks': p.get('marks') or '1',
        'options': [], 'pairs': [], 'accepted_answers': [],
        'correct_option': None, 'correct_bool': None,
    }
    if not fields['text']:
        errors.append('Question text is required.')
    if not fields['subject_id']:
        errors.append('Choose a subject / learning area.')
    if not fields['grade_id']:
        errors.append('Choose a grade.')
    try:
        fields['marks'] = Decimal(str(fields['marks']))
        if fields['marks'] <= 0:
            raise InvalidOperation
    except InvalidOperation:
        fields['marks'] = Decimal('1')
        errors.append('Marks must be a positive number.')

    if qtype == Question.Type.MCQ:
        options = []
        for o in p.getlist('option'):
            o = _rich_cell(o)
            if o:
                options.append(o)
        if len(options) < 2:
            errors.append('Multiple choice needs at least two options.')
        correct = p.get('correct_option')
        try:
            correct = int(correct)
            if not 0 <= correct < len(options):
                raise ValueError
        except (TypeError, ValueError):
            correct = None
            errors.append('Mark which option is correct.')
        fields['options'] = options
        fields['correct_option'] = correct
    elif qtype == Question.Type.TRUE_FALSE:
        val = p.get('correct_bool')
        if val not in ('true', 'false'):
            errors.append('Choose whether the statement is True or False.')
        else:
            fields['correct_bool'] = val == 'true'
    elif qtype == Question.Type.MATCHING:
        lefts, rights = p.getlist('pair_left'), p.getlist('pair_right')
        pairs = []
        for l, r in zip(lefts, rights):
            l, r = _rich_cell(l), _rich_cell(r)
            if l or r:
                pairs.append({'left': l, 'right': r})
        if len(pairs) < 2:
            errors.append('Matching needs at least two pairs.')
        fields['pairs'] = pairs
    elif qtype == Question.Type.SHORT_ANSWER:
        accepted = [a.strip() for a in p.getlist('accepted') if a.strip()]
        if not accepted:
            errors.append('Give at least one accepted answer.')
        fields['accepted_answers'] = accepted

    if qtype in (Question.Type.STRUCTURED, Question.Type.ESSAY) and not fields['expected_answer']:
        errors.append('Structured and essay questions need marking-scheme notes (expected answer / rubric).')

    return fields, errors


def _question_form_data(request, question=None):
    """Uniform form-data dict for the question form (POST-back or instance)."""
    if request.method == 'POST':
        p = request.POST
        return {
            'qtype': p.get('qtype') or 'MCQ', 'text': p.get('text') or '',
            'subject': p.get('subject') or '', 'grade': p.get('grade') or '',
            'marks': p.get('marks') or 1, 'difficulty': p.get('difficulty') or 'MEDIUM',
            'strand': p.get('strand') or '', 'topic': p.get('topic') or '',
            'term': p.get('term') or '', 'expected_answer': p.get('expected_answer') or '',
            'options': p.getlist('option'), 'correct_option': p.get('correct_option') or '',
            'correct_bool': p.get('correct_bool') or '',
            'pairs': list(zip(p.getlist('pair_left'), p.getlist('pair_right'))),
            'accepted': p.getlist('accepted'),
        }
    if question:
        return {
            'qtype': question.qtype, 'text': question.text,
            'subject': str(question.subject_id), 'grade': str(question.grade_id),
            'marks': question.marks, 'difficulty': question.difficulty,
            'strand': question.strand, 'topic': question.topic, 'term': question.term,
            'expected_answer': question.expected_answer,
            'options': question.options,
            'correct_option': '' if question.correct_option is None else str(question.correct_option),
            'correct_bool': '' if question.correct_bool is None else ('true' if question.correct_bool else 'false'),
            'pairs': [(x.get('left', ''), x.get('right', '')) for x in question.pairs],
            'accepted': question.accepted_answers,
        }
    return {
        'qtype': request.GET.get('type', 'MCQ'), 'text': '',
        'subject': '', 'grade': '', 'marks': 1, 'difficulty': 'MEDIUM',
        'strand': '', 'topic': '', 'term': '', 'expected_answer': '',
        'options': ['', ''], 'correct_option': '', 'correct_bool': '',
        'pairs': [('', ''), ('', '')], 'accepted': [''],
    }


@staff_required
def question_create(request):
    school = request.user.school
    if request.method == 'POST':
        fields, errors = _parse_question_post(request)
        if not errors:
            question = Question.objects.create(
                school=school, created_by=request.user, **fields,
            )
            messages.success(request, f'Question added to the bank ({question.get_qtype_display()}, {question.marks:g} marks).')
            if request.POST.get('next') == 'another':
                return redirect(f"{request.path}?type={question.qtype}")
            return redirect('assessments:library_tab', tab='questions')
        for e in errors:
            messages.error(request, e)

    return render(request, 'assessments/question_form.html', {
        'active': 'assessments', 'question': None,
        'fd': _question_form_data(request),
        'errors': request.method == 'POST',
        **_filter_context(school),
    })


@staff_required
def question_edit(request, pk):
    question = get_object_or_404(_school_questions(request.user.school), pk=pk)
    if question.is_central:
        messages.error(request, 'Central library questions are read-only.')
        return redirect('assessments:library_tab', tab='questions')

    if request.method == 'POST':
        fields, errors = _parse_question_post(request, question)
        if not errors:
            for k, v in fields.items():
                setattr(question, k, v)
            question.save()
            messages.success(request, 'Question updated.')
            return redirect('assessments:library_tab', tab='questions')
        for e in errors:
            messages.error(request, e)

    return render(request, 'assessments/question_form.html', {
        'active': 'assessments', 'question': question,
        'fd': _question_form_data(request, question if request.method != 'POST' else None),
        'errors': request.method == 'POST',
        **_filter_context(request.user.school),
    })


@require_POST
@staff_required
def question_delete(request, pk):
    question = get_object_or_404(_school_questions(request.user.school), pk=pk)
    if question.is_central:
        messages.error(request, 'Central library questions cannot be deleted.')
    else:
        try:
            question.delete()
            messages.success(request, 'Question deleted.')
        except IntegrityError:
            question.status = Question.Status.ARCHIVED
            question.save(update_fields=['status'])
            messages.warning(request, 'Question is used on a paper — it was archived instead of deleted.')
    return redirect('assessments:library_tab', tab='questions')


# ----------------------------------------------------------------------
# Paper builder
# ----------------------------------------------------------------------
def _paper_form_fields(request):
    p = request.POST
    return {
        'title': (p.get('title') or '').strip(),
        'subject_id': p.get('subject') or None,
        'grade_id': p.get('grade') or None,
        'term': p.get('term') or 'TERM_1',
        'academic_year': p.get('academic_year') or timezone.now().year,
        'type': p.get('type') or AssessmentPaper.Type.CAT,
        'duration_minutes': p.get('duration_minutes') or 60,
        'instructions': (p.get('instructions') or '').strip(),
        'version': (p.get('version') or 'A').strip().upper()[:5],
    }


def _validate_paper_fields(fields):
    errors = []
    if not fields['title']:
        errors.append('Paper title is required.')
    if not fields['subject_id']:
        errors.append('Choose a subject / learning area.')
    if not fields['grade_id']:
        errors.append('Choose a grade.')
    try:
        fields['academic_year'] = int(fields['academic_year'])
    except (TypeError, ValueError):
        fields['academic_year'] = timezone.now().year
    try:
        fields['duration_minutes'] = max(5, int(fields['duration_minutes']))
    except (TypeError, ValueError):
        fields['duration_minutes'] = 60
    return errors


@staff_required
def paper_create(request):
    school = request.user.school
    if request.method == 'POST':
        fields = _paper_form_fields(request)
        errors = _validate_paper_fields(fields)
        if not errors:
            paper = AssessmentPaper.objects.create(
                school=school, created_by=request.user, **fields,
            )
            messages.success(request, f'Paper "{paper.title}" created — now build it by adding sections and questions.')
            return redirect('assessments:paper_detail', pk=paper.pk)
        for e in errors:
            messages.error(request, e)

    return render(request, 'assessments/paper_form.html', {
        'active': 'assessments', 'paper': None, 'post': request.POST if request.method == 'POST' else None,
        'paper_types': AssessmentPaper.Type.choices, **_filter_context(school),
    })


def _editable_paper(request, pk):
    paper = get_object_or_404(
        AssessmentPaper.objects.select_related('subject', 'grade'), pk=pk, school=request.user.school,
    )
    return paper


@staff_required
def paper_edit(request, pk):
    paper = _editable_paper(request, pk)
    if not paper.is_editable:
        messages.error(request, 'Only draft or in-review papers can be edited.')
        return redirect('assessments:paper_detail', pk=paper.pk)
    if request.method == 'POST':
        fields = _paper_form_fields(request)
        errors = _validate_paper_fields(fields)
        if not errors:
            code_dirty = (fields['subject_id'] != paper.subject_id or fields['grade_id'] != paper.grade_id
                          or fields['term'] != paper.term or fields['version'] != paper.version)
            for k, v in fields.items():
                setattr(paper, k, v)
            if code_dirty:
                paper.paper_code = paper._generate_paper_code()
            paper.save()
            messages.success(request, 'Paper details updated.')
            return redirect('assessments:paper_detail', pk=paper.pk)
        for e in errors:
            messages.error(request, e)

    return render(request, 'assessments/paper_form.html', {
        'active': 'assessments', 'paper': paper, 'post': request.POST if request.method == 'POST' else None,
        'paper_types': AssessmentPaper.Type.choices, **_filter_context(request.user.school),
    })


@require_POST
@staff_required
def paper_delete(request, pk):
    paper = _editable_paper(request, pk)
    if paper.status != AssessmentPaper.Status.DRAFT:
        messages.error(request, 'Only draft papers can be deleted.')
        return redirect('assessments:paper_detail', pk=paper.pk)
    paper.delete()
    messages.success(request, 'Draft paper deleted.')
    return redirect('assessments:library')


@staff_required
def paper_detail(request, pk):
    """Builder screen: sections, items, and the bank picker."""
    paper = _editable_paper(request, pk)
    school = request.user.school

    # Bank picker filters — default to the paper's own subject + grade.
    bank = _school_questions(school).filter(status=Question.Status.APPROVED).select_related('subject', 'grade')
    get = request.GET.get
    bsubject = get('bsubject') or paper.subject_id
    bgrade = get('bgrade') or paper.grade_id
    if bsubject:
        bank = bank.filter(subject_id=bsubject)
    if bgrade:
        bank = bank.filter(grade_id=bgrade)
    bank = _question_filters(request, bank, prefix='b')
    used_ids = set(paper.items.values_list('question_id', flat=True))

    sections = list(paper.sections.prefetch_related('items__question'))
    unsectioned = list(paper.items.filter(section__isnull=True).select_related('question'))

    # Numbered groups for display: each section in order, unsectioned items last.
    number = 0
    groups = []
    for s in sections:
        rows = []
        for it in s.items.all():
            number += 1
            rows.append((number, it))
        groups.append((s, rows))
    if unsectioned:
        rows = []
        for it in unsectioned:
            number += 1
            rows.append((number, it))
        groups.append((None, rows))

    return render(request, 'assessments/paper_detail.html', {
        'active': 'assessments',
        'paper': paper,
        'sections': sections,
        'groups': groups,
        'bank': bank[:150],
        'used_ids': used_ids,
        'assignments': paper.assignments.select_related('stream', 'stream__grade'),
        'can_moderate': user_can_moderate(request.user),
        'bsubject': str(bsubject or ''), 'bgrade': str(bgrade or ''),
        **_filter_context(school),
    })


@require_POST
@staff_required
def section_add(request, pk):
    paper = _editable_paper(request, pk)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)
    title = (request.POST.get('title') or '').strip()
    if not title:
        count = paper.sections.count()
        title = f'Section {chr(65 + count)}'
    order = (paper.sections.aggregate(m=Max('order'))['m'] or 0) + 1
    PaperSection.objects.create(
        school=paper.school, paper=paper, title=title,
        instructions=(request.POST.get('instructions') or '').strip(), order=order,
    )
    messages.success(request, f'Section "{title}" added.')
    return redirect('assessments:paper_detail', pk=pk)


@require_POST
@staff_required
def section_delete(request, pk, section_id):
    paper = _editable_paper(request, pk)
    section = get_object_or_404(paper.sections, pk=section_id)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)
    section.items.update(section=None)  # keep the questions, drop the sectioning
    section.delete()
    messages.success(request, 'Section removed — its questions were kept.')
    return redirect('assessments:paper_detail', pk=pk)


@require_POST
@staff_required
def paper_add_questions(request, pk):
    """Add selected bank questions to a section (or unsectioned)."""
    paper = _editable_paper(request, pk)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)

    ids = [i for i in request.POST.getlist('question_ids') if i.isdigit()]
    section = None
    if request.POST.get('section'):
        section = get_object_or_404(paper.sections, pk=request.POST['section'])

    bank = _school_questions(request.user.school).filter(pk__in=ids)
    existing = set(paper.items.values_list('question_id', flat=True))
    order = (paper.items.aggregate(m=Max('order'))['m'] or 0)
    added = 0
    for q in bank:
        if q.pk in existing:
            continue
        order += 1
        PaperItem.objects.create(paper=paper, section=section, question=q, order=order, marks=q.marks)
        added += 1
    if added:
        messages.success(request, f'{added} question{"s" if added != 1 else ""} added to the paper.')
    else:
        messages.info(request, 'No new questions were added (selection empty or already on the paper).')
    return redirect('assessments:paper_detail', pk=pk)


@staff_required
def scratch_question_add(request, pk):
    """Create a bank question and place it straight on the paper."""
    paper = _editable_paper(request, pk)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)

    if request.method == 'GET':
        # Pre-fill the paper's subject/grade so the question lands in the right bank slot.
        fd = _question_form_data(request)
        fd['subject'], fd['grade'] = str(paper.subject_id), str(paper.grade_id)
        return render(request, 'assessments/question_form.html', {
            'active': 'assessments', 'question': None, 'fd': fd,
            'errors': False, 'paper': paper,
            'sections': paper.sections.all(),
            **_filter_context(request.user.school),
        })

    fields, errors = _parse_question_post(request)
    if errors:
        for e in errors:
            messages.error(request, e)
        return render(request, 'assessments/question_form.html', {
            'active': 'assessments', 'question': None,
            'fd': _question_form_data(request),
            'errors': True, 'paper': paper,
            'sections': paper.sections.all(),
            **_filter_context(request.user.school),
        })

    section = None
    if request.POST.get('section'):
        section = paper.sections.filter(pk=request.POST['section']).first()

    q = Question.objects.create(school=paper.school, created_by=request.user, **fields)
    order = (paper.items.aggregate(m=Max('order'))['m'] or 0) + 1
    PaperItem.objects.create(paper=paper, section=section, question=q, order=order, marks=q.marks)
    messages.success(request, 'Question created and added to the paper.')
    return redirect('assessments:paper_detail', pk=pk)


def _paper_item(request, pk, item_id):
    paper = _editable_paper(request, pk)
    item = get_object_or_404(paper.items.select_related('question'), pk=item_id)
    return paper, item


@require_POST
@staff_required
def item_remove(request, pk, item_id):
    paper, item = _paper_item(request, pk, item_id)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)
    item.delete()
    return redirect('assessments:paper_detail', pk=pk)


@require_POST
@staff_required
def item_move(request, pk, item_id):
    paper, item = _paper_item(request, pk, item_id)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)
    direction = request.POST.get('direction')
    items = list(paper.items.order_by('order', 'pk'))
    idx = next((i for i, it in enumerate(items) if it.pk == item.pk), None)
    if idx is not None:
        swap = idx - 1 if direction == 'up' else idx + 1 if direction == 'down' else None
        if swap is not None and 0 <= swap < len(items):
            items[idx].order, items[swap].order = items[swap].order, items[idx].order
            PaperItem.objects.bulk_update([items[idx], items[swap]], ['order'])
    return redirect('assessments:paper_detail', pk=pk)


@require_POST
@staff_required
def item_update(request, pk, item_id):
    """Update an item's marks and section."""
    paper, item = _paper_item(request, pk, item_id)
    if not paper.is_editable:
        messages.error(request, 'This paper is locked.')
        return redirect('assessments:paper_detail', pk=pk)
    try:
        marks = Decimal(str(request.POST.get('marks') or item.marks))
        if marks > 0:
            item.marks = marks
    except (InvalidOperation, TypeError):
        pass
    if 'section' in request.POST:
        sid = request.POST.get('section')
        item.section = paper.sections.filter(pk=sid).first() if sid else None
    item.save()
    return redirect('assessments:paper_detail', pk=pk)


# ----------------------------------------------------------------------
# Lifecycle: review → publish → close
# ----------------------------------------------------------------------
def _notify_moderators(request, paper):
    """Tell every admin + designated moderator a paper is awaiting review."""
    admins = User.objects.filter(school=request.user.school, role=User.Role.ADMIN, is_active=True)
    moderators = User.objects.filter(
        moderator_grants__school=request.user.school, is_active=True,
    )
    recipients = list({*admins, *moderators} - {request.user})
    if recipients:
        notify(
            request.user.school, recipients,
            title=f'{paper.title} awaiting moderation',
            body=f'{paper.paper_code} ({paper.subject.name} · {paper.grade.name}) was submitted for review.',
            kind=Notification.Kind.ASSESSMENT,
            link=f'/assessments/papers/{paper.pk}/',
            dedupe_key=f'moderate-{paper.pk}',
        )


@admin_required
def moderators(request):
    """Admin page: designate which teachers may approve papers (HOD role)."""
    school = request.user.school
    teachers = User.objects.filter(
        school=school, role=User.Role.TEACHER, is_active=True,
    ).order_by('first_name', 'last_name')
    moderator_ids = set(AssessmentModerator.objects.filter(school=school)
                        .values_list('user_id', flat=True))
    return render(request, 'assessments/moderators.html', {
        'active': 'assessments', 'teachers': teachers, 'moderator_ids': moderator_ids,
    })


@require_POST
@admin_required
def moderator_toggle(request, user_id):
    school = request.user.school
    teacher = get_object_or_404(User, pk=user_id, school=school, role=User.Role.TEACHER)
    grant = AssessmentModerator.objects.filter(school=school, user=teacher).first()
    if grant:
        grant.delete()
        messages.success(request, f'{teacher.first_name} {teacher.last_name} can no longer moderate papers.')
    else:
        AssessmentModerator.objects.create(school=school, user=teacher, added_by=request.user)
        messages.success(request, f'{teacher.first_name} {teacher.last_name} can now approve & publish papers.')
    return redirect('assessments:moderators')


@require_POST
@staff_required
def paper_status(request, pk):
    paper = _editable_paper(request, pk)
    action = request.POST.get('action')
    S = AssessmentPaper.Status

    if action == 'submit_review' and paper.status == S.DRAFT:
        if paper.question_count == 0:
            messages.error(request, 'Add at least one question before submitting for review.')
        else:
            paper.status = S.IN_REVIEW
            paper.review_note = ''
            paper.save(update_fields=['status', 'review_note', 'updated_at'])
            _notify_moderators(request, paper)
            messages.success(request, 'Paper submitted for review.')
    elif action == 'publish' and paper.status in (S.DRAFT, S.IN_REVIEW):
        if not user_can_moderate(request.user):
            messages.error(request, 'Only an administrator or designated moderator can publish papers.')
        elif paper.question_count == 0:
            messages.error(request, 'Add at least one question before publishing.')
        else:
            paper.status = S.PUBLISHED
            paper.reviewed_by = request.user
            paper.review_note = ''
            paper.save(update_fields=['status', 'reviewed_by', 'review_note', 'updated_at'])
            if paper.created_by and paper.created_by_id != request.user.pk:
                notify(
                    request.user.school, [paper.created_by],
                    title=f'{paper.title} approved & published',
                    body=f'{paper.paper_code} is now live — you can assign it to classes.',
                    kind=Notification.Kind.ASSESSMENT,
                    link=f'/assessments/papers/{paper.pk}/',
                )
            messages.success(request, f'Paper published ({paper.paper_code}). You can now assign it to classes.')
    elif action == 'return_draft' and paper.status == S.IN_REVIEW:
        if not user_can_moderate(request.user):
            messages.error(request, 'Only an administrator or moderator can return papers.')
        else:
            paper.status = S.DRAFT
            paper.review_note = (request.POST.get('review_note') or '').strip()[:255]
            paper.reviewed_by = request.user
            paper.save(update_fields=['status', 'review_note', 'reviewed_by', 'updated_at'])
            if paper.created_by:
                notify(
                    request.user.school, [paper.created_by],
                    title=f'{paper.title} returned for revision',
                    body=paper.review_note or 'The moderator returned this paper — see the builder for notes.',
                    kind=Notification.Kind.ASSESSMENT,
                    link=f'/assessments/papers/{paper.pk}/',
                )
            messages.success(request, 'Paper returned to draft with a note for the author.')
    elif action == 'revert_draft' and paper.status in (S.IN_REVIEW, S.PUBLISHED):
        paper.status = S.DRAFT
        paper.save(update_fields=['status', 'updated_at'])
        messages.success(request, 'Paper reverted to draft.')
    elif action == 'close' and paper.status == S.PUBLISHED:
        paper.status = S.CLOSED
        paper.save(update_fields=['status', 'updated_at'])
        messages.success(request, 'Paper closed.')
    else:
        messages.error(request, 'That status change is not allowed.')
    return redirect('assessments:paper_detail', pk=pk)


@require_POST
@staff_required
def paper_duplicate(request, pk):
    """Clone a paper — used to produce Version B (and beyond)."""
    source = _editable_paper(request, pk)
    with transaction.atomic():
        next_version = chr(ord('A') + AssessmentPaper.objects.filter(
            school=source.school, title=source.title,
        ).count())
        clone = AssessmentPaper.objects.create(
            school=source.school, title=source.title, subject=source.subject,
            grade=source.grade, term=source.term, academic_year=source.academic_year,
            type=source.type, duration_minutes=source.duration_minutes,
            instructions=source.instructions, version=next_version,
            created_by=request.user,
        )
        section_map = {}
        for s in source.sections.all():
            ns = PaperSection.objects.create(
                school=source.school, paper=clone, title=s.title,
                instructions=s.instructions, order=s.order,
            )
            section_map[s.pk] = ns
        for it in source.items.all():
            PaperItem.objects.create(
                paper=clone, section=section_map.get(it.section_id),
                question=it.question, order=it.order, marks=it.marks,
            )
    messages.success(request, f'Duplicated as Version {clone.version} ({clone.paper_code}).')
    return redirect('assessments:paper_detail', pk=clone.pk)


# ----------------------------------------------------------------------
# Preview (branded) and assign
# ----------------------------------------------------------------------
@staff_required
def paper_preview(request, pk):
    """On-screen branded preview — mirrors the printed paper layout (§9/§12)."""
    paper = get_object_or_404(
        AssessmentPaper.objects.select_related('subject', 'grade', 'created_by'),
        pk=pk, school=request.user.school,
    )
    scheme = request.GET.get('scheme') == '1'
    sections = list(paper.sections.prefetch_related('items__question'))
    unsectioned = list(paper.items.filter(section__isnull=True).select_related('question'))

    # Global question numbering: sections in order, unsectioned items last.
    number = 0
    numbered_sections = []
    for s in sections:
        rows = []
        for it in s.items.all():
            number += 1
            rows.append((number, it))
        numbered_sections.append((s, rows))
    numbered = []
    for it in unsectioned:
        number += 1
        numbered.append((number, it))

    return render(request, 'assessments/paper_preview.html', {
        'active': 'assessments',
        'paper': paper,
        'scheme': scheme,
        'numbered': numbered,
        'numbered_sections': numbered_sections,
        'total_questions': number,
    })


@staff_required
def paper_assign(request, pk):
    """Assign a published paper to streams with a sitting window."""
    paper = _editable_paper(request, pk)
    school = request.user.school

    if request.method == 'POST':
        if paper.status != AssessmentPaper.Status.PUBLISHED:
            messages.error(request, 'Publish the paper before assigning it.')
            return redirect('assessments:paper_detail', pk=pk)
        stream_ids = [s for s in request.POST.getlist('streams') if s.isdigit()]
        open_at = request.POST.get('open_at')
        close_at = request.POST.get('close_at')
        try:
            open_dt = timezone.make_aware(datetime.fromisoformat(open_at))
            close_dt = timezone.make_aware(datetime.fromisoformat(close_at))
        except (TypeError, ValueError):
            messages.error(request, 'Give a valid open and close date/time.')
            return redirect('assessments:paper_assign', pk=pk)
        if close_dt <= open_dt:
            messages.error(request, 'The close time must be after the open time.')
            return redirect('assessments:paper_assign', pk=pk)
        if not stream_ids:
            messages.error(request, 'Choose at least one class/stream.')
            return redirect('assessments:paper_assign', pk=pk)

        try:
            max_attempts = max(1, int(request.POST.get('max_attempts') or 1))
        except ValueError:
            max_attempts = 1

        created = 0
        for stream in StreamDefinition.objects.filter(school=school, pk__in=stream_ids).select_related('grade'):
            assignment, was = PaperAssignment.objects.get_or_create(
                school=school, paper=paper, stream=stream,
                defaults={
                    'open_at': open_dt, 'close_at': close_dt,
                    'max_attempts': max_attempts,
                    'shuffle_questions': bool(request.POST.get('shuffle_questions')),
                    'shuffle_options': bool(request.POST.get('shuffle_options')),
                    'created_by': request.user,
                },
            )
            if was:
                from .analytics_views import notify_parents_of_assignment
                notify_parents_of_assignment(assignment)
            created += int(was)
        messages.success(request, f'Assigned to {created} stream{"s" if created != 1 else ""}.')
        return redirect('assessments:paper_detail', pk=pk)

    streams = StreamDefinition.objects.filter(school=school, grade=paper.grade).select_related('grade')
    return render(request, 'assessments/paper_assign.html', {
        'active': 'assessments', 'paper': paper, 'streams': streams,
        'assignments': paper.assignments.select_related('stream'),
        'now': timezone.now(),
    })


@require_POST
@staff_required
def assignment_delete(request, pk, assignment_id):
    paper = _editable_paper(request, pk)
    assignment = get_object_or_404(paper.assignments, pk=assignment_id)
    assignment.delete()
    messages.success(request, 'Assignment removed.')
    return redirect('assessments:paper_detail', pk=pk)


# ----------------------------------------------------------------------
# Learner exam PINs (admission number + PIN sign-in — blueprint §3)
# ----------------------------------------------------------------------
@staff_required
def learner_pins(request):
    """Issue / reset exam PINs per stream. PINs are stored hashed and shown once."""
    school = request.user.school
    generated = None  # [(student, pin)] shown once after generation

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'generate':
            stream = get_object_or_404(
                StreamDefinition.objects.select_related('grade'),
                pk=request.POST.get('stream'), school=school,
            )
            students = Student.objects.filter(
                school=school, stream=stream, is_alumni=False, is_removed=False, exam_pin_hash='',
            ).order_by('admission_number')
            generated = []
            with transaction.atomic():
                for st in students:
                    pin = generate_exam_pin()
                    st.set_exam_pin(pin)
                    st.save(update_fields=['exam_pin_hash', 'exam_pin_issued_at'])
                    generated.append((st, pin))
            if generated:
                messages.success(request, f'Generated {len(generated)} new PIN{"s" if len(generated) != 1 else ""} — print or copy them now, they will not be shown again.')
            else:
                messages.info(request, 'Every learner in that stream already has a PIN. Use reset for individuals.')
            request.session['pin_batch'] = [[s.pk, p] for s, p in generated]
            return redirect(f"{request.path}?stream={stream.pk}&show=1")

        if action == 'reset':
            student = get_object_or_404(Student, pk=request.POST.get('student'), school=school)
            pin = generate_exam_pin()
            student.set_exam_pin(pin)
            student.save(update_fields=['exam_pin_hash', 'exam_pin_issued_at'])
            request.session['pin_batch'] = [[student.pk, pin]]
            messages.success(request, f'PIN reset for {student.first_name} {student.last_name}.')
            return redirect(f"{request.path}?stream={student.stream_id}&show=1")

    # Show a just-generated batch (kept in session until printed).
    batch = None
    if request.GET.get('show') == '1' and 'pin_batch' in request.session:
        batch = request.session.get('pin_batch')
        ids = [row[0] for row in batch]
        students_by_id = {s.pk: s for s in Student.objects.filter(pk__in=ids)}
        batch = [(students_by_id[i], p) for i, p in batch if i in students_by_id]

    selected_stream = None
    students = []
    if request.GET.get('stream'):
        selected_stream = StreamDefinition.objects.filter(
            pk=request.GET['stream'], school=school,
        ).select_related('grade').first()
        if selected_stream:
            students = Student.objects.filter(
                school=school, stream=selected_stream, is_alumni=False, is_removed=False,
            ).order_by('admission_number')

    return render(request, 'assessments/learner_pins.html', {
        'active': 'assessments',
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'streams': StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'),
        'selected_stream': selected_stream,
        'students': students,
        'batch': batch,
    })


@staff_required
def pins_print(request):
    """Printable credential sheet for a just-generated PIN batch."""
    batch = request.session.pop('pin_batch', None)
    if not batch:
        messages.error(request, 'No freshly generated PINs to print — generate or reset first.')
        return redirect('assessments:learner_pins')
    ids = [row[0] for row in batch]
    students_by_id = {s.pk: s for s in Student.objects.filter(pk__in=ids).select_related('stream', 'grade')}
    rows = [(students_by_id[i], p) for i, p in batch if i in students_by_id]
    return render(request, 'assessments/pins_print.html', {
        'rows': rows, 'school': request.user.school,
    })
