"""Mwalimu Darasa — Subject Space content management (staff side).

Spaces, units, notes (versions / approval / library), assignments
(marking, release, extensions, bulk tools, markbook push), forum
moderation, notices, messages and polls.
"""
import io
import json
import zipfile
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Q
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from openpyxl import Workbook

from portal.middleware import log_activity
from portal.models import (
    AcademicTerm, Mark, Notification, Student, Subject,
    SubjectAssignment, TeacherProfile, User,
)
from portal.notifications import notify
from portal.richtext import sanitize_html

from .access import (
    admin_required, can_manage_space, darasa_required, log_access,
    staff_required, teacher_profile, teacher_streams, teacher_subjects,
)
from .models import (
    AssessmentLink, Assignment, ExtensionRequest, ForumPost, ForumThread,
    Item, Message, MessageThread, Note, NoteFile, NoteVersion, NoteView,
    Notice, PersonalBookmark, Poll, PollVote, SpaceEnrolment, SpaceProgress,
    SpaceRating, SubjectSpace, Submission, SubmissionFile, Unit, VcSession,
    DarasaSettings,
)
from .services import (
    ensure_spaces, item_status, missing_students, publish_note,
    recompute_progress, release_due, save_note_edit, snapshot_version,
    submit_submission, submissions_for_marking,
)
from .views import _is_admin, _teacher


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _space_or_404(request, pk):
    return get_object_or_404(
        SubjectSpace.objects.select_related(
            'stream', 'stream__grade', 'subject', 'term', 'owner'),
        pk=pk, school=request.darasa_school)


def _require_manage(request, space):
    teacher = _teacher(request)
    if not can_manage_space(request.user, teacher, space):
        messages.error(request, 'You can only manage spaces you teach or own.')
        return False
    return True


def _unit_or_404(request, pk):
    return get_object_or_404(
        Unit.objects.select_related('space', 'space__subject', 'space__stream'),
        pk=pk, school=request.darasa_school)


def _note_or_404(request, pk):
    return get_object_or_404(
        Note.objects.select_related(
            'item', 'item__unit', 'item__unit__space',
            'item__unit__space__subject'),
        pk=pk, school=request.darasa_school)


def _assignment_or_404(request, pk):
    return get_object_or_404(
        Assignment.objects.select_related(
            'item', 'item__unit', 'item__unit__space',
            'item__unit__space__subject'),
        pk=pk, school=request.darasa_school)


def _upload_ok(request, f, limit_mb):
    if f.size > limit_mb * 1024 * 1024:
        messages.error(
            request, f'"{f.name}" is too large — the school limit is {limit_mb} MB.')
        return False
    return True


def _parse_dt(value):
    if not value:
        return None
    try:
        dt = timezone.datetime.fromisoformat(value)
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Spaces (VC-24, VC-51)
# ---------------------------------------------------------------------------
@staff_required
def space_list(request):
    school = request.darasa_school
    ensure_spaces(school)
    teacher = _teacher(request)
    spaces = (SubjectSpace.objects.filter(school=school)
              .select_related('subject', 'stream', 'stream__grade', 'term')
              .annotate(units_n=Count('units'),
                        students_n=Count('enrolments')))
    if not _is_admin(request) and teacher:
        taught = set(SubjectAssignment.objects.filter(
            school=school, teacher=teacher,
        ).values_list('stream_id', 'subject_id'))
        spaces = [s for s in spaces
                  if s.owner_id == teacher.pk
                  or (s.stream_id, s.subject_id) in taught]
    return render(request, 'darasa/staff/spaces.html', {
        'spaces': spaces,
        'terms': AcademicTerm.objects.filter(school=school)})


@staff_required
def space_new(request):
    """Create a space manually — or a revision space with an enrol code."""
    school = request.darasa_school
    teacher = _teacher(request)
    streams = teacher_streams(school, teacher, request.user)
    terms = AcademicTerm.objects.filter(school=school)
    if request.method == 'POST':
        stream = streams.filter(pk=request.POST.get('stream')).first()
        term = terms.filter(pk=request.POST.get('term')).first()
        if not (stream and term):
            messages.error(request, 'Choose a class group and term.')
            return redirect('darasa:space_new')
        subject = teacher_subjects(school, teacher, stream, request.user).filter(
            pk=request.POST.get('subject')).first()
        if subject is None:
            messages.error(request, 'Choose a subject you teach in that class.')
            return redirect('darasa:space_new')
        is_revision = request.POST.get('is_revision') == 'on'
        space, created = SubjectSpace.objects.get_or_create(
            school=school, stream=stream, subject=subject, term=term,
            defaults={'owner': teacher, 'is_revision': is_revision})
        if is_revision and not space.enrol_code:
            space.regenerate_enrol_code()
            space.save(update_fields=['enrol_code'])
        if request.FILES.get('image'):
            space.image = request.FILES['image']
            space.save(update_fields=['image'])
        log_activity(request, f'Created Subject Space: {space}', category='CREATE')
        messages.success(
            request,
            'Subject Space ready.' if created else 'That space already exists.')
        return redirect('darasa:space_manage', pk=space.pk)
    admin_view = _is_admin(request) or teacher is None
    streams = list(streams.prefetch_related('grade__available_subjects'))
    assign_qs = SubjectAssignment.objects.filter(school=school)
    if not admin_view:
        assign_qs = assign_qs.filter(teacher=teacher)
    assigned = {}
    for stream_id, subject_id in assign_qs.values_list('stream_id', 'subject_id'):
        assigned.setdefault(stream_id, set()).add(subject_id)
    by_id = {s.pk: s for s in Subject.objects.filter(
        school=school, is_active=True).order_by('name')}
    stream_subjects = {}
    for st in streams:
        ids = set(assigned.get(st.pk, ()))
        if admin_view:
            ids.update(s.pk for s in st.grade.available_subjects.all())
            if not ids:
                ids = set(by_id)
        stream_subjects[str(st.pk)] = [
            {'id': s.pk, 'name': str(s)}
            for s in sorted((by_id[i] for i in ids if i in by_id),
                            key=lambda s: s.name)]
    return render(request, 'darasa/staff/space_form.html', {
        'streams': streams, 'terms': terms,
        'stream_subjects_json': json.dumps(stream_subjects),
        'all_subjects': _is_admin(request)})


