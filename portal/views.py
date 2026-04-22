from multiprocessing import context

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from collections import Counter
from django.db import transaction
import random
import re
import string
import csv
import io
import json

from .models import Attendance, Grade, GradeDefinition, School, Stream, Student, TeacherProfile, User
from django.contrib.auth.models import Group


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


# ── API Endpoints ─────────────────────────────────────────────────────────────

@login_required
def get_streams_by_grade(request):
    """API endpoint to get streams for a given grade ID"""
    grade_id = request.GET.get('grade_id')
    if not grade_id:
        return JsonResponse({'streams': []})
    
    try:
        grade = GradeDefinition.objects.get(id=grade_id)
        streams = Stream.objects.filter(grade=grade).values('id', 'name')
        return JsonResponse({'streams': list(streams)})
    except GradeDefinition.DoesNotExist:
        return JsonResponse({'streams': []})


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
            'student_count': 0,
            'teacher_count': 0,
            'grade_count': 0,
            'stream_count': 0,
            'grade_breakdown': [],
            'grades_defined': 0,
            'streams_defined': 0,
            'assessment_types': 0,
        })

    # Onboarding: has school but admin has no teacher profile
    if user.role == user.Role.ADMIN and not hasattr(user, 'teacher_profile'):
        return render(request, 'portal/dashboards/dashboard_admin.html', {
            'user': user,
            'school': school,
            'show_modal': True,
            'modal_content': 'teacher_profile',
            'student_count': 0,
            'teacher_count': 0,
            'grade_count': 0,
            'stream_count': 0,
            'grade_breakdown': [],
            'grades_defined': 0,
            'streams_defined': 0,
            'assessment_types': 0,
        })

    context = _build_overview_context(user, school)
    # Inside dashboard_view or _build_overview_context
    context['recent_grades'] = Grade.objects.filter(school=school).select_related('student__user').order_by('-updated_at')[:5]

    # Add grade breakdown for dashboard
    students = Student.objects.filter(school=school)
    class_counts = Counter(s.class_name for s in students if s.class_name)
    grade_breakdown = [{'grade': grade, 'count': count} for grade, count in class_counts.items()]
    context['grade_breakdown'] = grade_breakdown
    # Count grades from GradeDefinition model (as integer for template display)
    context['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
    context['streams_defined'] = Stream.objects.filter(school=school).count()
    context['assessment_types'] = 3  # Default assessment types (Formative, Summative, Mock)

    if user.role == user.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.STUDENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.PARENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    

    # Admin (default)
    teacher_count = TeacherProfile.objects.filter(school=school).count() if school else 0
    show_first_teacher_modal = (teacher_count == 0 and user.role == user.Role.ADMIN and school is not None)
    context['show_first_teacher_modal'] = show_first_teacher_modal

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
        return render(request, 'portal/partials/overview.html', ctx)
    # In dashboard_section_view, under section == 'overview'
    if section == 'overview':
        ctx.update({
            'student_count': Student.objects.filter(school=school).count(),
            'teacher_count': TeacherProfile.objects.filter(school=school).count(),
            'grade_count': GradeDefinition.objects.filter(school=school).count(),
            'stream_count': Stream.objects.filter(school=school).count(),
            'total_marks_entered': Grade.objects.filter(school=school).count(),
            'latest_subjects': Grade.objects.filter(school=school).values_list('subject', flat=True).distinct()[:5],
        })
        return render(request, 'portal/partials/overview.html', ctx)

    if section == 'students':
        ctx['students'] = Student.objects.filter(school=school).select_related('user').order_by('-id')  # or '-admission_number'
        return render(request, 'portal/partials/students.html', ctx)

    if section == 'teachers':
        ctx['teachers'] = TeacherProfile.objects.filter(school=school).select_related('user').order_by('seniority_order', 'user__first_name')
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
        'grade_count': GradeDefinition.objects.filter(school=school).count(),
        'stream_count': Stream.objects.filter(school=school).count(),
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

   # In portal/views.py – inside setup_school_view, after saving school and user
    return redirect('portal:dashboard?first_teacher=1')


# ── Onboarding: Teacher Profile ───────────────────────────────────────────────

# ── Students: Add Modal ───────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def add_student_modal_view(request):
    user = request.user
    school = user.school
    if not school:
        try:
            school = user.owned_school
        except School.DoesNotExist:
            school = None
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/add_student_modal.html', {
        'school': school,
        'errors': [],
        'form_data': {},
    })

