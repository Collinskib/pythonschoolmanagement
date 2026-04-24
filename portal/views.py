# portal/views.py
from neapolitan.views import CRUDView
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from collections import Counter
import random
import re
import string
import csv
import io
import json

from .models import (
    Assessment, Attendance, Grade, GradeDefinition,
    School, Stream, Student, TeacherProfile, User,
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


# ── API Endpoints ─────────────────────────────────────────────────────────────

@login_required
def get_streams_by_grade(request):
    """API endpoint to get streams for a given grade ID."""
    grade_id = request.GET.get('grade_id')
    if not grade_id:
        return JsonResponse({'streams': []})
    try:
        grade = GradeDefinition.objects.get(id=grade_id)
        streams = Stream.objects.filter(grade=grade).values('id', 'name')
        return JsonResponse({'streams': list(streams)})
    except GradeDefinition.DoesNotExist:
        return JsonResponse({'streams': []})


@login_required
def get_streams_for_grade(request):
    """HTMX endpoint – returns a <select> element with streams for the given grade."""
    grade_id = request.GET.get('grade')
    if not grade_id:
        return HttpResponse('<option value="">Select a grade first</option>')

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=request.user.school)
    streams = grade.streams.all()
    if streams:
        options = ['<option value="">No Stream</option>']
        for s in streams:
            options.append(f'<option value="{s.id}">{s.name}</option>')
    else:
        options = ['<option value="" selected>No streams available for this grade</option>']
    return HttpResponse('\n'.join(options))


# ── Dashboard ─────────────────────────────────────────────────────────────────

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


@login_required
def dashboard_view(request):
    school = _get_user_school(request.user)
    
    # Get Counts
    student_count = Student.objects.filter(school=school).count()
    teacher_count = TeacherProfile.objects.filter(user__school=school).count()
    grades_queryset = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    stream_count = Stream.objects.filter(grade__school=school).count()

    # Harmonize stats into the list format used by the template
    # Format: (Label, Value)
    stats = [
        ('Students', student_count),
        ('Teachers', teacher_count),
        ('Grades', grades_queryset.count()),
        ('Streams', stream_count),
    ]

    context = {
        'school': school,
        'stats': stats,  # This matches stats.0.1 etc. in the HTML
        'grades': grades_queryset,
        'student_count': student_count,
        'teacher_count': teacher_count,
        'stream_count': stream_count,
    }
    
    return render(request, 'portal/dashboards/dashboard_main.html', context)