@staff_required
def space_manage(request, pk):
    """Teacher/admin view of a Subject Space — units, stats, settings."""
    space = _space_or_404(request, pk)
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    release_due(request.darasa_school)

    students = list(space.students())
    progress = {p.student_id: p for p in
                SpaceProgress.objects.filter(space=space)}
    units = list(space.units.prefetch_related(
        'items', 'items__note', 'items__assignment', 'items__poll'))
    for u in units:
        u.task_items = [i for i in u.items.all()
                        if i.kind in (Item.Kind.ASSIGNMENT, Item.Kind.NOTE,
                                      Item.Kind.POLL)]
    # Teacher counters on the space header (blueprint teacher view)
    notes_opened = NoteView.objects.filter(
        note__item__unit__space=space).values('student_id').distinct().count()
    to_mark = Submission.objects.filter(
        assignment__item__unit__space=space,
        status__in=[Submission.Status.SUBMITTED, Submission.Status.LATE],
    ).values('student_id', 'assignment_id').distinct().count()
    need_check = sum(1 for s in students
                     if progress.get(s.pk) and progress[s.pk].at_risk)

    rating_avg, rating_n = SpaceRating.summary(space)
    return render(request, 'darasa/staff/space_manage.html', {
        'space': space, 'units': units, 'students': students,
        'progress': progress, 'notes_opened': notes_opened,
        'to_mark': to_mark, 'need_check': need_check,
        'rating_avg': rating_avg, 'rating_n': rating_n,
        'rating_min': SpaceRating.RATING_THRESHOLD,
        'enrolments': space.enrolments.select_related('student'),
        'teachers': space.teachers(), 'admin': _is_admin(request),
    })


@require_POST
@staff_required
def space_settings(request, pk):
    """Space options: image, colour, quick tiles, skills tab, enrol code."""
    space = _space_or_404(request, pk)
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    if request.FILES.get('image'):
        space.image = request.FILES['image']
    space.colour = (request.POST.get('colour') or '')[:7]
    space.skills_tab = request.POST.get('skills_tab') == 'on'
    tiles = []
    for i in range(3):
        label = (request.POST.get(f'tile{i}_label') or '').strip()
        url = (request.POST.get(f'tile{i}_url') or '').strip()
        tiles.append({'label': label or ['School Guide', 'Notice Board',
                                         'Study Pack'][i], 'url': url})
    space.quick_tiles = tiles
    if request.POST.get('regen_code') == 'on':
        space.regenerate_enrol_code()
    if request.FILES.get('meet_video'):
        space.meet_video = request.FILES['meet_video']
    space.save()
    messages.success(request, 'Space settings saved.')
    return redirect('darasa:space_manage', pk=pk)


@staff_required
def space_copy(request, pk):
    """Copy a Subject Space's structure to a new term or class (VC-32)."""
    space = _space_or_404(request, pk)
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    school = request.darasa_school
    if request.method == 'POST':
        term = get_object_or_404(AcademicTerm, pk=request.POST.get('term'),
                                 school=school)
        stream = space.stream
        if request.POST.get('stream'):
            from portal.models import StreamDefinition
            stream = get_object_or_404(StreamDefinition,
                                       pk=request.POST['stream'],
                                       school=school)
        new_space, created = SubjectSpace.objects.get_or_create(
            school=school, stream=stream, subject=space.subject, term=term,
            defaults={'owner': space.owner or _teacher(request)})
        _copy_space_contents(space, new_space,
                             only_units=request.POST.getlist('unit'))
        messages.success(
            request,
            f'Copied into {new_space}.' if created
            else 'Space already existed — units were merged in.')
        return redirect('darasa:space_manage', pk=new_space.pk)
    return render(request, 'darasa/staff/space_copy.html', {
        'space': space,
        'terms': AcademicTerm.objects.filter(school=school),
        'streams': teacher_streams(school, _teacher(request), request.user),
    })


