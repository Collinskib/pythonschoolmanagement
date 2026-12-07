"""Darasa permission layer — the blueprint §2 permission matrix.

Actor kinds: ADMIN, TEACHER, STUDENT (PIN learner session, not a User),
PARENT (User role PARENT via ParentStudentLink), SECRETARY (SupportStaff
ops role, view-only). Bursar, Librarian, Nurse, Storekeeper, Farm manager
and Security officer get NO access — the module is hidden for them.
"""
from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect
from django.utils import timezone

from assessments.exam_views import SESSION_SCHOOL, SESSION_STUDENT
from portal.models import (
    OpsRole, ParentStudentLink, Student, SubjectAssignment,
    TeacherProfile, User,
)
from staffops.permissions import ops_role

from .models import DarasaSettings


# ---------------------------------------------------------------------------
# Actors
# ---------------------------------------------------------------------------
def learner(request):
    """PIN-signed-in learner (shared with the assessment/student portal)."""
    sid = request.session.get(SESSION_STUDENT)
    if not sid:
        return None
    return (Student.objects
            .filter(pk=sid, school_id=request.session.get(SESSION_SCHOOL),
                    is_alumni=False, is_removed=False)
            .select_related('school', 'grade', 'stream').first())


def actor_kind(request):
    """'ADMIN' | 'TEACHER' | 'STUDENT' | 'PARENT' | 'SECRETARY' | None."""
    if learner(request):
        return 'STUDENT'
    user = request.user
    if not getattr(user, 'is_authenticated', False):
        return None
    if user.role == User.Role.ADMIN:
        return 'ADMIN'
    if user.role == User.Role.TEACHER:
        return 'TEACHER'
    if user.role == User.Role.PARENT:
        return 'PARENT'
    if user.role == User.Role.SUPPORT_STAFF and ops_role(user) == OpsRole.SECRETARY:
        return 'SECRETARY'
    return None


def actor_school(request):
    kind = actor_kind(request)
    if kind == 'STUDENT':
        l = learner(request)
        return l.school if l else None
    return getattr(request.user, 'school', None)


# ---------------------------------------------------------------------------
# Module availability (VC-01, VC-23 — availability follows subscription)
# ---------------------------------------------------------------------------
def settings_for(school):
    return DarasaSettings.for_school(school)


def module_available(school):
    """Module usable: enabled by the admin AND the school subscription is live."""
    if school is None:
        return False
    settings = settings_for(school)
    return settings.enabled and bool(school.is_paid)


def module_denied_response(request, school):
    """Friendly 'not allowed / not available' screen instead of a blank 403."""
    from django.shortcuts import render
    settings = settings_for(school) if school else None
    reason = ('Virtual Class is not part of this school\'s current plan.'
              if school and settings and settings.enabled and not school.is_paid
              else 'Mwalimu Darasa is switched off for this school.')
    return render(request, 'darasa/unavailable.html', {
        'reason': reason, 'actor_kind': actor_kind(request)}, status=403)