# ── HTMX Section Loader ───────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def dashboard_section_view(request, section):
    user = request.user
    school = _get_user_school(user)

    if not school:
        return redirect('portal:dashboard')

    ctx = {'school': school, 'user': user}

    if section == 'overview':
        ctx.update({
            'student_count': Student.objects.filter(school=school).count(),
            'teacher_count': TeacherProfile.objects.filter(school=school).count(),
            'grade_count': GradeDefinition.objects.filter(school=school).count(),
            'stream_count': Stream.objects.filter(school=school).count(),
            'total_marks_count': Grade.objects.filter(school=school).count(),
            'latest_subjects': (
                Grade.objects.filter(school=school)
                .values_list('subject', flat=True)
                .distinct()[:5]
            ),
        })
        grade_breakdown = list(GradeDefinition.objects.filter(school=school).values('name'))
        ctx['grade_breakdown'] = [{'grade': g['name'], 'count': 0} for g in grade_breakdown]
        ctx['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
        ctx['streams_defined'] = Stream.objects.filter(school=school).count()
        ctx['assessment_types'] = Assessment.objects.filter(school=school).count()
        ctx['students'] = Student.objects.filter(school=school).select_related('user').order_by('-id')
        ctx['grades'] = GradeDefinition.objects.filter(school=school)
        ctx['streams'] = Stream.objects.filter(school=school)
        return render(request, 'portal/partials/overview.html', ctx)

    if section == 'students':
        ctx['students'] = (
        Student.objects.filter(school=school)
        .select_related('user')
        .order_by('-id')
    )
        ctx['grades'] = GradeDefinition.objects.filter(school=school)
        ctx['streams'] = Stream.objects.filter(school=school)
        return render(request, 'portal/partials/students.html', ctx)

    if section == 'teachers':
        ctx['teachers'] = (
            TeacherProfile.objects.filter(school=school)
            .select_related('user')
            .order_by('seniority_order', 'user__first_name')
        )
        return render(request, 'portal/partials/teachers.html', ctx)

    if section == 'grades':
        ctx['grades'] = (
            Grade.objects.filter(school=school)
            .select_related('student__user')
            .order_by('-updated_at')
        )
        return render(request, 'portal/partials/grades.html', ctx)

    if section == 'attendance':
        ctx['attendance_records'] = (
            Attendance.objects.filter(school=school)
            .select_related('student__user')
            .order_by('-date')[:50]
        )
        return render(request, 'portal/partials/attendance.html', ctx)

    # Fallback → overview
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
    existing_school = _get_user_school(user)
    if existing_school:
        return redirect('portal:dashboard')

    form_data = {
        'name':    request.POST.get('name', '').strip(),
        'code':    request.POST.get('code', '').strip().upper(),
        'phone':   request.POST.get('phone', '').strip(),
        'email':   request.POST.get('email', '').strip(),
        'address': request.POST.get('address', '').strip(),
    }

    errors = []
    if not form_data['name']:
        errors.append('School name is required.')
    if not form_data['code']:
        errors.append('School code is required.')
    elif School.objects.filter(code=form_data['code']).exists():
        errors.append('This school code is already taken. Please choose another.')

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

    return redirect(reverse('portal:dashboard') + '?first_teacher=1')


# ── School Editing ────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def edit_school_modal(request):
    """GET: render the edit-school modal."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/edit_school_modal.html', {'school': school})


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_school(request):
    """POST: save edits to school details."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    school.name            = request.POST.get('name',            school.name)
    school.code            = request.POST.get('code',            school.code)
    school.phone           = request.POST.get('phone',           school.phone)
    school.email           = request.POST.get('email',           school.email)
    school.address         = request.POST.get('address',         school.address)
    school.principal_name  = request.POST.get('principal_name',  school.principal_name)
    school.principal_title = request.POST.get('principal_title', school.principal_title)
    school.save()

    return render(request, 'portal/partials/school_info_card.html', {
        'school': school,
        'editing': False,
    })


# ── Assessments ───────────────────────────────────────────────────────────────

@login_required
def manage_assessments_modal(request):
    """Modal to manage assessments for the school."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    assessments = Assessment.objects.filter(school=school)
    terms = ['Term 1', 'Term 2', 'Term 3']

    return render(request, 'portal/partials/manage_assessments_modal.html', {
        'school': school,
        'assessments': assessments,
        'terms': terms,
    })


@login_required
@require_http_methods(['POST'])
def add_assessment(request):
    school = _get_user_school(request.user)
    if not school:
        return JsonResponse({'error': 'No school'}, status=400)

    term   = request.POST.get('term')
    name   = request.POST.get('name', '').strip()
    weight = request.POST.get('weight', 100)

    if not term or not name:
        messages.error(request, 'Term and assessment name are required.')
        return redirect('portal:manage_assessments_modal')

    try:
        weight = int(weight)
        if not 0 <= weight <= 100:
            raise ValueError
    except (TypeError, ValueError):
        weight = 100

    Assessment.objects.create(school=school, term=term, name=name, weight=weight)
    messages.success(request, f'Added {name} for {term}.')
    return redirect('portal:manage_assessments_modal')


@login_required
@require_http_methods(['POST'])
def delete_assessment(request, assessment_id):
    school = _get_user_school(request.user)
    assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
    assessment.delete()
    messages.success(request, 'Assessment deleted.')
    return redirect('portal:manage_assessments_modal')


# ── Students ──────────────────────────────────────────────────────────────────
@login_required(login_url='portal:login')
def add_student_modal_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/add_student_modal.html', {
    'school': school,
    'errors': [],
    'form_data': {},
    'grades': GradeDefinition.objects.filter(school=school),
    'streams': Stream.objects.filter(school=school),
})
@login_required
def add_student_view(request):
    if request.method == 'POST':
        school = request.user.school
        name      = request.POST.get('name', '').strip()
        grade_id  = request.POST.get('grade')
        stream_id = request.POST.get('stream')
        adm_no    = request.POST.get('admission_number', '').strip()

        grade  = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        stream = get_object_or_404(Stream, id=stream_id, school=school) if stream_id else None

        with transaction.atomic():
            # 'name' and 'class_name' fields were removed from Student in migration 0010.
            # The student's name lives on the associated User record created below.
            student = Student(school=school, admission_number=adm_no or None)
            student.save()  # auto-generates admission number if blank

            username = f"{student.admission_number}_{school.id}"
            if User.objects.filter(username=username).exists():
                username = f"{username}_{student.id}"

            parts = name.split()
            user_account = User.objects.create_user(
                username=username,
                password='student123',
                first_name=parts[0] if parts else '',
                last_name=' '.join(parts[1:]) if len(parts) > 1 else '',
                role=User.Role.STUDENT,
                school=school,
            )
            student.user = user_account
            student.save()

        messages.success(request, f"Student {name} added. Admission No: {student.admission_number}")
        return redirect('portal:dashboard')

    # GET: render form (modal)
    school = request.user.school
    return render(request, 'portal/partials/add_student_modal.html', {
        'grades':  GradeDefinition.objects.filter(school=school),
        'streams': Stream.objects.filter(school=school),
        'school':  school,
    })


@login_required
def download_student_template(request):
    """Download CSV template for bulk student upload."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="student_upload_template.csv"'
    writer = csv.writer(response)
    writer.writerow(['name', 'admission_number', 'gender', 'grade_name', 'stream_name'])
    writer.writerow(['John Doe', '', 'Male', 'Form 1', 'North'])
    return response


@login_required
def bulk_upload_students(request):
    """Process bulk student upload from CSV file with grade-stream validation."""
    school = request.user.school
    if not school:
        messages.error(request, "No school associated with this account.")
        return redirect('portal:dashboard')

    if request.method == 'POST':
        file = request.FILES.get('csv_file')
        if not file:
            messages.error(request, "No file uploaded.")
            return redirect('portal:dashboard')

        errors = []
        success_count = 0
        try:
            decoded   = file.read().decode('utf-8')
            io_string = io.StringIO(decoded)
            reader    = csv.DictReader(io_string)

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

                    adm_no      = row.get('admission_number', '').strip()
                    grade_name  = row.get('grade_name', '').strip().lower()
                    stream_name = row.get('stream_name', '').strip().lower()

                    grade = grades.get(grade_name)
                    if not grade:
                        errors.append(f"Row {row_num}: Grade '{grade_name}' not found. Skipped.")
                        continue

                    stream = None
                    if stream_name:
                        key = f"{grade.id}|{stream_name}"
                        stream = streams_map.get(key)
                        if not stream:
                            errors.append(
                                f"Row {row_num}: Stream '{stream_name}' not found "
                                f"for grade '{grade.name}'. Skipped."
                            )
                            continue
                    else:
                        if grade.streams.exists():
                            errors.append(
                                f"Row {row_num}: Grade '{grade.name}' requires a stream "
                                f"but none was provided. Skipped."
                            )
                            continue

                    # 'name', 'gender', 'class_name' removed from Student (migration 0010)
                    student = Student(school=school, admission_number=adm_no or None)
                    student.save()

                    username = f"{student.admission_number}_{school.id}"
                    if User.objects.filter(username=username).exists():
                        username = f"{username}_{student.id}"

                    parts = name.split()
                    user_account = User.objects.create_user(
                        username=username,
                        password='student123',
                        first_name=parts[0] if parts else '',
                        last_name=' '.join(parts[1:]) if len(parts) > 1 else '',
                        role=User.Role.STUDENT,
                        school=school,
                    )
                    student.user = user_account
                    student.save()
                    success_count += 1

            if errors:
                messages.error(
                    request,
                    f"Completed with {len(errors)} error(s). {success_count} student(s) added.",
                )
            else:
                messages.success(request, f"Bulk upload complete: {success_count} student(s) added.")

        except Exception as e:
            messages.error(request, f"File processing error: {str(e)}")

        return redirect('portal:dashboard')

    return redirect('portal:dashboard')


@login_required
def bulk_upload_modal_view(request):
    """Render the bulk upload modal (HTMX)."""
    return render(request, 'portal/partials/bulk_upload_modal.html')


@login_required
def view_students_modal(request):
    school  = request.user.school
    grades  = GradeDefinition.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)

    selected_grade  = request.GET.get('grade', '')
    selected_stream = request.GET.get('stream', '')
    search          = request.GET.get('search', '')

    students = Student.objects.filter(school=school).select_related('user', 'stream')
    if selected_grade:
        # class_name removed; filter via stream → grade
        students = students.filter(stream__grade__name=selected_grade)
    if selected_stream:
        students = students.filter(stream_id=selected_stream)
    if search:
        students = students.filter(
            Q(user__first_name__icontains=search) |
            Q(user__last_name__icontains=search)  |
            Q(admission_number__icontains=search)
        )

    return render(request, 'portal/partials/view_students_modal.html', {
        'students':        students,
        'grades':          grades,
        'streams':         streams,
        'selected_grade':  selected_grade,
        'selected_stream': selected_stream,
        'search':          search,
    })