def _copy_space_contents(src, dest, only_units=None):
    for u in src.units.all():
        if only_units and str(u.pk) not in only_units:
            continue
        new_u = Unit.objects.create(
            school=dest.school, space=dest, title=u.title, position=u.position,
            release_at=u.release_at, author=u.author,
            study_minutes=u.study_minutes, overview=u.overview,
            i_can_goals=u.i_can_goals, status=u.status)
        for item in u.items.all():
            new_item = Item.objects.create(
                school=dest.school, unit=new_u, kind=item.kind,
                title=item.title, position=item.position,
                visible_from=item.visible_from)
            if item.kind == Item.Kind.NOTE and hasattr(item, 'note'):
                src_note = item.note
                note = Note.objects.create(
                    school=dest.school, item=new_item, body=src_note.body,
                    status=Note.Status.DRAFT, current_version=1,
                    allow_download=src_note.allow_download,
                    requires_approval=src_note.requires_approval)
                snapshot_version(note)
            elif item.kind == Item.Kind.ASSIGNMENT and hasattr(item, 'assignment'):
                src_a = item.assignment
                Assignment.objects.create(
                    school=dest.school, item=new_item, atype=src_a.atype,
                    instructions=src_a.instructions, due_at=src_a.due_at,
                    cutoff_at=src_a.cutoff_at, late_rule=src_a.late_rule,
                    penalty_pct=src_a.penalty_pct, resubmit_until=src_a.resubmit_until,
                    max_score=src_a.max_score, counts_to_report=src_a.counts_to_report,
                    weight_pct=src_a.weight_pct, rubric=src_a.rubric,
                    status='DRAFT')


@staff_required
def subject_library(request):
    """Shared notes library — teachers of the same subject copy each
    other's notes (VC-32)."""
    school = request.darasa_school
    teacher = _teacher(request)
    if teacher:
        subject_ids = SubjectAssignment.objects.filter(
            school=school, teacher=teacher).values_list('subject_id', flat=True)
    else:
        subject_ids = None
    notes = (Note.objects.filter(school=school, shared_library=True,
                                 status=Note.Status.PUBLISHED)
             .select_related('item__unit__space__subject',
                             'item__unit__space__stream'))
    if subject_ids is not None:
        notes = notes.filter(item__unit__space__subject_id__in=subject_ids)
    my_spaces = SubjectSpace.objects.filter(school=school)
    if teacher:
        my_spaces = my_spaces.filter(owner=teacher)
    return render(request, 'darasa/staff/library.html', {
        'notes': notes[:200], 'my_spaces': my_spaces})


@require_POST
@staff_required
def note_share(request, pk):
    note = _note_or_404(request, pk)
    if _require_manage(request, note.item.unit.space):
        note.shared_library = not note.shared_library
        note.save(update_fields=['shared_library'])
        messages.success(
            request,
            'Shared in the subject library.' if note.shared_library
            else 'Removed from the library.')
    return redirect('darasa:note_edit', pk=pk)


@require_POST
@staff_required
def note_copy(request, pk):
    """Copy a library note into one of my spaces/units (VC-32)."""
    note = _note_or_404(request, pk)
    unit = _unit_or_404(request, request.POST.get('unit'))
    if not _require_manage(request, unit.space):
        messages.error(request, 'Not your space.')
        return redirect('darasa:library')
    new_item = Item.objects.create(
        school=unit.school, unit=unit, kind=Item.Kind.NOTE,
        title=note.item.title, position=unit.items.count() + 1)
    new_note = Note.objects.create(
        school=unit.school, item=new_item, body=note.body,
        status=Note.Status.DRAFT, allow_download=note.allow_download)
    snapshot_version(new_note)
    for f in note.files.all():
        NoteFile.objects.create(
            school=unit.school, note=new_note, file=f.file, title=f.title,
            allow_download=f.allow_download)
    messages.success(request, 'Note copied into your unit — edit and publish it.')
    return redirect('darasa:note_edit', pk=new_note.pk)


# ---------------------------------------------------------------------------
# Units + items (VC-24, VC-52)
# ---------------------------------------------------------------------------
@require_POST
@staff_required
def unit_new(request, pk):
    space = _space_or_404(request, pk)
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    title = (request.POST.get('title') or '').strip()
    if not title:
        messages.error(request, 'Unit title is required.')
        return redirect('darasa:space_manage', pk=pk)
    Unit.objects.create(
        school=space.school, space=space, title=title,
        position=space.units.count() + 1,
        author=_teacher(request),
        study_minutes=int(request.POST.get('study_minutes') or 0),
        overview=(request.POST.get('overview') or ''),
        i_can_goals=(request.POST.get('i_can_goals') or ''),
        release_at=_parse_dt(request.POST.get('release_at')),
        status=(Unit.Status.SCHEDULED if _parse_dt(request.POST.get('release_at'))
                else Unit.Status.PUBLISHED))
    messages.success(request, 'Unit added.')
    return redirect('darasa:space_manage', pk=pk)


@staff_required
def unit_edit(request, pk):
    unit = _unit_or_404(request, pk)
    if not _require_manage(request, unit.space):
        return redirect('darasa:spaces')
    if request.method == 'POST':
        unit.title = (request.POST.get('title') or unit.title).strip()
        unit.study_minutes = int(request.POST.get('study_minutes') or 0)
        unit.overview = request.POST.get('overview', '')
        unit.i_can_goals = request.POST.get('i_can_goals', '')
        unit.release_at = _parse_dt(request.POST.get('release_at'))
        unit.status = request.POST.get('status', unit.status)
        if unit.status not in Unit.Status.values:
            unit.status = Unit.Status.DRAFT
        unit.save()
        messages.success(request, 'Unit saved.')
        return redirect('darasa:space_manage', pk=unit.space_id)
    return render(request, 'darasa/staff/unit_form.html', {'unit': unit})


@require_POST
@staff_required
def unit_delete(request, pk):
    unit = _unit_or_404(request, pk)
    if _require_manage(request, unit.space):
        unit.delete()
        messages.success(request, 'Unit deleted.')
    return redirect('darasa:space_manage', pk=unit.space_id)


