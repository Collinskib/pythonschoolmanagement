from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from collections import Counter
import random
import string

from .models import Attendance, Grade, GradeDefinition, School, Stream, Student, TeacherProfile, User
from .views import (
    CustomLoginView, CustomLogoutView, dashboard_view, dashboard_section_view,
    setup_school_modal_view, setup_school_view, setup_teacher_profile_view,
    add_student_modal_view, add_student_view, add_teacher_modal_view, add_teacher_view,
    edit_teacher_view, update_teacher_view,
    grade_cell_view, grade_edit_view, update_grade,
    manage_grades_modal_view, add_grade_definition_view, delete_grade_definition_view,
    add_stream_view, delete_stream_view, get_streams_by_grade,
    grade_streams_modal, add_grade_stream, remove_grade_stream, update_stream_mode,
    sync_streams_to_all_grades, download_student_template, bulk_upload_students,
    grade_count_fragment, configure_school_structure,
)


# ── Auth Views ────────────────────────────────────────────────────────────────

class CustomLoginView(LoginView):
    template_name = 'portal/login.html'
    redirect_authenticated_user = True
    next_page = 'portal:dashboard'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = 'Login — School Management System'
        return context


class CustomLogoutView(LogoutView):
    next_page = 'portal:login'


# ── Dashboard ─────────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def dashboard_view(request):
    user = request.user

    # Determine if user has a school
    school = user.school
    if not school:
        try:
            school = user.owned_school
        except School.DoesNotExist:
            school = None

    if not school:
        return render(request, 'portal/dashboards/dashboard_admin.html', {
            'user': user,
            'school': None,
            'show_modal': False,
            'modal_content': None,
        })

    # Onboarding: has school but admin has no teacher profile
    if user.role == user.Role.ADMIN and not hasattr(user, 'teacher_profile'):
        return render(request, 'portal/dashboards/dashboard_admin.html', {
            'user': user,
            'school': school,
            'show_modal': True,
            'modal_content': 'teacher_profile',
        })

    context = _build_overview_context(user, school)

    # Add grade breakdown for dashboard
    if school:
        students = Student.objects.filter(school=school)
        class_counts = Counter(s.class_name for s in students if s.class_name)
        grade_breakdown = [{'grade': grade, 'count': count} for grade, count in class_counts.items()]
        context['grade_breakdown'] = grade_breakdown
        # Count grades from GradeDefinition model (as integer for template display)
        context['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
        context['streams_defined'] = Stream.objects.filter(school=school).count()
        context['assessment_types'] = 3  # Default assessment types (Formative, Summative, Mock)
    else:
        context['grade_breakdown'] = []
        context['grades_defined'] = 0
        context['streams_defined'] = 0
        context['assessment_types'] = 0

    if user.role == user.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.STUDENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.PARENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)

    # Admin (default)
    return render(request, 'portal/dashboards/dashboard_admin.html', context)


def _build_overview_context(user, school):
    """Shared context for the dashboard shell."""
    return {
        'user': user,
        'school': school,
        'show_modal': False,
        'student_count': Student.objects.filter(school=school).count() if school else 0,
        'teacher_count': TeacherProfile.objects.filter(school=school).count() if school else 0,
        'grade_count': GradeDefinition.objects.filter(school=school).count() if school else 0,
        'stream_count': Stream.objects.filter(school=school).count() if school else 0,
    }