@login_required
def add_student_view(request):
    if request.method == 'POST':
        school = request.user.school
        name = request.POST.get('name')
        grade_id = request.POST.get('grade')
        stream_id = request.POST.get('stream')
        adm_no = request.POST.get('admission_number', '').strip()

        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        stream = get_object_or_404(Stream, id=stream_id, school=school) if stream_id else None

        with transaction.atomic():
            # Student will auto‑generate admission number if adm_no is blank
            student = Student(
                name=name,
                school=school,
                class_name=grade.name,          # store grade name for quick display
                admission_number=adm_no or None
            )
            student.save()   # ← auto‑generates admission number if needed

            # Create associated User (role = STUDENT)
            username = f"{student.admission_number}_{school.id}"
            if User.objects.filter(username=username).exists():
                username = f"{username}_{student.id}"
            user_account = User.objects.create_user(
                username=username,
                password="student123",   # default password
                first_name=name.split()[0],
                last_name=' '.join(name.split()[1:]) if len(name.split()) > 1 else '',
                role=User.Role.STUDENT,
                school=school
            )
            student.user = user_account
            student.save()

        messages.success(request, f"Student {name} added. Admission No: {student.admission_number}")
        return redirect('portal:dashboard')

    # GET: render form (modal)
    grades = GradeDefinition.objects.filter(school=request.user.school)
    streams = Stream.objects.filter(school=request.user.school)
    return render(request, 'portal/partials/add_student_modal.html', {
        'grades': grades,
        'streams': streams,
        'school': request.user.school
    })
