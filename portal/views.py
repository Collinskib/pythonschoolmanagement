import random
import string

from django.shortcuts import get_object_or_404, render, redirect
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required
from django.urls import reverse_lazy
from .models import School, GradeDefinition, StreamDefinition, Student, TeacherProfile, User

# --- AUTHENTICATION VIEWS ---

from django.contrib.auth import authenticate, login
from django.contrib import messages
from django.contrib.auth import authenticate, login

class CustomLoginView(LoginView):
    template_name = 'portal/login.html'

    def form_valid(self, form):
        school_code = self.request.POST.get('school_code', '').upper()
        username = form.cleaned_data.get('username')
        password = form.cleaned_data.get('password')
        
        user = authenticate(self.request, username=username, password=password)
        
        if user is not None:
            # Check if the user belongs to the school code they typed in
            if user.school and user.school.code == school_code:
                login(self.request, user)
                return redirect(self.get_success_url())
            else:
                messages.error(self.request, "Access Denied: School code does not match account.")
                return self.form_invalid(form)
        
        return super().form_valid(form)

class CustomLogoutView(LogoutView):
    next_page = 'portal:login'

def generate_temp_password(length=10):
    """Generates a secure-ish random temporary password."""
    characters = string.ascii_letters + string.digits + "@#$%"
    return ''.join(random.choice(characters) for i in range(length))
from django.http import HttpResponse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.lib.units import inch

from django.contrib.auth import update_session_auth_hash