# ── HTMX Section Loader ───────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def dashboard_section_view(request, section):
    user = request.user
    school = user.school
    if not school:
        try:
            school = user.owned_school
        except School.DoesNotExist:
            school = None

    if not school:
        return redirect('portal:dashboard')

    ctx = {'school': school, 'user': user}

    if section == 'overview':
        ctx.update({
            'student_count': Student.objects.filter(school=school).count(),
            'teacher_count': TeacherProfile.objects.filter(school=school).count(),
            'grade_count': GradeDefinition.objects.filter(school=school).count(),
            'stream_count': Stream.objects.filter(school=school).count(),
        })
        # Add grade breakdown for the partial as well
        students = Student.objects.filter(school=school)
        class_counts = Counter(s.class_name for s in students if s.class_name)
        ctx['grade_breakdown'] = [{'grade': g, 'count': c} for g, c in class_counts.items()]
        ctx['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
        ctx['streams_defined'] = Stream.objects.filter(school=school).count()
        ctx['assessment_types'] = 3
        return render(request, 'portal/partials/overview.html', ctx)

    if section == 'students':
        ctx['students'] = Student.objects.filter(school=school).select_related('user').order_by('-enrolled_at')
        return render(request, 'portal/partials/students.html', ctx)

    if section == 'teachers':
        ctx['teachers'] = TeacherProfile.objects.filter(school=school).select_related('user').order_by('-hired_at')
        return render(request, 'portal/partials/teachers.html', ctx)

    if section == 'grades':
        ctx['grades'] = Grade.objects.filter(school=school).select_related('student__user').order_by('-updated_at')
        return render(request, 'portal/partials/grades.html', ctx)

    if section == 'attendance':
        ctx['attendance_records'] = (
            Attendance.objects.filter(school=school)
            .select_related('student__user')
            .order_by('-date')[:50]
        )
        return render(request, 'portal/partials/attendance.html', ctx)

    # Fallback
    ctx.update({
        'student_count': Student.objects.filter(school=school).count(),
        'teacher_count': TeacherProfile.objects.filter(school=school).count(),
        'grade_count': Grade.objects.filter(school=school).count(),
    })
    return render(request, 'portal/partials/overview.html', ctx)


# ── Onboarding: Setup School ──────────────────────────────────────────────────

@login_required(login_url='portal:login')
def setup_school_modal_view(request):
    """GET: render the setup school modal."""
    return render(request, 'portal/partials/setup_school_modal.html', {
        'errors': [],
        'form_data': {},
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def setup_school_view(request):
    user = request.user

    # Prevent duplicate school creation
    existing_school = user.school
    if not existing_school:
        try:
            existing_school = user.owned_school
        except School.DoesNotExist:
            existing_school = None
    if existing_school:
        return redirect('portal:dashboard')

    form_data = {
        'name': request.POST.get('name', '').strip(),
        'code': request.POST.get('code', '').strip().upper(),
        'phone': request.POST.get('phone', '').strip(),
        'email': request.POST.get('email', '').strip(),
        'address': request.POST.get('address', '').strip(),
    }

    errors = []
    if not form_data['name']:
        errors.append('School name is required.')
    if not form_data['code']:
        errors.append('School code is required.')
    elif School.objects.filter(code=form_data['code']).exists():
        errors.append('This school code is already taken. Please choose another or generate a new one.')

    if errors:
        return render(request, 'portal/partials/setup_school_modal.html', {
            'errors': errors,
            'form_data': form_data,
        })

    school = School.objects.create(
        admin_user=user,
        name=form_data['name'],
        code=form_data['code'],
        phone=form_data['phone'],
        email=form_data['email'],
        address=form_data['address'],
        logo=request.FILES.get('logo'),
    )
    user.school = school
    user.save()

    return render(request, 'portal/partials/teacher_profile_modal.html', {
        'user': user,
        'school': school,
        'errors': [],
        'form_data': {},
    })


# ── Onboarding: Teacher Profile ───────────────────────────────────────────────

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def setup_teacher_profile_view(request):
    user = request.user
    school = _get_user_school(user)

    if not school or hasattr(user, 'teacher_profile'):
        return redirect('portal:dashboard')

    form_data = {
        'first_name': request.POST.get('first_name', '').strip(),
        'last_name': request.POST.get('last_name', '').strip(),
        'username': request.POST.get('username', '').strip(),
        'password': request.POST.get('password', '').strip(),
        'subject': request.POST.get('subject', '').strip(),
        'tsc_number': request.POST.get('tsc_number', '').strip(),
    }
    errors = []
    if not form_data['first_name']:
        errors.append('First name is required.')
    if not form_data['last_name']:
        errors.append('Last name is required.')
    if form_data['username']:
        if User.objects.filter(username=form_data['username']).exclude(id=user.id).exists():
            errors.append('This username is already taken.')

    if errors:
        return render(request, 'portal/partials/teacher_profile_modal.html', {
            'user': user,
            'school': school,
            'errors': errors,
            'form_data': form_data,
        })

    user.first_name = form_data['first_name']
    user.last_name = form_data['last_name']
    if form_data['username']:
        user.username = form_data['username']
    if form_data['password']:
        user.set_password(form_data['password'])
    user.save()

    TeacherProfile.objects.create(
        user=user,
        school=school,
        subject=form_data['subject'],
        tsc_number=form_data['tsc_number'],
    )

    return render(request, 'portal/partials/dashboard_redirect.html')


# ── Students: Add Modal ───────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def add_student_modal_view(request):
    user = request.user
    school = _get_user_school(user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/add_student_modal.html', {
        'school': school,
        'errors': [],
        'form_data': {},
    })


# ── Grades: Inline Editing ────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def grade_cell_view(request, grade_id):
    school = _get_user_school(request.user)
    grade = get_object_or_404(Grade.objects.select_related('student__user'), id=grade_id, school=school)
    return render(request, 'portal/partials/grade_cell.html', {'grade': grade})


@login_required(login_url='portal:login')
def grade_edit_view(request, grade_id):
    school = _get_user_school(request.user)
    grade = get_object_or_404(Grade.objects.select_related('student__user'), id=grade_id, school=school)
    return render(request, 'portal/partials/grade_edit_cell.html', {'grade': grade})


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_grade(request, grade_id):
    school = _get_user_school(request.user)
    grade = get_object_or_404(Grade.objects.select_related('student__user'), id=grade_id, school=school)

    try:
        marks = int(request.POST.get('marks', grade.marks))
        if not 0 <= marks <= 100:
            raise ValueError
    except (TypeError, ValueError):
        return render(request, 'portal/partials/grade_edit_cell.html', {'grade': grade})

    grade.marks = marks
    grade.save(update_fields=['marks', 'updated_at'])
    return render(request, 'portal/partials/grade_cell.html', {'grade': grade})


# ── Teachers: Add ─────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def add_teacher_modal_view(request):
    user = request.user
    school = _get_user_school(user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/add_teacher_modal.html', {
        'school': school,
        'errors': [],
        'form_data': {},
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_teacher_view(request):
    user = request.user
    school = _get_user_school(user)
    if not school:
        return redirect('portal:dashboard')

    form_data = {
        'username': request.POST.get('username', '').strip(),
        'email': request.POST.get('email', '').strip(),
        'first_name': request.POST.get('first_name', '').strip(),
        'last_name': request.POST.get('last_name', '').strip(),
        'subject': request.POST.get('subject', '').strip(),
    }
    errors = []
    if not form_data['username']:
        errors.append('Username is required.')
    if not form_data['email']:
        errors.append('Email is required.')
    if not form_data['subject']:
        errors.append('Subject is required.')
    if form_data['username'] and User.objects.filter(username=form_data['username']).exists():
        errors.append('That username is already taken.')

    if errors:
        return render(request, 'portal/partials/add_teacher_modal.html', {
            'school': school,
            'errors': errors,
            'form_data': form_data,
        })

    teacher_user = User.objects.create_user(
        username=form_data['username'],
        email=form_data['email'],
        first_name=form_data['first_name'],
        last_name=form_data['last_name'],
        role=User.Role.TEACHER,
        school=school,
    )
    TeacherProfile.objects.create(
        user=teacher_user,
        school=school,
        subject=form_data['subject'],
    )

    return render(request, 'portal/partials/add_teacher_success.html')


# ── School Editing (Admin) ────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def edit_school_modal(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/edit_school_modal.html', {'school': school})


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_school(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    school.name = request.POST.get('name', school.name)
    school.code = request.POST.get('code', school.code)
    school.phone = request.POST.get('phone', school.phone)
    school.email = request.POST.get('email', school.email)
    school.address = request.POST.get('address', school.address)
    school.principal_name = request.POST.get('principal_name', school.principal_name)
    school.principal_title = request.POST.get('principal_title', school.principal_title)
    school.save()

    return render(request, 'portal/partials/school_info_card.html', {'school': school, 'editing': False})


# ── Helper ────────────────────────────────────────────────────────────────────

def _get_user_school(user):
    """Return the school associated with the user, or None."""
    school = user.school
    if not school:
        try:
            school = user.owned_school
        except School.DoesNotExist:
            school = None
    return school


# ── Manage Grades & Streams ────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def manage_grades_modal_view(request):
    """GET: Render the manage grades/streams modal."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    grades = GradeDefinition.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)
    
    return render(request, 'portal/partials/manage_grades_modal.html', {
        'school': school,
        'grades': grades,
        'streams': streams,
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_grade_definition_view(request):
    """POST: Add a new grade definition."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    name = request.POST.get('name', '').strip()
    curriculum = request.POST.get('curriculum', 'CUSTOM').strip()
    
    if not name:
        messages.error(request, 'Grade name is required.')
        return manage_grades_modal_view(request)
    
    # Check for duplicates
    if GradeDefinition.objects.filter(school=school, name=name).exists():
        messages.error(request, f'Grade "{name}" already exists.')
        return manage_grades_modal_view(request)
    
    grade = GradeDefinition.objects.create(
        school=school,
        name=name,
        curriculum=curriculum,
    )
    
    # Return updated grades list fragment
    grades = GradeDefinition.objects.filter(school=school)
    return render(request, 'portal/partials/manage_grades_list.html', {
        'grades': grades,
        'item_type': 'grade',
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def delete_grade_definition_view(request, grade_id):
    """POST: Delete a grade definition."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    grade.delete()
    
    # Return updated grades list fragment
    grades = GradeDefinition.objects.filter(school=school)
    return render(request, 'portal/partials/manage_grades_list.html', {
        'grades': grades,
        'item_type': 'grade',
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_stream_view(request):
    """POST: Add a new stream."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    name = request.POST.get('name', '').strip()
    
    if not name:
        messages.error(request, 'Stream name is required.')
        return manage_grades_modal_view(request)
    
    # Check for duplicates
    if Stream.objects.filter(school=school, name=name).exists():
        messages.error(request, f'Stream "{name}" already exists.')
        return manage_grades_modal_view(request)
    
    stream = Stream.objects.create(school=school, name=name)
    
    # Return updated streams list fragment
    streams = Stream.objects.filter(school=school)
    return render(request, 'portal/partials/manage_streams_list.html', {
        'streams': streams,
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def delete_stream_view(request, stream_id):
    """POST: Delete a stream."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    stream = get_object_or_404(Stream, id=stream_id, school=school)
    stream.delete()
    
    # Return updated streams list fragment
    streams = Stream.objects.filter(school=school)
    return render(request, 'portal/partials/manage_streams_list.html', {
        'streams': streams,
    })

# ── URL Patterns ───────────────────────────────────────────────────────────────

from django.urls import path

app_name = 'portal'

urlpatterns = [
    # Auth
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', CustomLogoutView.as_view(), name='logout'),
    
    # Dashboard
    path('dashboard/', dashboard_view, name='dashboard'),
    path('dashboard/section/<str:section>/', dashboard_section_view, name='dashboard_section'),
    
    # API endpoints
    path('api/streams/', get_streams_by_grade, name='get_streams_by_grade'),
    
    # Onboarding
    path('setup/school/modal/', setup_school_modal_view, name='setup_school_modal'),
    path('setup/school/', setup_school_view, name='setup_school'),
    path('setup/teacher/profile/', setup_teacher_profile_view, name='setup_teacher_profile'),
    
    # Students
    path('students/add/modal/', add_student_modal_view, name='add_student_modal'),
    path('students/add/', add_student_view, name='add_student'),
    path('students/bulk-upload/', bulk_upload_students, name='bulk_upload_students'),
    path('students/download-template/', download_student_template, name='download_student_template'),
    
    # Teachers
    path('teachers/add/modal/', add_teacher_modal_view, name='add_teacher_modal'),
    path('teachers/add/', add_teacher_view, name='add_teacher'),
    path('teachers/<int:teacher_id>/edit/', edit_teacher_view, name='edit_teacher'),
    path('teachers/<int:teacher_id>/update/', update_teacher_view, name='update_teacher'),
    
    # Grades
    path('grades/<int:grade_id>/', grade_cell_view, name='grade_cell'),
    path('grades/<int:grade_id>/edit/', grade_edit_view, name='grade_edit'),
    path('grades/<int:grade_id>/update/', update_grade, name='update_grade'),
    
    # School editing
    path('dashboard/edit-school/modal/', edit_school_modal, name='edit_school_modal'),
    path('dashboard/update-school/', update_school, name='update_school'),
    
    # Manage Grades & Streams
    path('dashboard/manage-grades/modal/', manage_grades_modal_view, name='manage_grades_modal'),
    path('dashboard/manage-grades/add/', add_grade_definition_view, name='add_grade_definition'),
    path('dashboard/manage-grades/<int:grade_id>/delete/', delete_grade_definition_view, name='delete_grade_definition'),
    path('dashboard/grade-count/', grade_count_fragment, name='grade_count_fragment'),
    path('dashboard/manage-streams/add/', add_stream_view, name='add_stream'),
    path('dashboard/manage-streams/<int:stream_id>/delete/', delete_stream_view, name='delete_stream'),
    # Grade Stream Management
    path('grades/<int:grade_id>/streams/modal/', grade_streams_modal, name='grade_streams_modal'),
    path('grades/<int:grade_id>/streams/add/', add_grade_stream, name='add_grade_stream'),
    path('grades/<int:grade_id>/streams/<int:stream_id>/remove/', remove_grade_stream, name='remove_grade_stream'),
    path('school/stream-mode/update/', update_stream_mode, name='update_stream_mode'),
    path('school/streams/sync/', sync_streams_to_all_grades, name='sync_streams_to_all_grades'),
    # School Structure Configuration
    path('school/configure-structure/', configure_school_structure, name='configure_school_structure'),

]