@login_required
def download_student_template(request):
    """Download CSV template for bulk student upload."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="student_upload_template.csv"'

    writer = csv.writer(response)
    writer.writerow(['name', 'admission_number', 'gender', 'grade_name', 'stream_name'])
    # Example row
    writer.writerow(['John Doe', '', 'Male', 'Form 1', 'North'])
    
    return response

@login_required
def bulk_upload_students(request):
    """Process bulk student upload from CSV file with grade‑stream validation."""
    if not hasattr(request.user, 'school') or request.user.school is None:
        messages.error(request, "No school associated with this account.")
        return redirect('portal:dashboard')

    school = request.user.school
    if request.method == 'POST':
        file = request.FILES.get('csv_file')
        if not file:
            messages.error(request, "No file uploaded.")
            return redirect('portal:dashboard')

        errors = []
        success_count = 0
        try:
            decoded = file.read().decode('utf-8')
            io_string = io.StringIO(decoded)
            reader = csv.DictReader(io_string)

            # Pre‑fetch grades and streams
            grades = {g.name.lower(): g for g in GradeDefinition.objects.filter(school=school)}
            streams_map = {}
            for s in Stream.objects.filter(school=school).select_related('grade'):
                key = f"{s.grade.id}|{s.name.lower()}" if s.grade else f"None|{s.name.lower()}"
                streams_map[key] = s

            with transaction.atomic():
                for row_num, row in enumerate(reader, start=2):
                    name = row.get('name', '').strip()
                    if not name:
                        errors.append(f"Row {row_num}: Name is required. Skipped.")
                        continue

                    adm_no = row.get('admission_number', '').strip()
                    gender = row.get('gender', 'Male').strip()
                    grade_name = row.get('grade_name', '').strip().lower()
                    stream_name = row.get('stream_name', '').strip().lower()

                    # Validate grade
                    grade = grades.get(grade_name)
                    if not grade:
                        errors.append(f"Row {row_num}: Grade '{grade_name}' not found. Skipped.")
                        continue

                    # Handle stream
                    stream = None
                    if stream_name:
                        key = f"{grade.id}|{stream_name}"
                        stream = streams_map.get(key)
                        if not stream:
                            errors.append(f"Row {row_num}: Stream '{stream_name}' does not exist for grade '{grade.name}'. Skipped.")
                            continue
                    else:
                        # If grade has streams but CSV didn't provide one, reject
                        if grade.streams.exists():
                            errors.append(f"Row {row_num}: Grade '{grade.name}' requires a stream, but none provided. Skipped.")
                            continue

                    # Create student (admission number auto‑generated if empty)
                    student = Student(
                        name=name,
                        gender=gender,
                        class_name=grade.name,
                        stream=stream,
                        school=school,
                        admission_number=adm_no or None
                    )
                    student.save()  # auto‑generates admission number

                    # Create associated User (role = STUDENT)
                    username = f"{student.admission_number}_{school.id}"
                    if User.objects.filter(username=username).exists():
                        username = f"{username}_{student.id}"
                    user_account = User.objects.create_user(
                        username=username,
                        password="student123",
                        first_name=name.split()[0],
                        last_name=' '.join(name.split()[1:]) if len(name.split()) > 1 else '',
                        role=User.Role.STUDENT,
                        school=school
                    )
                    student.user = user_account
                    student.save()
                    success_count += 1

            if errors:
                messages.error(request, f"Completed with errors: {len(errors)} issues. {success_count} students added.")
                # Optionally store errors in session to display in modal
            else:
                messages.success(request, f"Bulk upload complete: {success_count} students added.")

        except Exception as e:
            messages.error(request, f"File processing error: {str(e)}")

        return redirect('portal:dashboard')

    return redirect('portal:dashboard')
from django.db.models import Q

@login_required
def view_students_modal(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)

    selected_grade = request.GET.get('grade', '')
    selected_stream = request.GET.get('stream', '')
    search = request.GET.get('search', '')

    students = Student.objects.filter(school=school).select_related('user', 'stream')
    if selected_grade:
        students = students.filter(class_name=selected_grade)
    if selected_stream:
        students = students.filter(stream_id=selected_stream)
    if search:
        students = students.filter(
            Q(user__first_name__icontains=search) |
            Q(user__last_name__icontains=search) |
            Q(admission_number__icontains=search)
        )

    return render(request, 'portal/partials/view_students_modal.html', {
        'students': students,
        'grades': grades,
        'streams': streams,
        'selected_grade': selected_grade,
        'selected_stream': selected_stream,
        'search': search,
    })
@login_required
def update_student(request, student_id):
    student = get_object_or_404(Student, id=student_id, school=request.user.school)
    if request.method == 'POST':
        # Update user fields
        student.user.first_name = request.POST.get('first_name', student.user.first_name)
        student.user.last_name = request.POST.get('last_name', student.user.last_name)
        student.user.save()
        # Update student fields
        student.admission_number = request.POST.get('admission_number', student.admission_number)
        student.class_name = request.POST.get('class_name', student.class_name)
        student.indiscipline_notes = request.POST.get('indiscipline_notes', '')
        # If stream is provided, assign it
        stream_id = request.POST.get('stream')
        if stream_id:
            student.stream = get_object_or_404(Stream, id=stream_id, school=request.user.school)
        else:
            student.stream = None
        student.save()
        return render(request, 'portal/partials/student_row.html', {'student': student})
    # GET – render edit form
    return render(request, 'portal/partials/edit_student_row.html', {'student': student})


@login_required
def get_streams_for_grade(request):
    """HTMX endpoint – returns a <select> element with streams for the given grade."""
    grade_id = request.GET.get('grade')
    if not grade_id:
        html = '<option value="">Select a grade first</option>'
        return HttpResponse(html)

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=request.user.school)
    streams = grade.streams.all()
    options = ['<option value="">No Stream</option>']
    for s in streams:
        options.append(f'<option value="{s.id}">{s.name}</option>')
    if not streams:
        options = ['<option value="" selected>No streams available for this grade</option>']
    return HttpResponse('\n'.join(options))



@login_required
def bulk_upload_modal_view(request):
    """Render the bulk upload modal (HTMX)."""
    return render(request, 'portal/partials/bulk_upload_modal.html')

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
        'grades': GradeDefinition.objects.filter(school=school),
    })
@login_required
@require_http_methods(['POST'])
def add_teacher_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    email = request.POST.get('email', '').strip()
    position = request.POST.get('position', 'TEACHER').strip()
    site_role = request.POST.get('site_role', 'teacher').strip().lower()
    provided_password = request.POST.get('password', '').strip()
    subject = request.POST.get('subject', '').strip()  # optional, keep for future

    errors = []
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')
    if not position:
        errors.append('Position is required.')

    # Username = first name (lowercase, no spaces)
    username = first_name.lower().replace(' ', '')
    # Ensure uniqueness
    original_username = username
    counter = 1
    while User.objects.filter(username=username).exists():
        username = f"{original_username}_{counter}"
        counter += 1

    # Password: use provided or auto‑generate
    if not provided_password:
        provided_password = f"{first_name.lower()}@{school.code.lower()}"
    password = provided_password

    if errors:
        return render(request, 'portal/partials/add_teacher_modal.html', {
            'school': school,
            'errors': errors,
            'form_data': request.POST,
            'grades': GradeDefinition.objects.filter(school=school),
        })

    # Determine Django user role
    user_role = User.Role.ADMIN if site_role == 'admin' else User.Role.TEACHER

    # Create the user (email optional)
    teacher_user = User.objects.create_user(
        username=username,
        email=email if email else '',  # allow blank
        first_name=first_name,
        last_name=last_name,
        role=user_role,
        school=school,
        password=password,
    )

    # Create teacher profile
    TeacherProfile.objects.create(
        user=teacher_user,
        school=school,
        position=position,
        subject=subject,  # optional
    )

    # Return success with credentials
    return render(request, 'portal/partials/add_teacher_success.html', {
        'school_code': school.code,
        'username': username,
        'password': password,
        'email': email if email else '—',
    })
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
@require_http_methods(['GET'])
def grade_count_fragment(request):
    """GET: Return the count of GradeDefinitions for the user's school as plain text."""
    school = _get_user_school(request.user)
    count = GradeDefinition.objects.filter(school=school).count() if school else 0
    return HttpResponse(str(count))


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_grade_definition_view(request):
    """POST: Add a new grade definition (no streams created)."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    name = request.POST.get('name', '').strip()
    curriculum = request.POST.get('curriculum', 'CBC').strip()
    
    if not name:
        messages.error(request, 'Grade name is required.')
        return manage_grades_modal_view(request)
    
    if GradeDefinition.objects.filter(school=school, name=name).exists():
        messages.error(request, f'Grade "{name}" already exists.')
        return manage_grades_modal_view(request)
    
    grade = GradeDefinition.objects.create(
        school=school,
        name=name,
        curriculum=curriculum,
    )
    
    # Return updated grades list fragment
    response = render(request, 'portal/partials/manage_grades_list.html', {
        'grades': GradeDefinition.objects.filter(school=school),
        'item_type': 'grade',
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response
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
    response = render(request, 'portal/partials/manage_grades_list.html', {
        'grades': grades,
        'item_type': 'grade',
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response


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
    response = render(request, 'portal/partials/manage_streams_list.html', {
        'streams': streams,
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response

# ── Teachers: Edit ─────────────────────────────────────────────────────────────

@login_required
def edit_teacher_view(request, teacher_id):
    school = _get_user_school(request.user)
    teacher = get_object_or_404(TeacherProfile.objects.select_related('user'), id=teacher_id, school=school)
    return render(request, 'portal/partials/edit_teacher_modal.html', {
        'teacher': teacher,
        'errors': [],
        'form_data': {},
    })

@login_required
@require_http_methods(['POST'])
def update_teacher_view(request, teacher_id):
    school = _get_user_school(request.user)
    teacher = get_object_or_404(TeacherProfile.objects.select_related('user'), id=teacher_id, school=school)

    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    email = request.POST.get('email', '').strip()
    position = request.POST.get('position', teacher.position).strip()
    site_role = request.POST.get('site_role', 'teacher').strip().lower()
    new_password = request.POST.get('password', '').strip()
    if new_password:
        teacher.user.set_password(new_password)
        teacher.user.save()

    errors = []
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')

    if errors:
        return render(request, 'portal/partials/edit_teacher_modal.html', {
            'teacher': teacher,
            'errors': errors,
            'form_data': request.POST,
        })

    # Update user
    teacher.user.first_name = first_name
    teacher.user.last_name = last_name
    teacher.user.email = email
    if site_role == 'admin':
        teacher.user.role = User.Role.ADMIN
    else:
        teacher.user.role = User.Role.TEACHER
    teacher.user.save()

    # Update teacher profile
    teacher.position = position
    teacher.save()

    messages.success(request, f'{teacher.user.get_full_name()} updated successfully!')
    # Reload the teachers list partial
    ctx = {'school': school, 'user': request.user}
    ctx['teachers'] = TeacherProfile.objects.filter(school=school).select_related('user').order_by('seniority_order', 'user__first_name')
    return render(request, 'portal/partials/teachers.html', ctx)

# ── Grade Stream Management ────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def grade_streams_modal(request, grade_id):
    """GET – modal to manage streams for a specific grade."""
    school = _get_user_school(request.user)
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    streams = grade.streams.all()
    return render(request, 'portal/partials/grade_streams_modal.html', {
        'grade': grade,
        'streams': streams,
    })

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_grade_stream(request, grade_id):
    """POST – add a stream to a specific grade."""
    school = _get_user_school(request.user)
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    name = request.POST.get('name', '').strip()
    if name:
        # Check for duplicate within this grade
        if not Stream.objects.filter(school=school, grade=grade, name=name).exists():
            Stream.objects.create(school=school, grade=grade, name=name)
    return render(request, 'portal/partials/grade_streams_list.html', {
        'grade': grade,
        'streams': grade.streams.all(),
    })

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def remove_grade_stream(request, grade_id, stream_id):
    """POST – remove a stream from a specific grade."""
    school = _get_user_school(request.user)
    stream = get_object_or_404(Stream, id=stream_id, school=school, grade_id=grade_id)
    stream.delete()
    grade = GradeDefinition.objects.get(id=grade_id)
    return render(request, 'portal/partials/grade_streams_list.html', {
        'grade': grade,
        'streams': grade.streams.all(),
    })

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def sync_streams_to_all_grades(request):
    """POST – sync global streams to all grades (when switching to 'global' mode)."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    # Get all global streams (grade=None)
    global_streams = Stream.objects.filter(school=school, grade=None)
    if not global_streams.exists():
        # Create default global streams if none exist
        default_names = ['East', 'West']
        for name in default_names:
            Stream.objects.get_or_create(school=school, grade=None, name=name)
        global_streams = Stream.objects.filter(school=school, grade=None)
    
    # Get all grades for this school
    grades = GradeDefinition.objects.filter(school=school)
    
    # For each grade, ensure it has the same streams as global
    for grade in grades:
        global_stream_names = set(global_streams.values_list('name', flat=True))
        grade_stream_names = set(grade.streams.values_list('name', flat=True))
        
        # Add missing streams to this grade
        for name in global_stream_names - grade_stream_names:
            Stream.objects.create(school=school, grade=grade, name=name)
        
        # Remove extra streams from this grade
        for name in grade_stream_names - global_stream_names:
            grade.streams.filter(name=name).delete()
    
    return redirect('portal:manage_grades_modal')

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_stream_mode(request):
    """POST – update school stream mode."""
    school = _get_user_school(request.user)
    mode = request.POST.get('mode')
    if mode in ['per_grade', 'global', 'none']:
        school.stream_mode = mode
        school.save()
        if mode == 'none':
            # Delete all streams for this school
            Stream.objects.filter(school=school).delete()
        elif mode == 'global':
            # Ensure global streams exist (grade=None), then sync to all grades
            default_streams = ['East', 'West']
            for name in default_streams:
                Stream.objects.get_or_create(school=school, grade=None, name=name)
            # Sync global streams to all grades
            sync_streams_to_all_grades(request)
    return redirect('portal:manage_grades_modal')