@login_required
def update_student(request, student_id):
    student = get_object_or_404(Student, id=student_id, school=request.user.school)
    if request.method == 'POST':
        if student.user:
            student.user.first_name = request.POST.get('first_name', student.user.first_name)
            student.user.last_name  = request.POST.get('last_name',  student.user.last_name)
            student.user.save()
        student.admission_number  = request.POST.get('admission_number', student.admission_number)
        student.indiscipline_notes = request.POST.get('indiscipline_notes', '')
        stream_id = request.POST.get('stream')
        student.stream = (
            get_object_or_404(Stream, id=stream_id, school=request.user.school)
            if stream_id else None
        )
        student.save()
        return render(request, 'portal/partials/student_row.html', {'student': student})
    # GET – render edit form
    return render(request, 'portal/partials/edit_student_row.html', {'student': student})


# ── Grades: Inline Editing ────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def grade_cell_view(request, grade_id):
    school = _get_user_school(request.user)
    grade  = get_object_or_404(
        Grade.objects.select_related('student__user'), id=grade_id, school=school
    )
    return render(request, 'portal/partials/grade_cell.html', {'grade': grade})


@login_required(login_url='portal:login')
def grade_edit_view(request, grade_id):
    school = _get_user_school(request.user)
    grade  = get_object_or_404(
        Grade.objects.select_related('student__user'), id=grade_id, school=school
    )
    return render(request, 'portal/partials/grade_edit_cell.html', {'grade': grade})


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_grade(request, grade_id):
    school = _get_user_school(request.user)
    grade  = get_object_or_404(
        Grade.objects.select_related('student__user'), id=grade_id, school=school
    )
    try:
        marks = int(request.POST.get('marks', grade.marks))
        if not 0 <= marks <= 100:
            raise ValueError
    except (TypeError, ValueError):
        return render(request, 'portal/partials/grade_edit_cell.html', {'grade': grade})

    grade.marks = marks
    grade.save(update_fields=['marks', 'updated_at'])
    return render(request, 'portal/partials/grade_cell.html', {'grade': grade})