@require_POST
@staff_required
def item_delete(request, pk):
    item = get_object_or_404(Item.objects.select_related('unit__space'),
                             pk=pk, school=request.darasa_school)
    if _require_manage(request, item.unit.space):
        item.delete()
        messages.success(request, 'Item removed.')
    return redirect('darasa:space_manage', pk=item.unit.space_id)


@require_POST
@staff_required
def item_move(request, pk):
    item = get_object_or_404(Item, pk=pk, school=request.darasa_school)
    if not _require_manage(request, item.unit.space):
        return redirect('darasa:spaces')
    direction = request.POST.get('dir')
    siblings = list(item.unit.items.order_by('position', 'pk'))
    idx = next(i for i, it in enumerate(siblings) if it.pk == item.pk)
    swap = idx - 1 if direction == 'up' else idx + 1
    if 0 <= swap < len(siblings):
        siblings[idx].position, siblings[swap].position = (
            siblings[swap].position, siblings[idx].position)
        siblings[idx].save(update_fields=['position'])
        siblings[swap].save(update_fields=['position'])
    return redirect('darasa:space_manage', pk=item.unit.space_id)


# ---------------------------------------------------------------------------
# Notes (VC-26 … VC-33)
# ---------------------------------------------------------------------------
@staff_required
def note_new(request):
    unit = _unit_or_404(request, request.GET.get('unit'))
    if not _require_manage(request, unit.space):
        return redirect('darasa:spaces')
    if request.method == 'POST':
        return _save_note_form(request, unit=unit)
    return render(request, 'darasa/staff/note_form.html', {
        'unit': unit, 'note': None})


@staff_required
def note_edit(request, pk):
    note = _note_or_404(request, pk)
    if not _require_manage(request, note.item.unit.space):
        return redirect('darasa:spaces')
    if request.method == 'POST':
        return _save_note_form(request, note=note)
    return render(request, 'darasa/staff/note_form.html', {
        'unit': note.item.unit, 'note': note,
        'versions': note.versions.all()[:20],
        'settings': DarasaSettings.for_school(request.darasa_school)})


def _save_note_form(request, unit=None, note=None):
    settings = DarasaSettings.for_school(request.darasa_school)
    title = (request.POST.get('title') or '').strip()
    body = sanitize_html(request.POST.get('body') or '')
    if not title:
        messages.error(request, 'Title is required.')
        return redirect(request.path)
    action = request.POST.get('action', 'draft')
    publish_at = _parse_dt(request.POST.get('publish_at'))

    if note is None:
        item = Item.objects.create(
            school=unit.school, unit=unit, kind=Item.Kind.NOTE, title=title,
            position=unit.items.count() + 1)
        note = Note.objects.create(school=unit.school, item=item, body=body)
        snapshot_version(note, editor=request.user)
    else:
        item = note.item
        item.title = title
        item.save(update_fields=['title'])
        note.body = body  # save_note_edit records the old version
        save_note_edit(
            note, body,
            what_changed=(request.POST.get('what_changed') or '').strip(),
            minor=request.POST.get('minor') == 'on',
            editor=request.user)

    for f in request.FILES.getlist('files'):
        if not _upload_ok(request, f, settings.notes_file_limit_mb):
            continue
        NoteFile.objects.create(
            school=note.school, note=note, file=f, title=f.name,
            allow_download=None)

    note.allow_download = request.POST.get('allow_download') == 'on'
    note.requires_approval = request.POST.get('requires_approval') == 'on'
    note.save(update_fields=['allow_download', 'requires_approval',
                             'updated_at'])

    if action == 'publish':
        result = publish_note(note, actor=request.user, publish_at=publish_at)
        if result == 'pending':
            messages.info(request, 'Sent for approval — learners see it once approved.')
        elif note.status == Note.Status.SCHEDULED:
            messages.success(request, f'Scheduled for {publish_at:%d %b %H:%M}.')
        else:
            messages.success(request, 'Published — learners can see it now.')
    else:
        messages.success(request, 'Saved as draft.')
    return redirect('darasa:space_manage', pk=note.item.unit.space_id)


@require_POST
@staff_required
def note_publish(request, pk):
    note = _note_or_404(request, pk)
    if not _require_manage(request, note.item.unit.space):
        return redirect('darasa:spaces')
    result = publish_note(
        note, actor=request.user,
        publish_at=_parse_dt(request.POST.get('publish_at')))
    messages.success(
        request,
        'Sent for approval.' if result == 'pending' else 'Published.')
    return redirect('darasa:space_manage', pk=note.item.unit.space_id)


@staff_required
def note_approve(request, pk):
    """Approval step (VC-33) — admins and space managers approve."""
    note = _note_or_404(request, pk)
    if not _require_manage(request, note.item.unit.space):
        return redirect('darasa:spaces')
    note.approved_by = request.user
    note.approved_at = timezone.now()
    note.requires_approval = False
    note.save(update_fields=['approved_by', 'approved_at',
                             'requires_approval'])
    publish_note(note, actor=request.user, publish_at=note.publish_at)
    messages.success(request, 'Approved and published.')
    return redirect('darasa:space_manage', pk=note.item.unit.space_id)


@staff_required
def note_versions(request, pk):
    note = _note_or_404(request, pk)
    if not _require_manage(request, note.item.unit.space):
        return redirect('darasa:spaces')
    return render(request, 'darasa/staff/note_versions.html', {
        'note': note, 'versions': note.versions.all(),
        'view': note.versions.filter(
            pk=request.GET.get('v')).first() if request.GET.get('v') else None})


