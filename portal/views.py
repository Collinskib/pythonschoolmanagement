import random

from django.shortcuts import get_object_or_404, render, redirect
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required
from django.urls import reverse_lazy
from .models import School, GradeDefinition, Student, TeacherProfile, User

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

# --- ONBOARDING & REGISTRATION ---
@login_required
def school_setup(request):
    if request.user.school:
        return redirect('portal:dashboard')

    if request.method == 'POST':
        school_name = request.POST.get('school_name')
        school_code = request.POST.get('school_code').upper().replace(" ", "")
        admin_first_name = request.POST.get('admin_first_name')
        admin_last_name = request.POST.get('admin_last_name')
        
        # 1. Validation
        if School.objects.filter(code=school_code).exists():
            messages.error(request, "School code already exists. Please choose a unique one.")
            return render(request, 'portal/registration/setup_school.html')

        # 2. Create the School
        new_school = School.objects.create(name=school_name, code=school_code)

        # 3. Update the Admin User details
        user = request.user
        user.school = new_school
        user.first_name = admin_first_name
        user.last_name = admin_last_name
        user.role = User.Role.ADMIN
        
        # Generate the admin's professional username (e.g. collins@kissawai)
        user.username = f"{admin_first_name.lower()}@{school_code.lower()}"
        
        # Set a temporary password so they can use the manual login form
        # They can change this later in settings
        temp_password = f"{admin_first_name}123" 
        user.set_password(temp_password)
        user.save()

        # 4. Create the Teacher Profile for the Admin
        # This ensures the Admin appears in staff lists and can be a class teacher
        TeacherProfile.objects.create(
            user=user,
            school=new_school,
            first_name=admin_first_name,
            last_name=admin_last_name,
            is_class_teacher=True, # Admins are usually senior teachers
            must_change_password=False # They just set it
        )

        messages.success(request, f"Success! You can now log in as {user.username} with password {temp_password}")
        return redirect('portal:dashboard')
        
    return render(request, 'portal/registration/setup_school.html')

@login_required
def reset_teacher_password(request, teacher_id):
    # Only allow Admins to reset passwords
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=request.user.school)
    
    # Reset to a predictable default
    default_pw = f"{teacher.first_name}@{teacher.school.code}"
    teacher.user.set_password(default_pw)
    teacher.must_change_password = True
    teacher.user.save()
    teacher.save()
    
    messages.success(request, f"Password for {teacher.first_name} reset to: {default_pw}")
    return redirect('portal:teacher_list')

@login_required
def dashboard_view(request):
    user = request.user
    school = user.school

    # Safety check: if no school is linked, force setup
    if not school:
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
    grades = GradeDefinition.objects.filter(school=request.user.school)
    return render(request, 'portal/structure.html', {'grades': grades})

# Add empty functions for the rest to avoid errors
def add_grade_definition(request): return redirect('portal:dashboard')
def add_student(request): return redirect('portal:dashboard')
def add_teacher(request): return redirect('portal:dashboard')
def marks_entry(request): return redirect('portal:dashboard')
def generate_reports(request): return redirect('portal:dashboard')
def branding_setup(request): return redirect('portal:dashboard')