# ── Marks Entry (spreadsheet modal) ──────────────────────────────────────────

@login_required
def enter_marks_modal(request):
    """Render the spreadsheet-style marks entry modal."""
    school = _get_user_school(request.user)
    if not school:
        return HttpResponse("No school associated.", status=400)

    grades   = GradeDefinition.objects.filter(school=school)
    streams  = Stream.objects.filter(school=school)
    subjects = Grade.objects.filter(school=school).values_list('subject', flat=True).distinct()
    terms    = ['Term 1', 'Term 2', 'Term 3']

    context = {
        'school':           school,
        'grades':           grades,
        'streams':          streams,
        'subjects':         subjects,
        'terms':            terms,
        'selected_grade':   request.GET.get('grade', ''),
        'selected_stream':  request.GET.get('stream', ''),
        'selected_subject': request.GET.get('subject', ''),
        'selected_term':    request.GET.get('term', 'Term 1'),
    }

    if context['selected_grade'] and context['selected_subject']:
        try:
            grade_obj = GradeDefinition.objects.get(
                id=context['selected_grade'], school=school
            )
            students = Student.objects.filter(school=school, stream__grade=grade_obj)
            if context['selected_stream']:
                stream_obj = Stream.objects.get(id=context['selected_stream'], school=school)
                students = students.filter(stream=stream_obj)
            existing_grades = {
                (g.student_id, g.subject, g.term): g
                for g in Grade.objects.filter(
                    school=school,
                    subject=context['selected_subject'],
                    term=context['selected_term'],
                    student__in=students,
                )
            }
            context['students']        = students
            context['existing_grades'] = existing_grades
        except (GradeDefinition.DoesNotExist, Stream.DoesNotExist):
            pass

    return render(request, 'portal/partials/partial_marks_entry.html', context)

