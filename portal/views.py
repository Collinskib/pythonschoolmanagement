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

def download_credentials(request):
    username = request.GET.get('u')
    password = request.GET.get('p')
    school_name = request.GET.get('s')
    school_code = request.GET.get('c')

    if not all([username, password, school_name, school_code]):
        return HttpResponse("Missing information", status=400)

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
    # 1. If setup is already fully complete, go to dashboard
    if request.user.school and request.user.has_completed_setup:
        return redirect('portal:dashboard')
    
    # 2. If they have a school but haven't 'completed' setup (power outage case)
    if request.user.school and not request.user.has_completed_setup:
        school = request.user.school
        if school.temp_admin_username and school.temp_admin_password:
            return render(request, 'portal/setup_success.html', {
                'username': school.temp_admin_username,
                'password': school.temp_admin_password,
                'school_name': school.name,
                'school_code': school.code
            })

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
        return redirect('portal:school_setup')
    
    # If setup not finished (never clicked 'Enter Dashboard'), send them back to credentials
    if not user.has_completed_setup:
        return redirect('portal:school_setup')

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
        
        created_count = 0
        for index, name in enumerate(standard_grades):
            if name in selected_names:
                obj, created = GradeDefinition.objects.get_or_create(
                    name=name, 
                    school=school,
                    defaults={'sequence': index}
                )
                if created: created_count += 1
        
        messages.success(request, f"Successfully initialized {created_count} grades for your school.")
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

# Add empty functions for the rest to avoid errors
def marks_entry(request): return redirect('portal:dashboard')
def generate_reports(request): return redirect('portal:dashboard')
def branding_setup(request): return redirect('portal:dashboard')