@login_required
def admin_profile(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
    
    context = {
        'school': request.user.school,
        'user': request.user
    }

    if request.method == 'POST':
        new_username = request.POST.get('username')
        new_password = request.POST.get('password')
        
        if new_username:
            request.user.username = new_username
        
        if new_password:
            request.user.set_password(new_password)
            request.user.save()
            update_session_auth_hash(request, request.user)
        else:
            request.user.save()
            
        messages.success(request, "Credentials updated successfully!")
        
        # Pass the plain password to context just for this once to allow PDF download/copy
        context['new_password'] = new_password
        context['updated'] = True
        return render(request, 'portal/admin_profile.html', context)

    return render(request, 'portal/admin_profile.html', context)

@login_required
def download_credentials(request):
    # If parameters are provided, use them (fallback for setup success)
    # Otherwise use current user info
    username = request.GET.get('u') or request.user.username
    password = request.GET.get('p') or "********"
    school_name = request.GET.get('s') or (request.user.school.name if request.user.school else "SmartSchool")
    school_code = request.GET.get('c') or (request.user.school.code if request.user.school else "N/A")

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{school_code}_credentials.pdf"'

    p = canvas.Canvas(response, pagesize=letter)
    width, height = letter

    # Header
    p.setFont("Helvetica-Bold", 24)
    p.drawCentredString(width / 2, height - 1 * inch, "SmartSchool Management System")
    
    p.setFont("Helvetica", 12)
    p.drawCentredString(width / 2, height - 1.3 * inch, "Official Administrative Credentials")
    
    p.line(1 * inch, height - 1.5 * inch, width - 1 * inch, height - 1.5 * inch)

    # Content Box
    p.setFont("Helvetica-Bold", 14)
    p.drawString(1.2 * inch, height - 2.2 * inch, f"School Name: {school_name}")
    p.drawString(1.2 * inch, height - 2.5 * inch, f"School Code: {school_code}")
    
    p.setStrokeColor(colors.lightgrey)
    p.rect(1 * inch, height - 4 * inch, width - 2 * inch, 1.2 * inch)
    
    p.setFont("Helvetica-Bold", 12)
    p.drawString(1.5 * inch, height - 3.2 * inch, "ADMINISTRATOR LOGIN DETAILS")
    
    p.setFont("Helvetica", 11)
    p.drawString(1.5 * inch, height - 3.5 * inch, f"Username: {username}")
    p.drawString(1.5 * inch, height - 3.7 * inch, f"Temporary Password: {password}")

    # Instructions
    p.setFont("Helvetica-Oblique", 10)
    p.drawString(1 * inch, height - 4.5 * inch, "IMPORTANT INSTRUCTIONS:")
    
    instructions = [
        "1. Go to the login page of the SmartSchool portal.",
        f"2. Enter your School Code: {school_code}",
        "3. Enter the Username and Password provided above.",
        "4. After logging in, we recommend changing your password in the profile settings.",
        "5. Keep this document safe. It contains sensitive access information."
    ]
    
    y = height - 4.8 * inch
    for line in instructions:
        p.drawString(1.2 * inch, y, line)
        y -= 0.2 * inch

    # Footer
    p.setFont("Helvetica", 8)
    p.drawCentredString(width / 2, 0.5 * inch, "© 2026 SmartSchool Management System - Kenyan Excellence in Education")

    p.showPage()
    p.save()
    return response

@login_required
def school_setup(request):
    user = request.user
    # 1. If setup is already fully complete, go to dashboard
    if user.school and user.has_completed_setup:
        return redirect('portal:dashboard')
    
    # 2. If they have a school but haven't 'completed' setup (the PDF/Success page phase)
    if user.school and not user.has_completed_setup:
        school = user.school
        
        # If the user logging in IS the generated local admin, they clearly have their credentials
        if user.username == school.temp_admin_username:
            user.has_completed_setup = True
            user.save()
            return redirect('portal:dashboard')

        # Otherwise (e.g. Google user who just finished the form), show the success page
        if school.temp_admin_username and school.temp_admin_password:
            return render(request, 'portal/setup_success.html', {
                'username': school.temp_admin_username,
                'password': school.temp_admin_password,
                'school_name': school.name,
                'school_code': school.code
            })
        
        # Fallback: If they have a school but no temp credentials exist, 
        # it means setup was already finished by someone.
        user.has_completed_setup = True
        user.save()
        return redirect('portal:dashboard')

    if request.method == 'POST':
        school_name = request.POST.get('school_name')
        school_code = request.POST.get('school_code').upper()

        # 3. Create the School
        new_school = School.objects.create(
            name=school_name,
            code=school_code
        )

        # 4. Generate Credentials
        prefix = "".join([word[0] for word in school_name.split()]).upper()
        generated_username = f"{prefix}{random.randint(1000, 9999)}"
        temp_password = generate_temp_password()
        
        # Store them temporarily in the school object
        new_school.temp_admin_username = generated_username
        new_school.temp_admin_password = temp_password
        new_school.save()

        # 5. Create the Local Admin User
        new_admin = User.objects.create_user(
            username=generated_username,
            password=temp_password,
            email=request.user.email,
            school=new_school
        )
        new_admin.role = 'ADMIN'
        new_admin.is_staff = True
        new_admin.has_completed_setup = True  # This user is ready to go!
        new_admin.save()
        
        # 6. Link CURRENT Google user to the school as an admin too
        # This allows them to resume/see the success page if interrupted
        request.user.school = new_school
        request.user.role = 'ADMIN'
        request.user.has_completed_setup = False # Explicitly false until they click 'Enter'
        request.user.save()

        return render(request, 'portal/setup_success.html', {
            'username': generated_username,
            'password': temp_password,
            'school_name': school_name,
            'school_code': school_code
        })

    return render(request, 'portal/setup_school.html')

@login_required
def complete_setup(request):
    """Finalizes setup, clears temp credentials, and moves to dashboard."""
    if request.user.school:
        user = request.user
        school = user.school
        
        # Mark setup as complete for this user
        user.has_completed_setup = True
        user.save()
        
        # Clear sensitive temp info from school
        school.temp_admin_username = None
        school.temp_admin_password = None
        school.save()
        
    return redirect('portal:dashboard')

@login_required
def dashboard_view(request):
    user = request.user
    school = user.school

    # Safety check: if no school is linked, force setup
    if not school:
        if user.role == User.Role.ADMIN:
            return redirect('portal:school_setup')
        else:
            messages.error(request, "Access Denied: Your account is not linked to any school.")
            return redirect('portal:login')
    
    # If setup not finished (never clicked 'Enter Dashboard'), send them back to credentials
    if not user.has_completed_setup:
        # Only redirect to setup if they are an admin AND there are credentials still to be shown
        if user.role == User.Role.ADMIN and school.temp_admin_username:
            return redirect('portal:school_setup')
        else:
            # For everyone else (teachers, or if admin setup is cleared), mark as complete
            user.has_completed_setup = True
            user.save()

    # If the school is an empty shell (no grades), send Admin to Step 1
    if user.role == User.Role.ADMIN:
        if not GradeDefinition.objects.filter(school=school).exists():
            messages.info(request, "Welcome! Let's start by defining which grades are in your school.")
            return redirect('portal:structure')

    # Data for the Summary Cards
    student_count = Student.objects.filter(school=school).count()
    teacher_count = TeacherProfile.objects.filter(school=school).count()
    grade_count = GradeDefinition.objects.filter(school=school).count()
    
    # Context for the UI
    context = {
        'school': school,
        'student_count': student_count,
        'teacher_count': teacher_count,
        'grade_count': grade_count,
        'is_admin': user.role == User.Role.ADMIN,
        # Get recent students added to this school
        'recent_students': Student.objects.filter(school=school).order_by('-id')[:5],
    }

    return render(request, 'portal/dashboards/dashboard_main.html', context)

@login_required
def student_list(request):
    students = Student.objects.filter(school=request.user.school)
    return render(request, 'portal/students/student_list.html', {'students': students})
# portal/views.py
@login_required
def add_teacher(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    if request.method == 'POST':
        f_name = request.POST.get('first_name')
        l_name = request.POST.get('last_name')
        school = request.user.school
        
        # 1. Create the base User
        # Format: firstname.lastname@schoolcode
        username = f"{f_name.lower()}.{l_name.lower()}@{school.code.lower()}"
        
        # 2. Check for username collisions
        if User.objects.filter(username=username).exists():
            username = f"{f_name.lower()}{random.randint(10,99)}@{school.code.lower()}"

        new_user = User.objects.create(
            username=username,
            first_name=f_name,
            last_name=l_name,
            school=school,
            role=User.Role.TEACHER
        )
        
        # 3. SET THE DEFAULT PASSWORD: SchoolName2026
        # We strip spaces from the school name to keep it simple
        clean_school_name = school.name.replace(" ", "")
        default_password = f"{clean_school_name}2026"
        new_user.set_password(default_password)
        new_user.save()
        
        # 4. Create the Profile
        TeacherProfile.objects.create(
            user=new_user,
            school=school,
            first_name=f_name,
            last_name=l_name,
            must_change_password=True # Forces them to set a private one on first login
        )
        
        messages.success(request, f"Teacher {f_name} added! Login: {username} | Password: {default_password}")
        return redirect('portal:teacher_list')

    return render(request, 'portal/teachers/add_teacher.html')

def add_student(request):
    school = request.user.school
    # Fetch grades and pre-fetch their related streams to save database hits
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')

    if request.method == 'POST':
        stream_id = request.POST.get('stream')
        # Since the stream belongs to a grade, we can get the grade automatically
        selected_stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        
        Student.objects.create(
            first_name=request.POST.get('first_name'),
            last_name=request.POST.get('last_name'),
            admission_number=request.POST.get('admission_number'),
            grade=selected_stream.grade, # Auto-assign the correct grade
            stream=selected_stream,
            school=school
        )
        return redirect('portal:student_list')

    return render(request, 'portal/students/add_student_form.html', {'grades': grades})

@login_required
def teacher_list(request):
    teachers = TeacherProfile.objects.filter(school=request.user.school)
    return render(request, 'portal/teachers/teacher_list.html', {'teachers': teachers})

@login_required
def student_list(request):
    # Only show students from the current user's school
    students = Student.objects.filter(school=request.user.school)
    return render(request, 'portal/students/student_list.html', {'students': students})

@login_required
def structure_view(request):
    grades = GradeDefinition.objects.filter(school=request.user.school).prefetch_related('streams')
    return render(request, 'portal/structure.html', {'grades': grades})

@login_required
def initialize_standard_structure(request):
    """Selective initialization of standard Kenyan grades."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    standard_grades = [
        "PP1", "PP2", 
        "Grade 1", "Grade 2", "Grade 3", "Grade 4", "Grade 5", "Grade 6",
        "Grade 7", "Grade 8", "Grade 9", "Grade 10", "Grade 11", "Grade 12",
        "Form 3", "Form 4"
    ]
    
    if request.method == 'POST':
        selected_names = request.POST.getlist('selected_grades')
        school = request.user.school
        
        # 1. Create/Ensure selected ones exist
        for index, name in enumerate(standard_grades):
            if name in selected_names:
                GradeDefinition.objects.get_or_create(
                    name=name, 
                    school=school,
                    defaults={'sequence': index}
                )
        
        # 2. Remove ones that were deselected (Sync)
        # We only delete if it was a standard grade that is now unselected
        GradeDefinition.objects.filter(
            school=school, 
            name__in=standard_grades
        ).exclude(name__in=selected_names).delete()
        
        messages.success(request, "School structure updated successfully.")
        return redirect('portal:structure')

    # For GET: show which ones already exist
    existing_grades = GradeDefinition.objects.filter(school=request.user.school).values_list('name', flat=True)
    
    return render(request, 'portal/init_structure.html', {
        'standard_grades': standard_grades,
        'existing_grades': existing_grades
    })

@login_required
def add_stream(request):
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        grade_id = request.POST.get('grade_id')
        stream_name = request.POST.get('stream_name')
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=request.user.school)
        
        if stream_name:
            StreamDefinition.objects.get_or_create(
                name=stream_name,
                grade=grade,
                school=request.user.school
            )
            messages.success(request, f"Stream '{stream_name}' added to {grade.name}")
            
    return redirect('portal:structure')

@login_required
def bulk_manage_streams(request):
    """Genius bulk stream creation: apply pattern to multiple grades."""
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        grade_ids = request.POST.getlist('selected_grades')
        stream_pattern = request.POST.get('stream_pattern') # e.g., "East, West, North"
        
        if not grade_ids or not stream_pattern:
            messages.error(request, "Select grades and provide a stream pattern (comma separated).")
            return redirect('portal:structure')
            
        streams = [s.strip() for s in stream_pattern.split(',') if s.strip()]
        
        for g_id in grade_ids:
            grade = GradeDefinition.objects.get(id=g_id, school=request.user.school)
            for s_name in streams:
                StreamDefinition.objects.get_or_create(
                    name=s_name,
                    grade=grade,
                    school=request.user.school
                )
        
        messages.success(request, f"Applied pattern '{stream_pattern}' to {len(grade_ids)} grades.")
    
    return redirect('portal:structure')

@login_required
def delete_stream(request, stream_id):
    if request.user.role == User.Role.ADMIN:
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=request.user.school)
        grade_name = stream.grade.name
        stream.delete()
        messages.success(request, f"Stream removed from {grade_name}.")
    return redirect('portal:structure')

@login_required
def delete_grade(request, grade_id):
    if request.user.role == User.Role.ADMIN:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=request.user.school)
        name = grade.name
        grade.delete()
        messages.success(request, f"Grade '{name}' and all its streams have been removed.")
    return redirect('portal:structure')

from .models import Assessment

@login_required
def assessment_settings(request):
    school = request.user.school
    assessments = Assessment.objects.filter(school=school).order_by('-created_at')
    grades = GradeDefinition.objects.filter(school=school)

    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        name = request.POST.get('name')
        eval_type = request.POST.get('type') # ALL or SPECIFIC
        selected_grades = request.POST.getlist('grades')

        assessment = Assessment.objects.create(
            name=name,
            type=eval_type,
            school=school
        )

        if eval_type == Assessment.Type.SPECIFIC_CLASSES:
            assessment.applicable_grades.set(selected_grades)
        
        messages.success(request, f"Assessment '{name}' has been configured.")
        return redirect('portal:assessment_settings')

    return render(request, 'portal/assessment_settings.html', {
        'assessments': assessments,
        'grades': grades,
        'types': Assessment.Type.choices
    })

@login_required
def delete_assessment(request, assessment_id):
    if request.user.role == User.Role.ADMIN:
        assessment = get_object_or_404(Assessment, id=assessment_id, school=request.user.school)
        name = assessment.name
        assessment.delete()
        messages.success(request, f"Assessment '{name}' deleted.")
    return redirect('portal:assessment_settings')

# Add empty functions for the rest to avoid errors
def marks_entry(request): return redirect('portal:dashboard')
def generate_reports(request): return redirect('portal:dashboard')
def branding_setup(request): return redirect('portal:dashboard')