@require_POST
@admin_required
def note_restore(request, pk, v):
    """Admin restores an old version (VC-28)."""
    note = _note_or_404(request, pk)
    version = get_object_or_404(note.versions, version_no=v)
    save_note_edit(note, version.body,
                   what_changed=f'Restored version {v}',
                   editor=request.user)
    messages.success(request, f'Restored to version {v}.')
    return redirect('darasa:note_versions', pk=pk)


@staff_required
def note_readers(request, pk):
    """Who opened / has not opened this note (VC-30)."""
    note = _note_or_404(request, pk)
    space = note.item.unit.space
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    views = {v.student_id: v for v in note.views.select_related('student')}
    students = list(space.students().order_by('last_name', 'first_name'))
    opened = [views[s.pk] for s in students if s.pk in views]
    not_opened = [s for s in students if s.pk not in views]
    return render(request, 'darasa/staff/note_readers.html', {
        'note': note, 'opened': opened, 'not_opened': not_opened,
        'space': space})


@require_POST
@staff_required
def note_file_delete(request, pk, fid):
    note = _note_or_404(request, pk)
    if _require_manage(request, note.item.unit.space):
        note.files.filter(pk=fid).delete()
        messages.success(request, 'File removed.')
    return redirect('darasa:note_edit', pk=pk)


# ---------------------------------------------------------------------------
# Assignments (VC-13, VC-34 … VC-41)
# ---------------------------------------------------------------------------
@staff_required
def assignment_new(request):
    unit = _unit_or_404(request, request.GET.get('unit'))
    if not _require_manage(request, unit.space):
        return redirect('darasa:spaces')
    if request.method == 'POST':
        return _save_assignment_form(request, unit=unit)
    return render(request, 'darasa/staff/assignment_form.html', {
        'unit': unit, 'a': None,
        'atype_choices': Assignment.Kind.choices,
        'late_choices': Assignment.LateRule.choices,
        'report_assessments': _report_assessments(request.darasa_school),
        'exam_links': _exam_links_for(request.darasa_school, unit.space.stream)})


@staff_required
def assignment_edit(request, pk):
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    if request.method == 'POST':
        return _save_assignment_form(request, assignment=a)
    return render(request, 'darasa/staff/assignment_form.html', {
        'unit': a.item.unit, 'a': a,
        'atype_choices': Assignment.Kind.choices,
        'late_choices': Assignment.LateRule.choices,
        'report_assessments': _report_assessments(request.darasa_school),
        'exam_links': _exam_links_for(
            request.darasa_school, a.item.unit.space.stream)})


def _report_assessments(school):
    from portal.models import Assessment as ReportCardAssessment
    return ReportCardAssessment.objects.filter(
        school=school, is_active=True).order_by('-created_at')


def _exam_links_for(school, stream):
    try:
        from assessments.models import ExamLink
        return ExamLink.objects.filter(
            school=school, assignments__stream=stream).distinct()[:50]
    except Exception:
        return []


def _rubric_from_post(request):
    """Read rubric rows posted as rubric_name[]/rubric_max[]/rubric_levels[]."""
    names = request.POST.getlist('rubric_name')
    maxes = request.POST.getlist('rubric_max')
    levels = request.POST.getlist('rubric_levels')
    rubric = []
    for i, name in enumerate(names):
        name = name.strip()
        if not name:
            continue
        try:
            mx = int(maxes[i])
        except (IndexError, ValueError):
            mx = 0
        lv = [x.strip() for x in (levels[i] if i < len(levels) else '').split(',')
              if x.strip()]
        rubric.append({'name': name, 'max': mx, 'levels': lv})
    return rubric


def _save_assignment_form(request, unit=None, assignment=None):
    a = assignment
    title = (request.POST.get('title') or '').strip()
    due_at = _parse_dt(request.POST.get('due_at'))
    if not title or not due_at:
        messages.error(request, 'Title and due date are required.')
        return redirect(request.path)
    data = {
        'atype': request.POST.get('atype', Assignment.Kind.UPLOAD),
        'instructions': request.POST.get('instructions') or '',
        'opens_at': _parse_dt(request.POST.get('opens_at')),
        'due_at': due_at,
        'cutoff_at': _parse_dt(request.POST.get('cutoff_at')),
        'late_rule': request.POST.get('late_rule', Assignment.LateRule.PENALTY),
        'penalty_pct': int(request.POST.get('penalty_pct') or 10),
        'penalty_max_days': int(request.POST.get('penalty_max_days') or 3),
        'resubmit_until': _parse_dt(request.POST.get('resubmit_until')),
        'max_score': int(request.POST.get('max_score') or 100),
        'counts_to_report': request.POST.get('counts_to_report') == 'on',
        'weight_pct': int(request.POST.get('weight_pct') or 0),
        'rubric': _rubric_from_post(request),
        'anonymous_marking': request.POST.get('anonymous_marking') == 'on',
        'report_assessment_id': request.POST.get('report_assessment') or None,
        'exam_link_id': request.POST.get('exam_link') or None,
        'release_mode': request.POST.get('release_mode', 'MANUAL'),
        'release_at': _parse_dt(request.POST.get('release_at')),
    }
    school = request.darasa_school
    if a is None:
        item = Item.objects.create(
            school=school, unit=unit, kind=Item.Kind.ASSIGNMENT, title=title,
            position=unit.items.count() + 1)
        Assignment.objects.create(school=school, item=item, **data)
    else:
        a.item.title = title
        a.item.save(update_fields=['title'])
        for k, v in data.items():
            setattr(a, k, v)
        a.save()
    if request.POST.get('publish') == '1' or a is not None:
        target = a or Assignment.objects.get(item__unit=unit, item__title=title)
        if target.status == 'DRAFT' or request.POST.get('publish') == '1':
            target.status = 'PUBLISHED'
            target.save(update_fields=['status'])
    messages.success(request, 'Assignment saved.')
    space_id = (unit or a.item.unit).space_id
    return redirect('darasa:space_manage', pk=space_id)