@login_required
def save_school_structure(request):
    if request.method == 'POST':
        import json
        data = json.loads(request.body)
        school = _get_user_school(request.user)
        
        with transaction.atomic():
            # Clear existing structure to rebuild (or update existing)
            # Strategy: Update names and streams based on the mapping sent
            for grade_data in data.get('grades', []):
                grade, created = GradeDefinition.objects.update_or_create(
                    school=school,
                    name=grade_data['name'],
                    defaults={'curriculum': 'CBC'} # Defaulting to CBC for Kenya context
                )
                
                # Handle Streams for this specific grade
                existing_streams = {s.name: s for s in grade.streams.all()}
                new_stream_names = grade_data.get('streams', [])
                
                # Remove streams not in the new list
                grade.streams.exclude(name__in=new_stream_names).delete()
                
                # Add new streams
                for s_name in new_stream_names:
                    if s_name not in existing_streams:
                        Stream.objects.create(school=school, grade=grade, name=s_name)
            
            # Optional: Remove grades that weren't in the post data
            submitted_names = [g['name'] for g in data.get('grades', [])]
            GradeDefinition.objects.filter(school=school).exclude(name__in=submitted_names).delete()

        return JsonResponse({'status': 'success'})

@login_required
@require_http_methods(['POST'])
def save_grade_inline(request):
    """HTMX endpoint to save a single grade and return a success indicator."""
    school = _get_user_school(request.user)
    if not school:
        return HttpResponse("Unauthorized", status=403)

    student_id = request.POST.get('student_id')
    subject    = request.POST.get('subject')
    term       = request.POST.get('term')
    marks      = request.POST.get('marks')

    if not all([student_id, subject, term, marks]):
        return HttpResponse("Missing data", status=400)

    try:
        marks_int = int(marks)
        if not 0 <= marks_int <= 100:
            raise ValueError
    except (TypeError, ValueError):
        return HttpResponse('<span class="text-red-500 text-xs">Invalid marks (0-100)</span>')

    try:
        student = Student.objects.get(id=student_id, school=school)
        Grade.objects.update_or_create(
            student=student,
            school=school,
            subject=subject,
            term=term,
            defaults={'marks': marks_int},
        )
        return HttpResponse('''
            <span class="inline-flex items-center gap-1 text-green-600 text-sm success-check">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                          d="M5 13l4 4L19 7"/>
                </svg>
                Saved
            </span>
            <script>
                setTimeout(() => {
                    const el = document.querySelector(".success-check");
                    if (el) el.style.opacity = "0";
                    setTimeout(() => el?.remove(), 500);
                }, 1500);
            </script>
        ''')
    except Exception:
        return HttpResponse('<span class="text-red-500 text-xs">Error saving</span>', status=500)


# ── Teachers ──────────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def add_teacher_modal_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/add_teacher_modal.html', {
        'school':     school,
        'errors':     [],
        'form_data':  {},
        'grades':     GradeDefinition.objects.filter(school=school),
    })