# ---------------------------------------------------------------------------
# View guards
# ---------------------------------------------------------------------------
def darasa_required(*kinds):
    """Guard a view: actor must be one of ``kinds`` and the module available.

    Learner-only kinds use the PIN session; the rest use Django auth.
    Sets ``request.darasa_kind`` and ``request.darasa_school``.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            kind = actor_kind(request)
            if kind is None or kind not in kinds:
                if kind == 'STUDENT' and 'STUDENT' in kinds:
                    pass  # unreachable, kind matched above
                elif kind is None:
                    return redirect(
                        'portal:student_signin' if 'STUDENT' in kinds and not
                        getattr(request.user, 'is_authenticated', False)
                        else 'portal:login')
                messages.error(request, 'This page is only for ' +
                               ' / '.join(k.lower() for k in kinds) + '.')
                return redirect('darasa:home')
            school = actor_school(request)
            if not module_available(school):
                return module_denied_response(request, school)
            request.darasa_kind = kind
            request.darasa_school = school
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def learner_required(view_func):
    return darasa_required('STUDENT')(view_func)


def staff_required(view_func):
    """ADMIN or TEACHER."""
    return darasa_required('ADMIN', 'TEACHER')(view_func)


def admin_required(view_func):
    return darasa_required('ADMIN')(view_func)


def teacher_or_admin(teacher_profile, user):
    return user.role == User.Role.ADMIN or (
        teacher_profile and teacher_profile.user_id == user.id)


# ---------------------------------------------------------------------------
# Scoping helpers
# ---------------------------------------------------------------------------
def teacher_profile(request):
    if request.user.role == User.Role.ADMIN:
        return getattr(request.user, 'teacher_profile', None)
    return getattr(request.user, 'teacher_profile', None)


def teacher_streams(school, teacher, user=None):
    """Streams a teacher may host/manage sessions for: subjects they teach
    there, or the stream they class-teach. Admins see all."""
    from portal.models import StreamDefinition
    qs = StreamDefinition.objects.filter(school=school)
    if user is not None and user.role == User.Role.ADMIN:
        return qs.select_related('grade')
    if teacher is None:
        return qs.none()
    ids = set(SubjectAssignment.objects.filter(
        school=school, teacher=teacher,
    ).values_list('stream_id', flat=True))
    if teacher.is_class_teacher and teacher.assigned_stream_id:
        ids.add(teacher.assigned_stream_id)
    return qs.filter(pk__in=ids).select_related('grade')


def teacher_subjects(school, teacher, stream, user=None):
    """Subjects a teacher may use for sessions/spaces in a stream."""
    from portal.models import Subject
    if user is not None and user.role == User.Role.ADMIN:
        return Subject.objects.filter(
            school=school, is_active=True).order_by('name')
    if teacher is None:
        return Subject.objects.none()
    ids = SubjectAssignment.objects.filter(
        school=school, teacher=teacher, stream=stream,
    ).values_list('subject_id', flat=True)
    return Subject.objects.filter(pk__in=ids, is_active=True).order_by('name')


def can_manage_space(user, teacher, space):
    """Space edit rights: admin, the owner, or a teacher of that
    subject+stream (VC permission matrix — 'Own')."""
    if user.role == User.Role.ADMIN:
        return True
    if teacher is None:
        return False
    if space.owner_id == teacher.pk:
        return True
    return SubjectAssignment.objects.filter(
        school=space.school, teacher=teacher,
        subject=space.subject, stream=space.stream).exists()


def can_host_session(user, teacher, session):
    if user.role == User.Role.ADMIN:
        return True
    if teacher is None:
        return False
    return session.host_id == teacher.pk or session.cohost_id == teacher.pk


def parent_children(request):
    """Students linked to the signed-in parent."""
    if actor_kind(request) != 'PARENT':
        return Student.objects.none()
    return Student.objects.filter(
        parent_links__parent=request.user,
        parent_links__is_verified=True,
        is_alumni=False, is_removed=False,
    ).select_related('grade', 'stream', 'school')


def parent_owns(request, student):
    return ParentStudentLink.objects.filter(
        parent=request.user, student=student, is_verified=True).exists()


def student_spaces(student, term=None):
    """Subject Spaces a learner can see: their stream's spaces plus any
    revision spaces they are enrolled in."""
    from .models import SubjectSpace
    qs = (SubjectSpace.objects
          .filter(school=student.school, status=SubjectSpace.Status.ACTIVE)
          .filter(models_q(student))
          .select_related('subject', 'stream', 'stream__grade', 'term'))
    if term is not None:
        qs = qs.filter(term=term)
    return qs


def models_q(student):
    from django.db.models import Q
    return (Q(stream=student.stream, is_revision=False)
            | Q(is_revision=True, enrolments__student=student))


def active_term(school):
    from portal.models import AcademicTerm
    return AcademicTerm.objects.filter(school=school, is_active=True).first()


def log_access(school, action, *, session=None, user=None, student=None,
               name='', detail=''):
    from .models import VcAccessLog
    VcAccessLog.objects.create(
        school=school, session=session, user=user, student=student,
        name=name, action=action, detail=detail)