@login_required
def configure_school_structure(request):
    """School Structure Configuration Wizard - pre‑fills existing grades/streams"""
    # Get the user's school
    school = request.user.school
    if not school:
        try:
            school = request.user.owned_school
        except School.DoesNotExist:
            school = None

    if not school:
        messages.error(request, "No school associated with this account.")
        return redirect('portal:dashboard')

    # --- POST: save configuration ---
    if request.method == 'POST':
        try:
            config_data = json.loads(request.POST.get('structure_config', '{}'))
            if not config_data:
                messages.warning(request, "No grades selected for configuration.")
                return redirect('portal:dashboard')

            with transaction.atomic():
                # Delete all existing grades & streams for this school
                GradeDefinition.objects.filter(school=school).delete()

                for grade_name, stream_string in config_data.items():
                    if not grade_name:
                        continue

                    # Determine curriculum based on grade name
                    if 'PP' in grade_name or 'Grade' in grade_name:
                        curriculum = 'CBC'
                    else:
                        curriculum = '8-4-4'  # Forms 3 & 4

                    # Create the grade definition
                    grade = GradeDefinition.objects.create(
                        school=school,
                        name=grade_name,
                        curriculum=curriculum
                    )

                    # Create streams if any were provided
                    if stream_string.strip():
                        stream_names = [s.strip() for s in stream_string.split(',') if s.strip()]
                        for s_name in stream_names:
                            Stream.objects.create(
                                school=school,
                                grade=grade,
                                name=s_name
                            )

            messages.success(request, f"School structure updated! Configured {len(config_data)} grade(s).")
            return redirect('portal:dashboard')

        except json.JSONDecodeError:
            messages.error(request, "Invalid configuration data.")
        except Exception as e:
            messages.error(request, f"Error updating structure: {str(e)}")

        return redirect('portal:dashboard')

    # --- GET: pre‑fill modal with existing data ---
    existing_grades = GradeDefinition.objects.filter(school=school)
    existing_config = {}
    for grade in existing_grades:
        streams = grade.streams.all()
        stream_names = [s.name for s in streams]
        existing_config[grade.name] = ', '.join(stream_names)   # comma‑separated string

    # All possible grade names for CBC and 8-4-4
    cbc_grade_names = [
        'PP1', 'PP2', 'PP3',
        'Grade 1', 'Grade 2', 'Grade 3', 'Grade 4', 'Grade 5', 'Grade 6',
        'Grade 7', 'Grade 8', 'Grade 9', 'Grade 10', 'Grade 11', 'Grade 12'
    ]
    eight_four_four_grade_names = ['Form 3', 'Form 4']

    # Build list of dicts for CBC section
    cbc_grades = []
    for name in cbc_grade_names:
        cbc_grades.append({
            'name': name,
            'checked': name in existing_config,
            'streams': existing_config.get(name, '')
        })

    # Build list of dicts for 8-4-4 section
    eight_four_four_grades = []
    for name in eight_four_four_grade_names:
        eight_four_four_grades.append({
            'name': name,
            'checked': name in existing_config,
            'streams': existing_config.get(name, '')
        })

    return render(request, 'portal/modals/school_structure_config.html', {
        'school': school,
        'cbc_grades': cbc_grades,
        'eight_four_four_grades': eight_four_four_grades,
    })

    # portal/views.py (add these imports if missing)