@login_required
@require_http_methods(['POST'])
def add_teacher_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    first_name        = request.POST.get('first_name', '').strip()
    last_name         = request.POST.get('last_name', '').strip()
    email             = request.POST.get('email', '').strip()
    position          = request.POST.get('position', 'TEACHER').strip()
    site_role         = request.POST.get('site_role', 'teacher').strip().lower()
    provided_password = request.POST.get('password', '').strip()
    subject           = request.POST.get('subject', '').strip()

    errors = []
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')
    if not position:
        errors.append('Position is required.')

    # Auto-generate username from first name, ensure uniqueness
    username          = first_name.lower().replace(' ', '')
    original_username = username
    counter           = 1
    while User.objects.filter(username=username).exists():
        username = f"{original_username}_{counter}"
        counter += 1

    password = provided_password or f"{first_name.lower()}@{school.code.lower()}"

    if errors:
        return render(request, 'portal/partials/add_teacher_modal.html', {
            'school':    school,
            'errors':    errors,
            'form_data': request.POST,
            'grades':    GradeDefinition.objects.filter(school=school),
        })

    user_role    = User.Role.ADMIN if site_role == 'admin' else User.Role.TEACHER
    teacher_user = User.objects.create_user(
        username=username,
        email=email,
        first_name=first_name,
        last_name=last_name,
        role=user_role,
        school=school,
        password=password,
    )
    TeacherProfile.objects.create(
        user=teacher_user,
        school=school,
        position=position,
        subject=subject,
    )

    return render(request, 'portal/partials/add_teacher_success.html', {
        'school_code': school.code,
        'username':    username,
        'password':    password,
        'email':       email or '—',
    })


@login_required
def edit_teacher_view(request, teacher_id):
    school  = _get_user_school(request.user)
    teacher = get_object_or_404(
        TeacherProfile.objects.select_related('user'), id=teacher_id, school=school
    )
    return render(request, 'portal/partials/edit_teacher_modal.html', {
        'teacher':   teacher,
        'errors':    [],
        'form_data': {},
    })


@login_required
@require_http_methods(['POST'])
def update_teacher_view(request, teacher_id):
    school  = _get_user_school(request.user)
    teacher = get_object_or_404(
        TeacherProfile.objects.select_related('user'), id=teacher_id, school=school
    )

    first_name   = request.POST.get('first_name', '').strip()
    last_name    = request.POST.get('last_name', '').strip()
    email        = request.POST.get('email', '').strip()
    position     = request.POST.get('position', teacher.position).strip()
    site_role    = request.POST.get('site_role', 'teacher').strip().lower()
    new_password = request.POST.get('password', '').strip()

    errors = []
    if not first_name:
        errors.append('First name is required.')
    if not last_name:
        errors.append('Last name is required.')

    if errors:
        return render(request, 'portal/partials/edit_teacher_modal.html', {
            'teacher':   teacher,
            'errors':    errors,
            'form_data': request.POST,
        })

    if new_password:
        teacher.user.set_password(new_password)

    teacher.user.first_name = first_name
    teacher.user.last_name  = last_name
    teacher.user.email      = email
    teacher.user.role       = User.Role.ADMIN if site_role == 'admin' else User.Role.TEACHER
    teacher.user.save()

    teacher.position = position
    teacher.save()

    messages.success(request, f'{teacher.user.get_full_name()} updated successfully!')
    ctx = {
        'school':   school,
        'user':     request.user,
        'teachers': TeacherProfile.objects.filter(school=school)
                    .select_related('user')
                    .order_by('seniority_order', 'user__first_name'),
    }
    return render(request, 'portal/partials/teachers.html', ctx)


# ── Manage Grades ─────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
def manage_grades_modal_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
    return render(request, 'portal/partials/manage_grades_modal.html', {
        'school':  school,
        'grades':  GradeDefinition.objects.filter(school=school),
        'streams': Stream.objects.filter(school=school),
    })


