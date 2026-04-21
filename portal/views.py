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
        # Check if username is already taken (excluding current user)
        if User.objects.filter(username=form_data['username']).exclude(id=user.id).exists():
            errors.append('This username is already taken.')

    if errors:
        return render(request, 'portal/partials/teacher_profile_modal.html', {
            'user': user,
            'school': school,
            'errors': errors,
            'form_data': form_data,
        })

    # Update user details
    user.first_name = form_data['first_name']
    user.last_name = form_data['last_name']
    if form_data['username']:
        user.username = form_data['username']
    if form_data['password']:
        user.set_password(form_data['password'])
    user.save()

    # Create teacher profile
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


@login_required(login_url='portal:login')
def add_student_view(request):
    """Handle manual student addition with auto-admission number generation."""
    if not hasattr(request.user, 'school') or request.user.school is None:
        messages.error(request, "You are not associated with any school.")
        return redirect('portal:dashboard')

    school = request.user.school
    
    if request.method == 'POST':
        try:
            name = request.POST.get('name')
            gender = request.POST.get('gender')
            grade_id = request.POST.get('grade')
            stream_id = request.POST.get('stream')
            adm_no = request.POST.get('admission_number', '').strip()
            
            if not name:
                messages.error(request, "Student name is required.")
                return redirect('add_student')

            # Fetch related objects
            grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
            stream = get_object_or_404(Stream, id=stream_id, school=school) if stream_id else None

            with transaction.atomic():
                # Create Student Instance (don't save yet to assign school explicitly)
                student = Student(
                    name=name,
                    gender=gender,
                    class_name=grade.name if grade else '',
                    school=school,
                    admission_number=adm_no if adm_no else None  # Let model generate if empty
                )
                student.save()  # Triggers auto-admission logic if needed

                # Create User Account
                username = f"{student.admission_number}_{school.id}"
                # Ensure username uniqueness if collision occurs
                if User.objects.filter(username=username).exists():
                    username = f"{username}_{student.id}"
                
                default_password = "student123"  # In production, force change on login
                
                user_account = User.objects.create_user(
                    username=username,
                    password=default_password,
                    first_name=name.split()[0],
                    last_name=' '.join(name.split()[1:]) if len(name.split()) > 1 else '',
                    email=request.POST.get('email', '')
                )
                
                # Link user to student
                student.user = user_account
                student.save()

                # Assign Role
                student_group, created = Group.objects.get_or_create(name='Student')
                user_account.groups.add(student_group)

            messages.success(request, f"Student {name} added successfully! Admission No: {student.admission_number}")
            return redirect('portal:dashboard')  # Redirect to dashboard or list view

        except Exception as e:
            messages.error(request, f"Error adding student: {str(e)}")
            return redirect('add_student')

    # GET request: Render form
    grades = GradeDefinition.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)
    
    context = {
        'grades': grades,
        'streams': streams,
        'school': school
    }
    return render(request, 'portal/students/add_student.html', context)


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
    """Process bulk student upload from CSV file."""
    if not hasattr(request.user, 'school') or request.user.school is None:
        messages.error(request, "No school associated with this account.")
        return redirect('portal:dashboard')

    school = request.user.school

    if request.method == 'POST':
        file = request.FILES.get('csv_file')
        
        if not file:
            messages.error(request, "No file uploaded.")
            return redirect('add_student')

        try:
            decoded_file = file.read().decode('utf-8')
            io_string = io.StringIO(decoded_file)
            reader = csv.DictReader(io_string)
            
            success_count = 0
            error_count = 0
            
            # Pre-fetch grades/streams for mapping
            grades_map = {g.name.lower(): g for g in GradeDefinition.objects.filter(school=school)}
            streams_map = {s.name.lower(): s for s in Stream.objects.filter(school=school)}

            with transaction.atomic():
                for row in reader:
                    try:
                        name = row.get('name', '').strip()
                        if not name:
                            error_count += 1
                            continue

                        adm_no = row.get('admission_number', '').strip()
                        gender = row.get('gender', 'Male').strip()
                        grade_name = row.get('grade_name', '').strip().lower()
                        stream_name = row.get('stream_name', '').strip().lower()

                        # Validate Grade
                        grade = grades_map.get(grade_name)
                        if not grade:
                            # Fallback: try ID if name fails, or skip
                            error_count += 1
                            continue

                        # Validate Stream (Optional)
                        stream = streams_map.get(stream_name) if stream_name else None

                        # Create Student
                        student = Student(
                            name=name,
                            gender=gender,
                            class_name=grade.name if grade else '',
                            stream=stream,
                            school=school,
                            admission_number=adm_no if adm_no else None
                        )
                        student.save()  # Auto-generates ADM if empty

                        # Create User
                        username = f"{student.admission_number}_{school.id}"
                        if User.objects.filter(username=username).exists():
                            username = f"{username}_{student.id}"
                        
                        user_account = User.objects.create_user(
                            username=username,
                            password="student123",
                            first_name=name.split()[0]
                        )
                        student.user = user_account
                        student.save()

                        # Assign Role
                        student_group, created = Group.objects.get_or_create(name='Student')
                        user_account.groups.add(student_group)

                        success_count += 1

                    except Exception:
                        error_count += 1
                        continue

            messages.success(request, f"Bulk upload complete: {success_count} succeeded, {error_count} failed.")
            
        except Exception as e:
            messages.error(request, f"File processing error: {str(e)}")

    return redirect('add_student')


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


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_teacher_view(request):
    user = request.user
    school = _get_user_school(user)
    if not school:
        return redirect('portal:dashboard')

    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    username = request.POST.get('username', '').strip()
    email = request.POST.get('email', '').strip()
    password = request.POST.get('password', '').strip()
    tsc_number = request.POST.get('tsc_number', '').strip()
    role = request.POST.get('role', 'teacher').strip().lower()
    position = request.POST.get('position', 'TEACHER').strip()
    class_grade_id = request.POST.get('class_grade', '').strip()
    class_stream_id = request.POST.get('class_stream', '').strip()
    
    errors = []
    
    # Validate required fields
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')
    # Email is now optional
    
    # Validate Class Teacher requirements
    if position == 'CLASS_TEACHER':
        if not class_grade_id:
            errors.append('Grade is required for Class Teacher.')
        if not class_stream_id:
            errors.append('Stream is required for Class Teacher.')
    
    # Auto-generate username if not provided
    if not username and first_name:
        base_username = re.sub(r'[^a-z0-9]', '', first_name.lower())
        school_part = re.sub(r'[^a-z0-9]', '', school.code.lower()) if school.code else 'school'
        username = f"{base_username}@{school_part}.internal"
    elif not username:
        errors.append('Username is required (or provide first name to auto-generate).')
    
    # Check for duplicate username
    if username and User.objects.filter(username=username).exists():
        errors.append('That username is already taken.')
    
    # Auto-generate password if not provided
    if not password and first_name:
        random_digits = random.randint(100, 999)
        password = first_name.capitalize() + str(random_digits)
    elif not password:
        errors.append('Password is required (or provide first name to auto-generate).')
    
    if errors:
        return render(request, 'portal/partials/add_teacher_modal.html', {
            'school': school,
            'errors': errors,
            'form_data': {
                'first_name': first_name,
                'last_name': last_name,
                'username': username,
                'email': email,
                'tsc_number': tsc_number,
                'position': position,
                'class_grade': class_grade_id,
                'class_stream': class_stream_id,
            },
            'grades': GradeDefinition.objects.filter(school=school),
        })

    # Determine user role
    user_role = User.Role.TEACHER
    if role == 'admin':
        user_role = User.Role.ADMIN

    # Create the user
    teacher_user = User.objects.create_user(
        username=username,
        email=email,
        first_name=first_name,
        last_name=last_name,
        role=user_role,
        school=school,
        password=password,  # create_user handles hashing
    )
    
    # Create teacher profile with position
    teacher_profile = TeacherProfile.objects.create(
        user=teacher_user,
        school=school,
        tsc_number=tsc_number,
        position=position,
    )
    
    # Set class assignment if Class Teacher
    if position == 'CLASS_TEACHER' and class_grade_id and class_stream_id:
        try:
            grade = GradeDefinition.objects.get(id=class_grade_id, school=school)
            stream = Stream.objects.get(id=class_stream_id, grade=grade)
            teacher_profile.class_grade = grade
            teacher_profile.class_stream = stream
            teacher_profile.save()
        except (GradeDefinition.DoesNotExist, Stream.DoesNotExist):
            pass  # Handle gracefully if grade/stream not found

    # Return success template with credentials
    return render(request, 'portal/partials/add_teacher_success.html', {
        'school_code': school.code,
        'username': username,
        'password': password,
        'email': email,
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

@login_required(login_url='portal:login')
def edit_teacher_view(request, teacher_id):
    """GET: Render the edit teacher modal."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    teacher = get_object_or_404(TeacherProfile.objects.select_related('user'), id=teacher_id, school=school)
    
    return render(request, 'portal/partials/edit_teacher_modal.html', {
        'teacher': teacher,
        'errors': [],
        'form_data': {},
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_teacher_view(request, teacher_id):
    """POST: Update teacher details."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    
    teacher = get_object_or_404(TeacherProfile.objects.select_related('user'), id=teacher_id, school=school)
    
    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    email = request.POST.get('email', '').strip()
    password = request.POST.get('password', '').strip()
    subject = request.POST.get('subject', '').strip()
    tsc_number = request.POST.get('tsc_number', '').strip()
    position = request.POST.get('position', 'TEACHER').strip()
    
    errors = []
    
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')
    # Email is now optional
    
    if errors:
        return render(request, 'portal/partials/edit_teacher_modal.html', {
            'teacher': teacher,
            'errors': errors,
            'form_data': {
                'first_name': first_name,
                'last_name': last_name,
                'email': email,
                'subject': subject,
                'tsc_number': tsc_number,
                'position': position,
            },
        })
    
    # Update user details
    teacher.user.first_name = first_name
    teacher.user.last_name = last_name
    teacher.user.email = email
    if password:
        teacher.user.set_password(password)
    teacher.user.save()
    
    # Update teacher profile
    teacher.subject = subject
    teacher.tsc_number = tsc_number
    teacher.position = position
    teacher.save()
    
    # Return success message and reload teachers list
    messages.success(request, f'{teacher.user.get_full_name()} updated successfully!')
    ctx = {'school': school, 'user': request.user}
    ctx['teachers'] = TeacherProfile.objects.filter(school=school).select_related('user').order_by('-hired_at')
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
    """School Structure Configuration Wizard"""
    if not hasattr(request.user, 'school') or request.user.school is None:
        messages.error(request, "No school associated with this account.")
        return redirect('dashboard')

    school = request.user.school

    if request.method == 'POST':
        try:
            config_data = json.loads(request.POST.get('structure_config', '{}'))

            if not config_data:
                messages.warning(request, "No grades selected for configuration.")
                return redirect('dashboard')

            with transaction.atomic():
                # Delete old configurations for this school
                GradeDefinition.objects.filter(school=school).delete()
                
                for grade_name, stream_string in config_data.items():
                    if not grade_name:
                        continue

                    # Determine curriculum based on grade name
                    curriculum = '8-4-4'
                    if 'Grade' in grade_name or 'PP' in grade_name or 'JSS' in grade_name:
                        curriculum = 'CBC'
                    elif 'Form' in grade_name:
                        curriculum = '8-4-4'
                    
                    grade, created = GradeDefinition.objects.get_or_create(
                        school=school,
                        name=grade_name,
                        defaults={'curriculum': curriculum}
                    )

                    # Create streams if provided
                    if stream_string and stream_string.strip():
                        stream_names = [s.strip() for s in stream_string.split(',') if s.strip()]
                        for s_name in stream_names:
                            Stream.objects.get_or_create(
                                school=school,
                                grade=grade,
                                name=s_name
                            )

            messages.success(request, f"School structure updated successfully! Configured {len(config_data)} grades.")
            return redirect('dashboard')

        except Exception as e:
            messages.error(request, f"Error updating structure: {str(e)}")
            return redirect('dashboard')

    return render(request, 'portal/modals/school_structure_config.html', {'school': school})
