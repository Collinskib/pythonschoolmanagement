from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.db.models import Count

from portal.models import Student, TeacherProfile, Subject, GradeDefinition, User
from darasa.models import Assignment, Note, SubjectSpace

NAV = [
    ('learning:dashboard', 'Dashboard', 'dashboard'),
    ('learning:learn', 'Learn', 'learn'),
    ('learning:assignments', 'Assignments', 'assignments'),
    ('learning:notes', 'Notes', 'notes'),
    ('learning:academy', 'Mwalimu Ease Academy', 'academy'),
    ('learning:examinations', 'Examinations', 'examinations'),
    ('learning:my_school', 'My School', 'my_school'),
    ('learning:saved', 'Saved Items', 'saved'),
]

def base_context(request, active):
    return {'nav': NAV, 'active': active, 'curriculum': request.GET.get('curriculum', 'CBC')}

@login_required
def dashboard(request):
    school = request.user.school
    ctx = base_context(request, 'dashboard')
    ctx.update({
        'student_count': Student.objects.filter(school=school, is_alumni=False, is_removed=False).count(),
        'teacher_count': TeacherProfile.objects.filter(school=school).count(),
        'subject_count': Subject.objects.filter(school=school, is_active=True).count(),
        'space_count': SubjectSpace.objects.filter(school=school).count() if school else 0,
        'recent_assignments': Assignment.objects.filter(school=school).select_related('item', 'item__unit__space__subject').order_by('-id')[:5] if school else [],
    })
    return render(request, 'learning/dashboard.html', ctx)

@login_required
def learn(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).order_by('sequence') if school else []
    subjects = Subject.objects.none()
    grade_list = list(grades)
    if school and grade_list:
        # Subject Setup is the source of truth. The grade→subject map applies
        # the same category/pathway/legacy rules used by marks and reporting,
        # so unselected or unrelated active subjects do not appear here.
        from portal.views import _grade_subject_map
        subject_map = _grade_subject_map(school)
        subject_ids = set()
        for grade in grade_list:
            subject_ids.update(subject_map.get(grade.id, []))
        subjects = Subject.objects.filter(
            school=school, is_active=True, id__in=subject_ids,
        ).order_by('name')
    ctx = base_context(request, 'learn')
    ctx.update({'subjects': subjects, 'grades': grades})
    return render(request, 'learning/learn.html', ctx)

@login_required
def assignments(request):
    ctx = base_context(request, 'assignments')
    ctx['assignments'] = Assignment.objects.filter(school=request.user.school).select_related('item', 'item__unit__space__subject', 'item__unit__space__stream').order_by('-id')[:100]
    return render(request, 'learning/assignments.html', ctx)

@login_required
def notes(request):
    ctx = base_context(request, 'notes')
    q = (request.GET.get('q') or '').strip()
    notes = Note.objects.filter(school=request.user.school).select_related('item', 'item__unit__space__subject').order_by('-updated_at')
    if q:
        notes = notes.filter(item__title__icontains=q)
    ctx.update({'notes': notes[:100], 'q': q})
    return render(request, 'learning/notes.html', ctx)

@login_required
def academy(request):
    ctx = base_context(request, 'academy')
    ctx['courses'] = [
        ('Getting started with digital learning', 'Set up classes, notes and learner workflows.', 100),
        ('Assessment practice for CBC', 'Create, issue and mark classroom assessments.', 65),
        ('School operations essentials', 'Use registers, communication and reports confidently.', 40),
    ]
    return render(request, 'learning/academy.html', ctx)

@login_required
def examinations(request):
    ctx = base_context(request, 'examinations')
    try:
        from assessments.models import AssessmentPaper
        ctx['papers'] = AssessmentPaper.objects.filter(school=request.user.school).order_by('-created_at')[:30]
    except Exception:
        ctx['papers'] = []
    return render(request, 'learning/examinations.html', ctx)

@login_required
def my_school(request):
    school = request.user.school
    ctx = base_context(request, 'my_school')
    ctx.update({
        'student_count': Student.objects.filter(school=school, is_alumni=False, is_removed=False).count(),
        'teacher_count': TeacherProfile.objects.filter(school=school).count(),
        'grade_count': GradeDefinition.objects.filter(school=school).count(),
        'parent_count': User.objects.filter(school=school, role=User.Role.PARENT).count(),
        'teachers': TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')[:100],
    })
    return render(request, 'learning/my_school.html', ctx)

@login_required
def saved(request):
    ctx = base_context(request, 'saved')
    ctx['bookmarks'] = []  # Learner bookmarks are private to learner accounts.
    return render(request, 'learning/saved.html', ctx)