from django.views.decorators.http import require_http_methods
from .models import Grade, GradeDefinition, Student, Stream

@login_required
def enter_marks_modal(request):
    """Render the spreadsheet-style marks entry modal."""
    school = _get_user_school(request.user)
    if not school:
        return HttpResponse("No school associated.", status=400)

    grades = GradeDefinition.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)
    subjects = Grade.objects.filter(school=school).values_list('subject', flat=True).distinct()
    terms = ['Term 1', 'Term 2', 'Term 3']

    context = {
        'school': school,
        'grades': grades,
        'streams': streams,
        'subjects': subjects,
        'terms': terms,
        'selected_grade': request.GET.get('grade', ''),
        'selected_stream': request.GET.get('stream', ''),
        'selected_subject': request.GET.get('subject', ''),
        'selected_term': request.GET.get('term', 'Term 1'),
    }

    # If filters are applied, load students and existing marks
    if context['selected_grade'] and context['selected_subject']:
        try:
            grade_obj = GradeDefinition.objects.get(id=context['selected_grade'], school=school)
            students = Student.objects.filter(school=school, class_name=grade_obj.name)
            if context['selected_stream']:
                stream_obj = Stream.objects.get(id=context['selected_stream'], school=school)
                students = students.filter(stream=stream_obj)
            # Prefetch existing grades
            existing_grades = {
                (g.student_id, g.subject, g.term): g
                for g in Grade.objects.filter(
                    school=school,
                    subject=context['selected_subject'],
                    term=context['selected_term'],
                    student__in=students
                )
            }
            context['students'] = students
            context['existing_grades'] = existing_grades
        except (GradeDefinition.DoesNotExist, Stream.DoesNotExist):
            pass

    return render(request, 'portal/partials/partial_marks_entry.html', context)