@staff_required
def assignment_marking(request, pk):
    """Marking list — submitted latest attempts plus missing learners."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    subs = submissions_for_marking(a)
    missing = missing_students(a)
    pending_ext = a.extension_requests.filter(
        status=ExtensionRequest.Status.PENDING).select_related('student')
    if a.anonymous_marking:
        for i, s in enumerate(subs, 1):
            s.display_name = f'Candidate {i}'
    return render(request, 'darasa/staff/marking.html', {
        'a': a, 'subs': subs, 'missing': missing,
        'pending_ext': pending_ext,
        'report_assessments': _report_assessments(request.darasa_school),
        'released': a.submissions.filter(released_at__isnull=False).count(),
    })


@staff_required
def submission_mark(request, pk, sid):
    """Mark one submission — score or rubric rows + comment (VC-38)."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    sub = get_object_or_404(a.submissions, pk=sid)
    if request.method == 'POST':
        if a.rubric:
            scores = {}
            total = 0
            for crit in a.rubric:
                try:
                    pts = min(float(request.POST.get(
                        f'rubric_{crit["name"]}') or 0), crit.get('max', 0))
                except ValueError:
                    pts = 0
                scores[crit['name']] = pts
                total += pts
            sub.rubric_scores = scores
            sub.score = total
        else:
            try:
                sub.score = min(float(request.POST.get('score') or 0),
                                a.max_score)
            except ValueError:
                sub.score = None
        sub.comment = request.POST.get('comment') or ''
        sub.marked_by = request.user
        sub.status = Submission.Status.MARKED
        sub.save()
        messages.success(request, 'Marked.')
        nxt = request.POST.get('next')
        if nxt:
            return redirect('darasa:submission_mark', pk=a.pk, sid=nxt)
        return redirect('darasa:assignment_marking', pk=a.pk)
    others = submissions_for_marking(a)
    idx = next((i for i, s in enumerate(others) if s.pk == sub.pk), 0)
    nxt = others[idx + 1] if idx + 1 < len(others) else None
    return render(request, 'darasa/staff/mark_one.html', {
        'a': a, 'sub': sub, 'next': nxt,
        'files': sub.files.all(), 'anonymous': a.anonymous_marking,
        'display': f'Candidate {idx + 1}' if a.anonymous_marking else str(sub.student),
        'attempts': a.submissions.filter(student=sub.student)})


@require_POST
@staff_required
def submission_release(request, pk, sid):
    """Release one marked submission to the learner + parents (VC-39)."""
    a = _assignment_or_404(request, pk)
    if _require_manage(request, a.item.unit.space):
        sub = get_object_or_404(a.submissions, pk=sid)
        _release_submission(request, sub)
        messages.success(request, 'Marks released to the learner.')
    return redirect('darasa:assignment_marking', pk=pk)


def _release_submission(request, sub):
    sub.released_at = timezone.now()
    sub.status = (Submission.Status.RETURNED if sub.status ==
                  Submission.Status.MARKED else sub.status)
    sub.save(update_fields=['released_at', 'status'])
    # Parent copy — marks and status (VC-39)
    parents = User.objects.filter(
        school=sub.school, role=User.Role.PARENT,
        children_links__student=sub.student,
        children_links__is_verified=True)
    notify(sub.school, parents,
           title=f'Marks released: {sub.assignment.item.title}',
           body=f'{sub.student.first_name} — {sub.assignment.item.unit.space.subject.name}',
           kind=Notification.Kind.ASSESSMENT,
           link=f'/darasa/parent/child/{sub.student_id}/',
           dedupe_key=f'darasa-mark-{sub.pk}')


@require_POST
@staff_required
def assignment_release_all(request, pk):
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    marked = a.submissions.filter(
        status__in=[Submission.Status.MARKED, Submission.Status.RETURNED],
        released_at__isnull=True)
    for sub in marked:
        _release_submission(request, sub)
    messages.success(request, f'Released {marked.count()} marks.')
    return redirect('darasa:assignment_marking', pk=pk)


@require_POST
@staff_required
def assignment_remind(request, pk):
    """Remind all learners who have not submitted (VC-41)."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    space = a.item.unit.space
    n = 0
    for student in missing_students(a):
        thread, _ = MessageThread.objects.get_or_create(
            school=space.school, space=space, student=student)
        Message.objects.create(
            school=space.school, thread=thread, user=request.user,
            body=(f'Reminder: “{a.item.title}” is due '
                  f'{a.effective_due(student):%a %d %b %H:%M}. '
                  'Please submit your work.'))
        n += 1
    messages.success(request, f'Reminded {n} learner(s) who have not submitted.')
    return redirect('darasa:assignment_marking', pk=pk)


@staff_required
def assignment_export(request, pk):
    """Export marks to Excel (VC-41)."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    wb = Workbook()
    ws = wb.active
    ws.title = 'Marks'
    ws.append(['Admission No', 'Name', 'Attempt', 'Status', 'Late (min)',
               'Score', 'Adjusted', 'Released'])
    for s in submissions_for_marking(a):
        ws.append([
            s.student.admission_number,
            f'{s.student.first_name} {s.student.last_name}',
            s.attempt_no, s.get_status_display(), s.late_minutes,
            float(s.score) if s.score is not None else '',
            s.adjusted_score() if s.score is not None else '',
            'Yes' if s.released_at else 'No'])
    for s in missing_students(a):
        ws.append([s.admission_number, f'{s.first_name} {s.last_name}',
                   '', 'Missing', '', '', '', ''])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = (
        f'attachment; filename="{a.item.title[:40]}-marks.xlsx"')
    return resp