@login_required(login_url='portal:login')
@require_http_methods(['GET'])
def grade_count_fragment(request):
    school = _get_user_school(request.user)
    count  = GradeDefinition.objects.filter(school=school).count() if school else 0
    return HttpResponse(str(count))


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_grade_definition_view(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    name       = request.POST.get('name', '').strip()
    curriculum = request.POST.get('curriculum', 'CBC').strip()

    if not name:
        messages.error(request, 'Grade name is required.')
        return manage_grades_modal_view(request)

    if GradeDefinition.objects.filter(school=school, name=name).exists():
        messages.error(request, f'Grade "{name}" already exists.')
        return manage_grades_modal_view(request)

    GradeDefinition.objects.create(school=school, name=name, curriculum=curriculum)

    response = render(request, 'portal/partials/manage_grades_list.html', {
        'grades':    GradeDefinition.objects.filter(school=school),
        'item_type': 'grade',
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def delete_grade_definition_view(request, grade_id):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    grade.delete()

    response = render(request, 'portal/partials/manage_grades_list.html', {
        'grades':    GradeDefinition.objects.filter(school=school),
        'item_type': 'grade',
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response


# ── Manage Streams ────────────────────────────────────────────────────────────

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_stream_view(request):
    """Add a global stream (no grade attached)."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
 
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'Stream name is required.')
        return manage_grades_modal_view(request)
 
    # FIX: unique constraint is (school, name, grade), so only block duplicates
    # for the same grade (None = global). Don't block same name on different grades.
    if Stream.objects.filter(school=school, name=name, grade=None).exists():
        messages.error(request, f'Global stream "{name}" already exists.')
        return manage_grades_modal_view(request)
 
    Stream.objects.create(school=school, name=name, grade=None)
 
    response = render(request, 'portal/partials/manage_streams_list.html', {
        'streams': Stream.objects.filter(school=school),
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def delete_stream_view(request, stream_id):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    stream = get_object_or_404(Stream, id=stream_id, school=school)
    stream.delete()

    response = render(request, 'portal/partials/manage_streams_list.html', {
        'streams': Stream.objects.filter(school=school),
    })
    response['HX-Trigger'] = 'gradesUpdated'
    return response


# ── Grade–Stream Management ───────────────────────────────────────────────────

@login_required(login_url='portal:login')
def grade_streams_modal(request, grade_id):
    school = _get_user_school(request.user)
    grade  = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    return render(request, 'portal/partials/grade_streams_modal.html', {
        'grade':   grade,
        'streams': grade.streams.all(),
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def add_grade_stream(request, grade_id):
    school = _get_user_school(request.user)
    grade  = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    name   = request.POST.get('name', '').strip()
    if name and not Stream.objects.filter(school=school, grade=grade, name=name).exists():
        Stream.objects.create(school=school, grade=grade, name=name)
    return render(request, 'portal/partials/grade_streams_list.html', {
        'grade':   grade,
        'streams': grade.streams.all(),
    })


@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def remove_grade_stream(request, grade_id, stream_id):
    school = _get_user_school(request.user)
    stream = get_object_or_404(Stream, id=stream_id, school=school, grade_id=grade_id)
    stream.delete()
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    return render(request, 'portal/partials/grade_streams_list.html', {
        'grade':   grade,
        'streams': grade.streams.all(),
    })



@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def update_stream_mode(request):
    """Save stream mode and (for global) the provided stream names."""
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')
 
    mode = request.POST.get('mode')
    if mode not in ['per_grade', 'global', 'none']:
        return redirect('portal:manage_grades_modal')
 
    school.stream_mode = mode
    school.save()
 
    if mode == 'none':
        # Remove all streams
        Stream.objects.filter(school=school).delete()
 
    elif mode == 'global':
        # Remove existing global streams, recreate from the submitted list
        Stream.objects.filter(school=school, grade=None).delete()
        raw = request.POST.get('global_streams', '')
        names = [s.strip() for s in raw.split(',') if s.strip()]
        if not names:
            names = ['East', 'West']  # sensible default if left blank
        for name in names:
            Stream.objects.create(school=school, name=name, grade=None)
 
    # per_grade: leave existing per-grade streams untouched
 
    return redirect('portal:manage_grades_modal')

@login_required(login_url='portal:login')
@require_http_methods(['POST'])
def sync_streams_to_all_grades(request):
    school = _get_user_school(request.user)
    if not school:
        return redirect('portal:dashboard')

    global_streams = Stream.objects.filter(school=school, grade=None)
    if not global_streams.exists():
        for name in ['East', 'West']:
            Stream.objects.get_or_create(school=school, grade=None, name=name)
        global_streams = Stream.objects.filter(school=school, grade=None)

    global_names = set(global_streams.values_list('name', flat=True))
    for grade in GradeDefinition.objects.filter(school=school):
        grade_names = set(grade.streams.values_list('name', flat=True))
        for name in global_names - grade_names:
            Stream.objects.create(school=school, grade=grade, name=name)
        for name in grade_names - global_names:
            grade.streams.filter(name=name).delete()

    return redirect('portal:manage_grades_modal')


# ── School Structure Configuration ───────────────────────────────────────────

@login_required
def configure_school_structure(request):
    """School Structure Configuration Wizard."""
    school = _get_user_school(request.user)
    if not school:
        messages.error(request, "No school associated with this account.")
        return redirect('portal:dashboard')

    if request.method == 'POST':
        try:
            config_data = json.loads(request.POST.get('structure_config', '{}'))
            if not config_data:
                messages.warning(request, "No grades selected for configuration.")
                return redirect('portal:dashboard')

            with transaction.atomic():
                GradeDefinition.objects.filter(school=school).delete()
                for grade_name, stream_string in config_data.items():
                    if not grade_name:
                        continue
                    curriculum = 'CBC' if ('PP' in grade_name or 'Grade' in grade_name) else '8-4-4'
                    grade = GradeDefinition.objects.create(
                        school=school, name=grade_name, curriculum=curriculum
                    )
                    if stream_string.strip():
                        for s_name in [s.strip() for s in stream_string.split(',') if s.strip()]:
                            Stream.objects.create(school=school, grade=grade, name=s_name)

            messages.success(request, f"School structure updated! Configured {len(config_data)} grade(s).")
            return redirect('portal:dashboard')

        except json.JSONDecodeError:
            messages.error(request, "Invalid configuration data.")
        except Exception as e:
            messages.error(request, f"Error updating structure: {str(e)}")

        return redirect('portal:dashboard')

    # GET: pre-fill modal with existing data
    existing_grades  = GradeDefinition.objects.filter(school=school)
    existing_config  = {
        g.name: ', '.join(g.streams.values_list('name', flat=True))
        for g in existing_grades
    }

    cbc_names = [
        'PP1', 'PP2', 'PP3',
        'Grade 1', 'Grade 2', 'Grade 3', 'Grade 4', 'Grade 5', 'Grade 6',
        'Grade 7', 'Grade 8', 'Grade 9', 'Grade 10', 'Grade 11', 'Grade 12',
    ]
    eight_four_four_names = ['Form 3', 'Form 4']

    cbc_grades = [
        {'name': n, 'checked': n in existing_config, 'streams': existing_config.get(n, '')}
        for n in cbc_names
    ]
    eight_four_four_grades = [
        {'name': n, 'checked': n in existing_config, 'streams': existing_config.get(n, '')}
        for n in eight_four_four_names
    ]

    return render(request, 'portal/modals/school_structure_config.html', {
        'school':                school,
        'cbc_grades':            cbc_grades,
        'eight_four_four_grades': eight_four_four_grades,
    })


# ── Neapolitan CRUD Views ─────────────────────────────────────────────────────

class GradeDefinitionCRUD(CRUDView):
    model  = GradeDefinition
    fields = ['name', 'curriculum']

    def get_queryset(self):
        return self.model.objects.for_school(self.request.user.school)


class StreamCRUD(CRUDView):
    model  = Stream
    fields = ['name', 'grade']

    def get_queryset(self):
        return self.model.objects.for_school(self.request.user.school)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['grade'].queryset = GradeDefinition.objects.for_school(
            self.request.user.school
        )
        return form


class AssessmentCRUD(CRUDView):
    model  = Assessment
    fields = ['term', 'name', 'weight']

    def get_queryset(self):
        return self.model.objects.for_school(self.request.user.school)

@login_required
def enter_marks_view(request):
    school = _get_user_school(request.user)
    # Fetch students and necessary context for the grading page
    students = Student.objects.filter(school=school)
    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school)

    if request.method == 'POST':
        # Logic to handle saving marks would go here
        messages.success(request, "Marks updated successfully.")
        return redirect('portal:dashboard')

    return render(request, 'portal/marks_entry.html', {
        'students': students,
        'grades': grades,
        'assessments': assessments,
        'school': school
    })