@login_required
@require_http_methods(['POST'])
def save_grade_inline(request):
    """HTMX endpoint to save a single grade and return success indicator."""
    school = _get_user_school(request.user)
    if not school:
        return HttpResponse("Unauthorized", status=403)

    student_id = request.POST.get('student_id')
    subject = request.POST.get('subject')
    term = request.POST.get('term')
    marks = request.POST.get('marks')

    if not all([student_id, subject, term, marks]):
        return HttpResponse("Missing data", status=400)

    try:
        marks_int = int(marks)
        if not 0 <= marks_int <= 100:
            raise ValueError
    except ValueError:
        return HttpResponse('<span class="text-red-500 text-xs">Invalid marks</span>')

    try:
        student = Student.objects.get(id=student_id, school=school)
        grade, created = Grade.objects.update_or_create(
            student=student,
            school=school,
            subject=subject,
            term=term,
            defaults={'marks': marks_int}
        )
        # Return a green checkmark that fades out
        return HttpResponse('''
            <span class="inline-flex items-center gap-1 text-green-600 text-sm success-check">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
                Saved
            </span>
            <script>
                setTimeout(() => {
                    const el = document.querySelector('.success-check');
                    if(el) el.style.opacity = '0';
                    setTimeout(() => el?.remove(), 500);
                }, 1500);
            </script>
        ''')
    except Exception:
        return HttpResponse('<span class="text-red-500 text-xs">Error</span>', status=500)