@staff_required
def assignment_download_all(request, pk):
    """Download all latest submissions as a ZIP (VC-41)."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for s in submissions_for_marking(a):
            for f in s.files.all():
                try:
                    z.writestr(
                        f'{s.student.admission_number}_{s.student.last_name}/'
                        f'a{s.attempt_no}_{f.filename()}',
                        f.file.read())
                except (OSError, ValueError):
                    continue
            if s.text_answer:
                z.writestr(
                    f'{s.student.admission_number}_{s.student.last_name}/'
                    f'answer_a{s.attempt_no}.txt', s.text_answer)
    buf.seek(0)
    resp = HttpResponse(buf.read(), content_type='application/zip')
    resp['Content-Disposition'] = (
        f'attachment; filename="{a.item.title[:40]}-submissions.zip"')
    return resp


@require_POST
@staff_required
def assignment_push_marks(request, pk):
    """Push released marks into the school markbook (VC-40)."""
    from portal.models import Assessment as ReportCardAssessment
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    target = a.report_assessment
    if request.POST.get('report_assessment'):
        target = get_object_or_404(
            ReportCardAssessment, pk=request.POST['report_assessment'],
            school=a.school)
    if target is None:
        messages.error(request, 'Choose the report-card assessment to push into.')
        return redirect('darasa:assignment_marking', pk=pk)
    subject = a.item.unit.space.subject
    created = updated = 0
    for s in a.submissions.filter(released_at__isnull=False):
        score = s.adjusted_score()
        if score is None:
            continue
        mark, made = Mark.objects.get_or_create(
            school=a.school, student=s.student,
            assessment=target, subject=subject,
            defaults={'max_score': a.max_score, 'score': score})
        if made:
            created += 1
        elif mark.score != score:
            mark.score = score
            mark.max_score = a.max_score
            mark.save()
            updated += 1
    log_activity(
        request,
        f'Pushed Darasa marks for "{a.item.title}" into "{target.name}"',
        details=f'{created} created, {updated} updated', category='UPDATE')
    messages.success(
        request, f'Pushed {created + updated} marks into “{target.name}” '
                 f'({created} new, {updated} updated).')
    return redirect('darasa:assignment_marking', pk=pk)


@staff_required
def extension_decide(request, pk, eid):
    """Approve or decline an extension (VC-37)."""
    a = _assignment_or_404(request, pk)
    if not _require_manage(request, a.item.unit.space):
        return redirect('darasa:spaces')
    ext = get_object_or_404(a.extension_requests, pk=eid,
                            status=ExtensionRequest.Status.PENDING)
    if request.method == 'POST':
        action = request.POST.get('action')
        ext.decided_by = request.user
        ext.decided_at = timezone.now()
        if action == 'approve':
            ext.status = ExtensionRequest.Status.APPROVED
            ext.new_due_at = _parse_dt(request.POST.get('new_due_at')) or a.due_at
        else:
            ext.status = ExtensionRequest.Status.DECLINED
        ext.save()
        messages.success(request, f'Extension {ext.get_status_display().lower()}.')
    return redirect('darasa:assignment_marking', pk=pk)


# ---------------------------------------------------------------------------
# Polls (unit activity — the async version of the in-room poll)
# ---------------------------------------------------------------------------
@require_POST
@staff_required
def poll_new(request):
    unit = _unit_or_404(request, request.POST.get('unit'))
    if not _require_manage(request, unit.space):
        return redirect('darasa:spaces')
    question = (request.POST.get('question') or '').strip()
    options = [o.strip() for o in request.POST.getlist('option') if o.strip()]
    if not question or len(options) < 2:
        messages.error(request, 'A poll needs a question and at least two options.')
        return redirect('darasa:space_manage', pk=unit.space_id)
    item = Item.objects.create(
        school=unit.school, unit=unit, kind=Item.Kind.POLL, title=question,
        position=unit.items.count() + 1)
    Poll.objects.create(school=unit.school, item=item, question=question,
                        options=options,
                        closes_at=_parse_dt(request.POST.get('closes_at')))
    messages.success(request, 'Poll added to the unit.')
    return redirect('darasa:space_manage', pk=unit.space_id)


@staff_required
def poll_results(request, pk):
    poll = get_object_or_404(Poll.objects.select_related('item__unit__space'),
                             pk=pk, school=request.darasa_school)
    if not _require_manage(request, poll.item.unit.space):
        return redirect('darasa:spaces')
    tally = [0] * len(poll.options)
    for v in poll.votes.all():
        if v.option_index < len(tally):
            tally[v.option_index] += 1
    return render(request, 'darasa/staff/poll_results.html', {
        'poll': poll, 'tally': tally,
        'total': poll.votes.count(), 'space': poll.item.unit.space})


# ---------------------------------------------------------------------------
# Forum moderation (Ask Mwalimu — VC-42)
# ---------------------------------------------------------------------------
@staff_required
def forum_thread(request, pk):
    thread = get_object_or_404(
        ForumThread.objects.select_related('space', 'space__subject'),
        pk=pk, school=request.darasa_school)
    manage = can_manage_space(request.user, _teacher(request), thread.space)
    if request.method == 'POST':
        body = (request.POST.get('body') or '').strip()
        if body and not thread.closed:
            ForumPost.objects.create(
                school=thread.school, thread=thread, user=request.user,
                body=body)
        return redirect('darasa:forum_thread', pk=pk)
    return render(request, 'darasa/staff/forum_thread.html', {
        'thread': thread, 'posts': thread.posts.select_related('user'),
        'manage': manage})


@require_POST
@staff_required
def forum_action(request, pk):
    thread = get_object_or_404(ForumThread, pk=pk, school=request.darasa_school)
    if not can_manage_space(request.user, _teacher(request), thread.space):
        messages.error(request, 'Only the space teacher can moderate.')
        return redirect('darasa:forum_thread', pk=pk)
    action = request.POST.get('action')
    if action == 'pin':
        thread.pinned = not thread.pinned
        thread.save(update_fields=['pinned'])
    elif action == 'close':
        thread.closed = not thread.closed
        thread.save(update_fields=['closed'])
    elif action == 'best' and request.POST.get('post'):
        thread.posts.update(best_answer=False)
        thread.posts.filter(pk=request.POST['post']).update(best_answer=True)
    elif action == 'delete':
        thread.delete()
        return redirect('darasa:space_manage', pk=thread.space_id)
    elif action == 'delete_post' and request.POST.get('post'):
        thread.posts.filter(pk=request.POST['post']).delete()
    return redirect('darasa:forum_thread', pk=pk)


# ---------------------------------------------------------------------------
# Notices (Notice Board — VC-42)
# ---------------------------------------------------------------------------
@require_POST
@staff_required
def notice_new(request, pk):
    space = _space_or_404(request, pk)
    if not _require_manage(request, space):
        return redirect('darasa:spaces')
    title = (request.POST.get('title') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if title:
        Notice.objects.create(
            school=space.school, space=space, title=title, body=body,
            posted_by=request.user)
        messages.success(request, 'Notice posted to the class.')
    return redirect('darasa:space_manage', pk=pk)


@require_POST
@staff_required
def notice_delete(request, pk):
    notice = get_object_or_404(Notice.objects.select_related('space'),
                               pk=pk, school=request.darasa_school)
    if _require_manage(request, notice.space):
        notice.delete()
        messages.success(request, 'Notice removed.')
    return redirect('darasa:space_manage', pk=notice.space_id)


# ---------------------------------------------------------------------------
# Teacher ↔ student messages (VC-42)
# ---------------------------------------------------------------------------
@staff_required
def message_inbox(request):
    """Teacher inbox — one thread per learner per taught space."""
    teacher = _teacher(request)
    threads = (MessageThread.objects
               .filter(school=request.darasa_school)
               .select_related('space', 'space__subject', 'student')
               .annotate(n=Count('messages')))
    if not _is_admin(request) and teacher:
        taught = set(SubjectAssignment.objects.filter(
            school=request.darasa_school, teacher=teacher,
        ).values_list('stream_id', 'subject_id'))
        owned = set(SubjectSpace.objects.filter(
            school=request.darasa_school, owner=teacher,
        ).values_list('pk', flat=True))
        threads = [t for t in threads
                   if t.space_id in owned
                   or (t.space.stream_id, t.space.subject_id) in taught]
    return render(request, 'darasa/staff/messages.html', {'threads': threads})


@staff_required
def message_thread(request, pk):
    thread = get_object_or_404(
        MessageThread.objects.select_related('space', 'student'),
        pk=pk, school=request.darasa_school)
    if not can_manage_space(request.user, _teacher(request), thread.space):
        messages.error(request, 'Not your class.')
        return redirect('darasa:messages')
    if request.method == 'POST':
        body = (request.POST.get('body') or '').strip()
        if body:
            Message.objects.create(
                school=thread.school, thread=thread,
                user=request.user, body=body)
        return redirect('darasa:message_thread', pk=pk)
    thread.messages.filter(student__isnull=False).update(
        read_at=timezone.now())
    return render(request, 'darasa/staff/message_thread.html', {
        'thread': thread, 'msgs': thread.messages.select_related('user')})


# ---------------------------------------------------------------------------
# Session → Subject Space linking
# ---------------------------------------------------------------------------
@require_POST
@staff_required
def session_link_space(request, pk):
    """Attach a session to a Subject Space so it shows inside the unit."""
    session = get_object_or_404(VcSession, pk=pk,
                                school=request.darasa_school)
    space = _space_or_404(request, request.POST.get('space'))
    unit = _unit_or_404(request, request.POST.get('unit'))
    if not _require_manage(request, space) or unit.space_id != space.pk:
        return redirect('darasa:session_detail', pk=pk)
    session.space = space
    session.save(update_fields=['space'])
    Item.objects.get_or_create(
        school=space.school, unit=unit, kind=Item.Kind.SESSION,
        ref_id=session.pk,
        defaults={'title': f'Live class · {session.title}'})
    messages.success(request, 'Session linked into the Subject Space.')
    return redirect('darasa:session_detail', pk=pk)
