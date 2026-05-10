import random
import string

from django.http import JsonResponse, HttpResponse, HttpResponseForbidden
from django.db.models import Q, Avg, Sum, Count
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required
from django.urls import reverse_lazy, reverse
from .models import (
    School, GradeDefinition, StreamDefinition, Student, 
    TeacherProfile, User, Subject, Mark, Assessment, SchoolBranding,
    SubjectAssignment, GradeCategory, Book, BookCategory, Borrowing,
    FeeCategory, FeeStructure, StudentFee, Transaction,
    TimetablePeriod, TimetableEntry, Location, TeacherAvailability
)

# ----------------------------------------------------------------------
# 11. Library Management Views
# ----------------------------------------------------------------------

@login_required
def library_dashboard(request):
    school = request.user.school
    
    # Update overdue statuses
    from django.utils import timezone
    Borrowing.objects.filter(
        school=school, 
        status=Borrowing.Status.ISSUED, 
        due_date__lt=timezone.now().date()
    ).update(status=Borrowing.Status.OVERDUE)

    book_count = Book.objects.filter(school=school).count()
    borrowed_count = Borrowing.objects.filter(school=school, status=Borrowing.Status.ISSUED).count()
    overdue_count = Borrowing.objects.filter(school=school, status=Borrowing.Status.OVERDUE).count()
    categories = BookCategory.objects.filter(school=school)
    
    recent_borrowings = Borrowing.objects.filter(school=school).order_by('-issue_date')[:10]
    
    context = {
        'book_count': book_count,
        'borrowed_count': borrowed_count,
        'overdue_count': overdue_count,
        'categories': categories,
        'recent_borrowings': recent_borrowings,
    }
    return render(request, 'portal/library/dashboard.html', context)

@login_required
def book_list(request):
    school = request.user.school
    books = Book.objects.filter(school=school).select_related('category')
    
    search_query = request.GET.get('search', '')
    if search_query:
        books = books.filter(
            Q(title__icontains=search_query) |
            Q(author__icontains=search_query) |
            Q(isbn__icontains=search_query)
        )
    
    category_id = request.GET.get('category')
    if category_id:
        books = books.filter(category_id=category_id)
        
    categories = BookCategory.objects.filter(school=school)
    
    return render(request, 'portal/library/book_list.html', {
        'books': books,
        'categories': categories,
        'search_query': search_query,
        'selected_category': category_id,
    })

@login_required
def add_book(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:library_dashboard')
        
    school = request.user.school
    categories = BookCategory.objects.filter(school=school)
    
    if request.method == 'POST':
        title = request.POST.get('title')
        author = request.POST.get('author')
        isbn = request.POST.get('isbn')
        category_id = request.POST.get('category')
        total_copies = int(request.POST.get('total_copies', 1))
        location = request.POST.get('location')
        
        category = None
        if category_id:
            category = get_object_or_404(BookCategory, id=category_id, school=school)
            
        Book.objects.create(
            school=school,
            title=title,
            author=author,
            isbn=isbn,
            category=category,
            total_copies=total_copies,
            available_copies=total_copies,
            location=location
        )
        messages.success(request, f"Book '{title}' added successfully.")
        return redirect('portal:book_list')
        
    return render(request, 'portal/library/add_book.html', {'categories': categories})

@login_required
def edit_book(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:library_dashboard')
        
    school = request.user.school
    book = get_object_or_404(Book, pk=pk, school=school)
    categories = BookCategory.objects.filter(school=school)
    
    if request.method == 'POST':
        book.title = request.POST.get('title')
        book.author = request.POST.get('author')
        book.isbn = request.POST.get('isbn')
        category_id = request.POST.get('category')
        
        old_total = book.total_copies
        new_total = int(request.POST.get('total_copies', 1))
        diff = new_total - old_total
        
        book.total_copies = new_total
        book.available_copies += diff # Adjust available copies based on change in total
        book.location = request.POST.get('location')
        
        if category_id:
            book.category = get_object_or_404(BookCategory, id=category_id, school=school)
        else:
            book.category = None
            
        book.save()
        messages.success(request, f"Book '{book.title}' updated successfully.")
        return redirect('portal:book_list')
        
    return render(request, 'portal/library/edit_book.html', {
        'book': book,
        'categories': categories
    })

@login_required
def delete_book(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:library_dashboard')
        
    book = get_object_or_404(Book, pk=pk, school=request.user.school)
    title = book.title
    book.delete()
    messages.success(request, f"Book '{title}' deleted.")
    return redirect('portal:book_list')

@login_required
def manage_categories(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:library_dashboard')
        
    school = request.user.school
    categories = BookCategory.objects.filter(school=school)
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description')
        
        BookCategory.objects.create(
            school=school,
            name=name,
            description=description
        )
        messages.success(request, f"Category '{name}' created.")
        return redirect('portal:manage_categories')
        
    return render(request, 'portal/library/categories.html', {'categories': categories})

@login_required
def issue_book(request):
    school = request.user.school
    books = Book.objects.filter(school=school, available_copies__gt=0)
    students = Student.objects.filter(school=school)
    teachers = TeacherProfile.objects.filter(school=school)
    grades = GradeDefinition.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    
    if request.method == 'POST':
        book_id = request.POST.get('book')
        borrower_type = request.POST.get('borrower_type') # 'student' or 'teacher'
        borrower_id = request.POST.get('borrower_id')
        due_date = request.POST.get('due_date')
        
        book = get_object_or_404(Book, id=book_id, school=school)

        if not borrower_id:
            messages.error(request, "Please select a borrower.")
            return redirect('portal:issue_book')
        
        borrowing = Borrowing(
            school=school,
            book=book,
            due_date=due_date
        )
        
        if borrower_type == 'student':
            borrowing.student = get_object_or_404(Student, id=borrower_id, school=school)
        else:
            borrowing.teacher = get_object_or_404(TeacherProfile, id=borrower_id, school=school)
            
        borrowing.save()
        
        # Update book availability
        book.available_copies -= 1
        book.save()
        
        messages.success(request, f"Book '{book.title}' issued successfully.")
        return redirect('portal:borrowing_list')
        
    return render(request, 'portal/library/issue_book.html', {
        'books': books,
        'students': students,
        'teachers': teachers,
        'grades': grades,
        'streams': streams
    })

@login_required
def get_filtered_students(request):
    school = request.user.school
    grade_id = request.GET.get('grade_filter')
    stream_id = request.GET.get('stream_filter')
    
    students = Student.objects.filter(school=school)
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
        
    return render(request, 'portal/library/partials/student_options.html', {'students': students})

def sitemap(request):
    """Simple dynamic sitemap for public pages."""
    from django.urls import reverse
    base_url = f"{request.scheme}://{request.get_host()}"
    urls = [
        base_url + reverse('portal:landing'),
        base_url + reverse('portal:about'),
        base_url + reverse('portal:login'),
    ]
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    for url in urls:
        xml += f'  <url>\n    <loc>{url}</loc>\n  </url>\n'
    xml += '</urlset>'
    return HttpResponse(xml, content_type="application/xml")

@login_required
def borrowing_list(request):
    school = request.user.school
    
    # Update overdue statuses
    from django.utils import timezone
    Borrowing.objects.filter(
        school=school, 
        status=Borrowing.Status.ISSUED, 
        due_date__lt=timezone.now().date()
    ).update(status=Borrowing.Status.OVERDUE)

    borrowings = Borrowing.objects.filter(school=school).order_by('-issue_date')
    
    status_filter = request.GET.get('status')
    if status_filter:
        borrowings = borrowings.filter(status=status_filter)
        
    return render(request, 'portal/library/borrowing_list.html', {
        'borrowings': borrowings,
        'status_choices': Borrowing.Status.choices,
        'selected_status': status_filter
    })

@login_required
def return_book(request, pk):
    borrowing = get_object_or_404(Borrowing, pk=pk, school=request.user.school)
    if borrowing.status == Borrowing.Status.ISSUED or borrowing.status == Borrowing.Status.OVERDUE:
        borrowing.status = Borrowing.Status.RETURNED
        from django.utils import timezone
        borrowing.return_date = timezone.now().date()
        borrowing.save()
        
        # Update book availability
        book = borrowing.book
        book.available_copies += 1
        book.save()
        
        messages.success(request, f"Book '{book.title}' returned successfully.")
        
    return redirect('portal:borrowing_list')

# ----------------------------------------------------------------------
# 12. Financial Management Views
# ----------------------------------------------------------------------

@login_required
def finance_dashboard(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    school = request.user.school
    total_expected = StudentFee.objects.filter(school=school).aggregate(Sum('amount_due'))['amount_due__sum'] or 0
    total_collected = Transaction.objects.filter(school=school).aggregate(Sum('amount'))['amount__sum'] or 0
    total_pending = total_expected - total_collected
    
    recent_transactions = Transaction.objects.filter(school=school).select_related('student_fee__student').order_by('-date')[:10]
    fee_categories = FeeCategory.objects.filter(school=school)
    
    context = {
        'total_expected': total_expected,
        'total_collected': total_collected,
        'total_pending': total_pending,
        'recent_transactions': recent_transactions,
        'fee_categories': fee_categories,
    }
    return render(request, 'portal/finance/dashboard.html', context)

@login_required
def fee_categories(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
    
    school = request.user.school
    categories = FeeCategory.objects.filter(school=school)
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description')
        FeeCategory.objects.create(school=school, name=name, description=description)
        messages.success(request, f"Fee category '{name}' created.")
        return redirect('portal:fee_categories')
        
    return render(request, 'portal/finance/categories.html', {'categories': categories})

@login_required
def fee_structure(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    school = request.user.school
    structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade')
    categories = FeeCategory.objects.filter(school=school)
    grades = GradeDefinition.objects.filter(school=school)
    
    if request.method == 'POST':
        category_id = request.POST.get('category')
        grade_id = request.POST.get('grade')
        amount = request.POST.get('amount')
        term = request.POST.get('term')
        
        category = get_object_or_404(FeeCategory, id=category_id, school=school)
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        
        FeeStructure.objects.create(
            school=school,
            category=category,
            grade=grade,
            amount=amount,
            term=term
        )
        messages.success(request, f"Fee structure created for {grade.name}.")
        return redirect('portal:fee_structure')
        
    return render(request, 'portal/finance/structure.html', {
        'structures': structures,
        'categories': categories,
        'grades': grades
    })

@login_required
def assign_fees_bulk(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade')
    
    if request.method == 'POST':
        grade_id = request.POST.get('grade')
        structure_id = request.POST.get('structure')
        
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        structure = get_object_or_404(FeeStructure, id=structure_id, school=school)
        
        students = Student.objects.filter(school=school, grade=grade)
        count = 0
        for student in students:
            # Avoid duplicate assignments
            if not StudentFee.objects.filter(student=student, fee_structure=structure).exists():
                StudentFee.objects.create(
                    school=school,
                    student=student,
                    fee_structure=structure,
                    amount_due=structure.amount
                )
                count += 1
        
        messages.success(request, f"Assigned fees to {count} students in {grade.name}.")
        return redirect('portal:finance_dashboard')
        
    return render(request, 'portal/finance/assign_bulk.html', {
        'grades': grades,
        'structures': structures
    })

@login_required
def student_finance_detail(request, student_id):
    school = request.user.school
    student = get_object_or_404(Student, id=student_id, school=school)
    fees = StudentFee.objects.filter(student=student).select_related('fee_structure__category')
    transactions = Transaction.objects.filter(student_fee__student=student).order_by('-date')
    
    return render(request, 'portal/finance/student_detail.html', {
        'student': student,
        'fees': fees,
        'transactions': transactions,
        'payment_methods': Transaction.Method.choices
    })

@login_required
def record_payment(request):
    if request.method == 'POST':
        school = request.user.school
        student_fee_id = request.POST.get('student_fee_id')
        amount = request.POST.get('amount')
        method = request.POST.get('method')
        reference = request.POST.get('reference')
        
        student_fee = get_object_or_404(StudentFee, id=student_fee_id, school=school)
        
        Transaction.objects.create(
            school=school,
            student_fee=student_fee,
            amount=amount,
            method=method,
            reference=reference
        )
        messages.success(request, f"Payment of {amount} recorded for {student_fee.student.first_name}.")
        return redirect('portal:student_finance_detail', student_id=student_fee.student.id)
    return redirect('portal:finance_dashboard')

# ----------------------------------------------------------------------
# 13. Public Pages
# ----------------------------------------------------------------------

def landing_page(request):
    if request.user.is_authenticated:
        return redirect('portal:dashboard')
    return render(request, 'portal/public/landing.html')

def about_page(request):
    return render(request, 'portal/public/about.html')

@login_required
def subject_teachers_setup(request):
    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    assignments = SubjectAssignment.objects.filter(school=school).select_related('teacher', 'subject', 'stream__grade')
    
    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        subject_id = request.POST.get('subject_id')
        stream_id = request.POST.get('stream_id')
        
        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        
        SubjectAssignment.objects.update_or_create(
            subject=subject,
            stream=stream,
            school=school,
            defaults={'teacher': teacher}
        )
        messages.success(request, f"Assigned {teacher.first_name} to {subject.name} in {stream.grade.name} {stream.name}")
        return redirect('portal:subject_teachers_setup')
        
    return render(request, 'portal/reports/subject_teachers.html', {
        'teachers': teachers,
        'subjects': subjects,
        'streams': streams,
        'assignments': assignments
    })

@login_required
def delete_subject_teacher(request, assignment_id):
    if request.method == 'POST':
        assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=request.user.school)
        assignment.delete()
        messages.success(request, "Subject assignment removed.")
    return redirect('portal:subject_teachers_setup')

import openpyxl
from io import BytesIO
from openpyxl.utils import get_column_letter

# --- AUTHENTICATION VIEWS ---

from django.contrib.auth import authenticate, login
from django.contrib import messages
from django.contrib.auth import authenticate, login

class CustomLoginView(LoginView):
    template_name = 'portal/login.html'

    def form_valid(self, form):
        remember_me = self.request.POST.get('remember_me')
        if not remember_me:
            # Session expires when browser is closed
            self.request.session.set_expiry(0)
        else:
            # Session lasts for 2 weeks
            self.request.session.set_expiry(1209600)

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

    def dispatch(self, request, *args, **kwargs):
        # Support logout via GET for mobile links
        if request.method == 'GET':
            from django.contrib.auth import logout
            logout(request)
            return redirect(self.next_page)
        return super().dispatch(request, *args, **kwargs)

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

    # 2. They have a school but setup isn't "complete" for this user
    if user.school and not user.has_completed_setup:
        school = user.school

        # Check if this is a Google/social user (not a local credential user)
        from allauth.socialaccount.models import SocialAccount
        is_social_user = SocialAccount.objects.filter(user=user).exists()

        if is_social_user:
            # Find the real local admin account for this school
            local_admin = User.objects.filter(
                school=school,
                role='ADMIN',
                has_completed_setup=True,
            ).exclude(pk=user.pk).first()

            if local_admin:
                # Instead of programmatically logging them in as a different user (which causes confusion),
                # just mark the current social user as done and move on.
                user.has_completed_setup = True
                user.save(update_fields=['has_completed_setup'])
                return redirect('portal:dashboard')
            else:
                # Local admin doesn't exist yet OR setup never fully completed.
                # Show the success/credentials page if credentials still exist.
                if school.temp_admin_username and school.temp_admin_password:
                    return render(request, 'portal/setup_success.html', {
                        'username': school.temp_admin_username,
                        'password': school.temp_admin_password,
                        'school_name': school.name,
                        'school_code': school.code,
                    })
                # No credentials to show — just mark done and go
                user.has_completed_setup = True
                user.save(update_fields=['has_completed_setup'])
                return redirect('portal:dashboard')

        # For the generated local admin account itself
        if user.username == school.temp_admin_username:
            user.has_completed_setup = True
            user.save()
            return redirect('portal:dashboard')

        # For any other case where credentials still exist, show success page
        if school.temp_admin_username and school.temp_admin_password:
            return render(request, 'portal/setup_success.html', {
                'username': school.temp_admin_username,
                'password': school.temp_admin_password,
                'school_name': school.name,
                'school_code': school.code,
            })

        # Fallback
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
        # Ensure we have an email even if request.user.email is empty (source from social extra data if needed)
        user_email = user.email
        if not user_email:
            from allauth.socialaccount.models import SocialAccount
            social_acc = SocialAccount.objects.filter(user=user).first()
            if social_acc:
                user_email = social_acc.extra_data.get('email', '')

        new_admin = User.objects.create_user(
            username=generated_username,
            password=temp_password,
            email=user_email,
            school=new_school
        )
        new_admin.role = 'ADMIN'
        new_admin.is_staff = True
        new_admin.has_completed_setup = True  # This user is ready to go!
        new_admin.save()
        
        # 6. Link CURRENT Google user to the school as an admin too
        user.school = new_school
        user.role = 'ADMIN'
        user.has_completed_setup = False # Explicitly false until they click 'Enter'
        if user_email and not user.email:
            user.email = user_email
        user.save()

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

    # Safety check: if no school is linked, try to find one by email fallback
    if not school:
        # Source email from user model OR social account extra data
        user_email = user.email
        if not user_email:
            from allauth.socialaccount.models import SocialAccount
            social_acc = SocialAccount.objects.filter(user=user).first()
            if social_acc:
                user_email = social_acc.extra_data.get('email', '')
        
        if user_email:
            linked_user = User.objects.filter(email__iexact=user_email, school__isnull=False).first()
            if linked_user:
                user.school = linked_user.school
                user.role = 'ADMIN'
                user.has_completed_setup = True
                user.save(update_fields=['school', 'role', 'has_completed_setup'])
                school = user.school
                
                # Also ensure primary email is set if it was missing
                if not user.email:
                    user.email = user_email
                    user.save(update_fields=['email'])

    # If STILL no school, force setup
    if not school:
        if user.role == User.Role.ADMIN:
            return redirect('portal:school_setup')
        else:
            messages.error(request, "Access Denied: Your account is not linked to any school.")
            return redirect('portal:login')
    
    # If setup not finished, handle appropriately
    if not user.has_completed_setup:
        # If this is a Google/social user who has a school, they're done — mark complete and proceed
        from allauth.socialaccount.models import SocialAccount
        if SocialAccount.objects.filter(user=user).exists():
            user.has_completed_setup = True
            user.save(update_fields=['has_completed_setup'])
        # Only redirect local admin users who still have credentials to be shown
        elif user.role == User.Role.ADMIN and school.temp_admin_username:
            return redirect('portal:school_setup')
        else:
            user.has_completed_setup = True
            user.save(update_fields=['has_completed_setup'])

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
def download_student_template(request):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Students Template"
    
    headers = ["First Name", "Last Name", "Admission Number", "Assessment Number", "Grade", "Stream"]
    ws.append(headers)
    
    # Add an example
    ws.append(["John", "Doe", "ADM/001", "123456789", "Grade 1", "East"])
    
    # Freeze header
    ws.freeze_panes = "A2"
    
    # Adjust widths
    for i, width in enumerate([15, 15, 20, 20, 15, 15], 1):
        ws.column_dimensions[get_column_letter(i)].width = width

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="student_upload_template.xlsx"'
    return response

@login_required
def bulk_upload_students(request):
    school = request.user.school
    
    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            first_names = request.POST.getlist('first_name')
            last_names = request.POST.getlist('last_name')
            admission_numbers = request.POST.getlist('admission_number')
            assessment_numbers = request.POST.getlist('assessment_number')
            stream_ids = request.POST.getlist('stream_id')
            
            created_count = 0
            for i in range(len(first_names)):
                if not first_names[i] or not last_names[i] or not admission_numbers[i] or not stream_ids[i]:
                    continue
                
                try:
                    stream = StreamDefinition.objects.get(id=stream_ids[i], school=school)
                    Student.objects.create(
                        first_name=first_names[i],
                        last_name=last_names[i],
                        admission_number=admission_numbers[i],
                        assessment_number=assessment_numbers[i],
                        grade=stream.grade,
                        stream=stream,
                        school=school
                    )
                    created_count += 1
                except Exception:
                    pass
            
            messages.success(request, f"Successfully uploaded {created_count} students.")
            return redirect('portal:student_list')
            
        excel_file = request.FILES.get('file')
        if not excel_file:
            messages.error(request, "No file uploaded.")
            return redirect('portal:bulk_upload')
            
        try:
            wb = openpyxl.load_workbook(excel_file)
            ws = wb.active
            
            students_data = []
            has_errors = False
            
            for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
                if not any(row): continue
                
                # Unpack safely
                data = (list(row) + [None]*6)[:6]
                f_name, l_name, adm_no, asm_no, g_name, s_name = data
                
                error = None
                stream_id = None
                
                if not f_name or not l_name or not adm_no:
                    error = "Missing required fields (Name/ADM)."
                elif Student.objects.filter(admission_number=adm_no).exists():
                    error = f"ADM {adm_no} exists."
                else:
                    grade = GradeDefinition.objects.filter(school=school, name__iexact=g_name).first()
                    if grade:
                        stream = StreamDefinition.objects.filter(school=school, grade=grade, name__iexact=s_name).first()
                        if stream:
                            stream_id = stream.id
                        else:
                            error = f"Stream '{s_name}' not found."
                    else:
                        error = f"Grade '{g_name}' not found."

                if error: has_errors = True
                
                students_data.append({
                    'row_idx': row_idx,
                    'first_name': f_name or "",
                    'last_name': l_name or "",
                    'admission_number': adm_no or "",
                    'assessment_number': asm_no or "",
                    'grade_name': g_name or "",
                    'stream_name': s_name or "",
                    'stream_id': stream_id,
                    'error': error
                })
                
            return render(request, 'portal/students/bulk_upload_confirm.html', {
                'students': students_data,
                'has_errors': has_errors
            })
            
        except Exception as e:
            messages.error(request, f"File error: {str(e)}")
            return redirect('portal:bulk_upload')

    return render(request, 'portal/students/bulk_upload_form.html')

@login_required
def add_teacher(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    school = request.user.school
    default_password = f"{school.name.replace(' ', '')}2026"

    if request.method == 'POST':
        f_name = request.POST.get('first_name')
        l_name = request.POST.get('last_name')
        role = request.POST.get('role', User.Role.TEACHER)
        
        # 1. Create the base User
        username = f"{f_name.lower()}.{l_name.lower()}@{school.code.lower()}"
        
        # 2. Check for username collisions
        if User.objects.filter(username=username).exists():
            username = f"{f_name.lower()}{random.randint(10,99)}@{school.code.lower()}"

        new_user = User.objects.create(
            username=username,
            first_name=f_name,
            last_name=l_name,
            school=school,
            role=role
        )
        
        new_user.set_password(default_password)
        new_user.save()
        
        TeacherProfile.objects.create(
            user=new_user,
            school=school,
            first_name=f_name,
            last_name=l_name,
            must_change_password=True
        )
        
        messages.success(request, f"Teacher {f_name} added!")
        return render(request, 'portal/teachers/add_teacher.html', {
            'created': True,
            'username': username,
            'password': default_password,
            'name': f"{f_name} {l_name}",
            'role': new_user.get_role_display(),
            'school_name': school.name
        })

    return render(request, 'portal/teachers/add_teacher.html', {
        'school_code': school.code.lower(),
        'default_password': default_password,
        'roles': User.Role.choices
    })

@login_required
def edit_teacher(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    teacher = get_object_or_404(TeacherProfile, id=pk, school=request.user.school)
    user = teacher.user

    if request.method == 'POST':
        teacher.first_name = request.POST.get('first_name')
        teacher.last_name = request.POST.get('last_name')
        
        user.first_name = teacher.first_name
        user.last_name = teacher.last_name
        user.role = request.POST.get('role', User.Role.TEACHER)
        
        new_password = request.POST.get('password')
        if new_password:
            user.set_password(new_password)
        
        teacher.save()
        user.save()
        
        messages.success(request, f"Profile for {teacher.first_name} updated successfully.")
        return redirect('portal:teacher_list')

    return render(request, 'portal/teachers/edit_teacher.html', {
        'teacher': teacher,
        'roles': User.Role.choices
    })

@login_required
def delete_teacher(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    teacher = get_object_or_404(TeacherProfile, id=pk, school=request.user.school)
    user = teacher.user
    
    name = f"{teacher.first_name} {teacher.last_name}"
    user.delete() # This will also delete the profile via CASCADE
    
    messages.success(request, f"Teacher {name} has been removed from the system.")
    return redirect('portal:teacher_list')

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
    school = request.user.school
    students = Student.objects.filter(school=school).select_related('grade', 'stream')
    
    # 1. Search Logic
    search_query = request.GET.get('search', '')
    if search_query:
        from django.db.models import Q
        students = students.filter(
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query) |
            Q(admission_number__icontains=search_query)
        )
    
    # 2. Filter Logic
    grade_id = request.GET.get('grade')
    stream_id = request.GET.get('stream')
    
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
        
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    
    return render(request, 'portal/students/student_list.html', {
        'students': students,
        'grades': grades,
        'search_query': search_query,
        'selected_grade': grade_id,
        'selected_stream': stream_id,
    })

@login_required
def edit_student(request, pk):
    student = get_object_or_404(Student, pk=pk, school=request.user.school)
    grades = GradeDefinition.objects.filter(school=request.user.school).prefetch_related('streams')
    
    if request.method == 'POST':
        student.first_name = request.POST.get('first_name')
        student.last_name = request.POST.get('last_name')
        student.admission_number = request.POST.get('admission_number')
        student.assessment_number = request.POST.get('assessment_number')
        
        stream_id = request.POST.get('stream')
        if stream_id:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=request.user.school)
            student.stream = stream
            student.grade = stream.grade
            
        student.save()
        messages.success(request, f"Student {student.first_name} updated successfully.")
        return redirect('portal:student_list')
        
    return render(request, 'portal/students/edit_student.html', {
        'student': student,
        'grades': grades
    })

@login_required
def delete_student(request, pk):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Only administrators can delete students.")
        return redirect('portal:student_list')
        
    student = get_object_or_404(Student, pk=pk, school=request.user.school)
    name = f"{student.first_name} {student.last_name}"
    student.delete()
    messages.success(request, f"Student {name} has been removed from the registry.")
    return redirect('portal:student_list')

@login_required
def print_student_registry(request):
    school = request.user.school
    students = Student.objects.filter(school=school).select_related('grade', 'stream')
    
    # Apply same filters as main list
    search_query = request.GET.get('search', '')
    if search_query:
        from django.db.models import Q
        students = students.filter(
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query) |
            Q(admission_number__icontains=search_query)
        )
    
    grade_id = request.GET.get('grade')
    stream_id = request.GET.get('stream')
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)

    # PDF Generation
    from django.http import HttpResponse
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import inch

    response = HttpResponse(content_type='application/pdf')
    filename = f"Student_Registry_{school.code}.pdf"
    
    if stream_id:
        stream = StreamDefinition.objects.get(id=stream_id, school=school)
        filename = f"Registry_{stream.grade.name}_{stream.name}.pdf"
    elif grade_id:
        grade = GradeDefinition.objects.get(id=grade_id, school=school)
        filename = f"Registry_{grade.name}.pdf"
        
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    c = canvas.Canvas(response, pagesize=letter)
    width, height = letter
    
    # Header
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(width/2, height - 0.5 * inch, school.name.upper())
    c.setFont("Helvetica", 10)
    c.drawCentredString(width/2, height - 0.7 * inch, "OFFICIAL STUDENT REGISTRY")
    
    y = height - 1.2 * inch
    
    # Filter info
    filter_text = "All Students"
    if grade_id and stream_id:
        stream = StreamDefinition.objects.get(id=stream_id, school=school)
        filter_text = f"Grade: {stream.grade.name} | Stream: {stream.name}"
    elif grade_id:
        grade = GradeDefinition.objects.get(id=grade_id, school=school)
        filter_text = f"Grade: {grade.name}"
    
    c.setFont("Helvetica-Bold", 10)
    c.drawString(0.75 * inch, y, filter_text)
    c.drawRightString(width - 0.75 * inch, y, f"Total: {students.count()}")
    
    y -= 0.3 * inch
    c.line(0.75 * inch, y + 0.05 * inch, width - 0.75 * inch, y + 0.05 * inch)
    
    # Table Header
    headers = ["#", "Admission No", "Student Name", "Grade", "Stream"]
    cols = [0.75, 1.2, 2.5, 5.0, 6.5]
    c.setFont("Helvetica-Bold", 9)
    for i, h in enumerate(headers):
        c.drawString(cols[i] * inch, y, h)
    
    y -= 0.25 * inch
    c.setFont("Helvetica", 9)
    
    for idx, s in enumerate(students, 1):
        if y < 1 * inch:
            c.showPage()
            y = height - 0.8 * inch
            c.setFont("Helvetica", 9)
            
        c.drawString(cols[0] * inch, y, str(idx))
        c.drawString(cols[1] * inch, y, s.admission_number)
        c.drawString(cols[2] * inch, y, f"{s.first_name} {s.last_name}")
        c.drawString(cols[3] * inch, y, s.grade.name)
        c.drawString(cols[4] * inch, y, s.stream.name)
        y -= 0.2 * inch

    c.save()
    return response

@login_required
def structure_view(request):
    grades = GradeDefinition.objects.filter(school=request.user.school).prefetch_related('streams')
    return render(request, 'portal/structure.html', {'grades': grades})

@login_required
def initialize_standard_structure(request):
    """Selective initialization of standard Kenyan grades."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    standard_grades_data = [
        ("PP1", "KINDERGARTEN"), ("PP2", "KINDERGARTEN"),
        ("Grade 1", "LOWER_PRIMARY"), ("Grade 2", "LOWER_PRIMARY"), ("Grade 3", "LOWER_PRIMARY"),
        ("Grade 4", "UPPER_PRIMARY"), ("Grade 5", "UPPER_PRIMARY"), ("Grade 6", "UPPER_PRIMARY"),
        ("Grade 7", "JSS"), ("Grade 8", "JSS"), ("Grade 9", "JSS"),
        ("Grade 10", "SS_CBC"), ("Grade 11", "SS_CBC"), ("Grade 12", "SS_CBC"),
        ("Form 3", "SS_844"), ("Form 4", "SS_844")
    ]
    
    # Ensure categories exist
    category_names = {
        "KINDERGARTEN": "Kindergarten / Pre-Primary",
        "LOWER_PRIMARY": "Lower Primary (G1-G3)",
        "UPPER_PRIMARY": "Upper Primary (G4-G6)",
        "JSS": "Junior Secondary (G7-G9)",
        "SS_CBC": "Senior Secondary (CBC)",
        "SS_844": "Senior Secondary (8-4-4)"
    }
    for code, full_name in category_names.items():
        GradeCategory.objects.get_or_create(code=code, defaults={'name': full_name})

    if request.method == 'POST':
        selected_names = request.POST.getlist('selected_grades')
        school = request.user.school
        
        # 1. Create/Ensure selected ones exist
        for index, (name, cat_code) in enumerate(standard_grades_data):
            if name in selected_names:
                cat = GradeCategory.objects.get(code=cat_code)
                GradeDefinition.objects.update_or_create(
                    name=name, 
                    school=school,
                    defaults={'sequence': index, 'category': cat}
                )
        
        # 2. Remove ones that were deselected (Sync)
        standard_names = [d[0] for d in standard_grades_data]
        GradeDefinition.objects.filter(
            school=school, 
            name__in=standard_names
        ).exclude(name__in=selected_names).delete()
        
        messages.success(request, "School structure updated successfully.")
        return redirect('portal:structure')

    # For GET: show which ones already exist
    existing_grades = GradeDefinition.objects.filter(school=request.user.school).values_list('name', flat=True)
    standard_names = [d[0] for d in standard_grades_data]
    
    return render(request, 'portal/init_structure.html', {
        'standard_grades': standard_names,
        'existing_grades': existing_grades
    })

@login_required
def subject_setup(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).select_related('category')
    
    if not grades.exists():
        messages.warning(request, "Please set up your school grades first before adding subjects.")
        return redirect('portal:structure')
    
    # Get active categories for this school (those with grades OR subjects)
    active_categories = GradeCategory.objects.filter(
        Q(gradedefinition__school=school) | Q(subjects__school=school)
    ).distinct()
    
    # Predefined subjects by category
    PREDEFINED_SUBJECTS = {
        'KINDERGARTEN': [
            "Language Activities", "Mathematical Activities", "Environmental Activities", 
            "Psychomotor Activities", "Religious Education Activities"
        ],
        'LOWER_PRIMARY': [
            "Literacy", "Kiswahili", "English", "Mathematics", "Environmental Activities", 
            "Hygiene and Nutrition", "Religious Education", "Creative Activities", 
            "Physical and Health Education"
        ],
        'UPPER_PRIMARY': [
            "English", "Kiswahili", "Mathematics", "Science and Technology", "Social Studies", 
            "Agriculture and Nutrition", "Religious Education", "Creative Arts and Sports"
        ],
        'JSS': [
            "English", "Kiswahili", "Mathematics", "Pre-Technical Studies", "Integrated Science", 
            "Social Studies", "Business Studies", "Agriculture and Nutrition", 
            "Religious Education", "Creative Arts and Sports", "Physical and Health Education", 
            "Life Skills Education", "Computer Science"
        ],
        'SS_CBC': [
            "English", "Kiswahili", "Mathematics", "Biology", "Physics", "Chemistry", 
            "History and Citizenship", "Geography", "Business Studies", "Agriculture"
        ],
        'SS_844': [
            "Mathematics", "English", "Kiswahili", "Biology", "Physics", "Chemistry", 
            "History", "Geography", "CRE", "IRE", "HRE", "Agriculture", "Business Studies", 
            "Computer Studies", "Home Science", "Art and Design", "Music"
        ]
    }

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'add_predefined':
            selected_subjects = request.POST.getlist('subjects')
            category_id = request.POST.get('category_id')
            category = GradeCategory.objects.get(id=category_id)
            
            added_count = 0
            for sub_name in selected_subjects:
                # System is CBC for all except SS_844
                system = '844' if category.code == 'SS_844' else 'CBC'
                
                # Robustly find or create subject
                subject = Subject.objects.filter(name__iexact=sub_name, school=school).first()
                if not subject:
                    subject = Subject.objects.create(name=sub_name, school=school, system=system)
                
                if category not in subject.grade_categories.all():
                    subject.grade_categories.add(category)
                    added_count += 1
            
            if added_count > 0:
                messages.success(request, f"{added_count} subjects added to {category.name}")
            else:
                messages.info(request, f"Selected subjects were already assigned to {category.name}")
            
        elif action == 'add_custom':
            sub_name = request.POST.get('name', '').strip()
            category_ids = request.POST.getlist('categories')
            system = request.POST.get('system', 'CBC')
            requires_lab = request.POST.get('requires_lab') == 'on'
            
            if sub_name and category_ids:
                # Robustly find or create subject
                subject = Subject.objects.filter(name__iexact=sub_name, school=school).first()
                if not subject:
                    subject = Subject.objects.create(name=sub_name, school=school, system=system, requires_lab=requires_lab)
                else:
                    subject.requires_lab = requires_lab
                    subject.save()
                
                added_count = 0
                for cat_id in category_ids:
                    category = GradeCategory.objects.get(id=cat_id)
                    if category not in subject.grade_categories.all():
                        subject.grade_categories.add(category)
                        added_count += 1
                
                if added_count > 0:
                    messages.success(request, f"Subject '{subject.name}' added to {added_count} grades.")
                else:
                    messages.info(request, f"Subject '{subject.name}' was already assigned to selected grades.")
            
            # Persist categories in redirect
            persist_url = reverse('portal:subject_setup')
            if category_ids:
                query_string = "&".join([f"c={cid}" for cid in category_ids])
                persist_url += f"?{query_string}"
            return redirect(persist_url)
        
        return redirect('portal:subject_setup')

    # Get subjects already offered grouped by category
    offered_subjects = {}
    for cat in active_categories:
        offered_subjects[cat.id] = Subject.objects.filter(school=school, grade_categories=cat)

    persisted_categories = request.GET.getlist('c')

    return render(request, 'portal/subject_setup.html', {
        'active_categories': active_categories,
        'predefined': PREDEFINED_SUBJECTS,
        'offered_subjects': offered_subjects,
        'all_categories': GradeCategory.objects.all(),
        'persisted_categories': persisted_categories
    })

@login_required
def toggle_subject_lab(request, subject_id):
    if request.user.role == User.Role.ADMIN:
        subject = get_object_or_404(Subject, id=subject_id, school=request.user.school)
        subject.requires_lab = not subject.requires_lab
        subject.save()
        status = "now requires a lab" if subject.requires_lab else "no longer requires a lab"
        messages.success(request, f"Subject '{subject.name}' {status}.")
    return redirect('portal:subject_setup')

@login_required
def delete_subject(request, subject_id):
    if request.user.role == User.Role.ADMIN:
        subject = get_object_or_404(Subject, id=subject_id, school=request.user.school)
        name = subject.name
        subject.delete()
        messages.success(request, f"Subject '{name}' removed.")
    return redirect('portal:subject_setup')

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

from django.http import JsonResponse

@login_required
def get_students_for_marks(request):
    stream_id = request.GET.get('stream_id')
    assessment_id = request.GET.get('assessment_id')
    subject_id = request.GET.get('subject_id')

    if not all([stream_id, assessment_id, subject_id]):
        return JsonResponse({'students': []})

    school = request.user.school
    students = Student.objects.filter(stream_id=stream_id, school=school)

    data = []
    for student in students:
        mark = Mark.objects.filter(
            student=student,
            assessment_id=assessment_id,
            subject_id=subject_id
        ).first()

        data.append({
            'id': student.id,
            'name': f"{student.first_name} {student.last_name}",
            'adm': student.admission_number,
            'score': mark.score if mark else ""
        })

    return JsonResponse({'students': data})

@login_required
def marks_completion_view(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school)
    
    grade_id = request.GET.get('grade_id')
    assessment_id = request.GET.get('assessment_id')
    
    completion_data = []
    if assessment_id:
        active_grades = grades
        if grade_id:
            active_grades = grades.filter(id=grade_id)
            
        for grade in active_grades:
            streams = StreamDefinition.objects.filter(grade=grade, school=school)
            subjects = Subject.objects.filter(school=school)
            
            grade_info = {
                'grade_name': grade.name,
                'student_count': Student.objects.filter(grade=grade, school=school).count(),
                'streams': [{'id': s.id, 'name': s.name, 'count': Student.objects.filter(stream=s).count()} for s in streams],
                'subjects': []
            }
            
            for subject in subjects:
                # Find assignment
                subject_completion = {}
                for stream in streams:
                    student_count = Student.objects.filter(stream=stream).count()
                    marks_count = Mark.objects.filter(
                        student__stream=stream,
                        subject=subject,
                        assessment_id=assessment_id,
                        school=school
                    ).count()
                    
                    percent = (marks_count / student_count * 100) if student_count > 0 else 0
                    subject_completion[stream.id] = {
                        'entered': marks_count,
                        'percent': percent
                    }
                
                # Get teacher for this subject/grade
                # Note: assignment is per stream, we'll just pick one or show multiple if different
                assignment = SubjectAssignment.objects.filter(subject=subject, stream__grade=grade, school=school).first()
                teacher_name = f"{assignment.teacher.first_name} {assignment.teacher.last_name}" if assignment else "Unassigned"
                
                grade_info['subjects'].append({
                    'name': subject.name,
                    'teacher': teacher_name,
                    'completion': subject_completion
                })
            
            completion_data.append(grade_info)

    return render(request, 'portal/reports/completion.html', {
        'grades': grades,
        'assessments': assessments,
        'completion_data': completion_data
    })
@login_required
def marks_entry(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).select_related('category')
    
    # Category Repair: If any grade is missing a category, try to infer it by name
    # This helps "smartly" map subjects for existing grades
    standard_map = {
        'PP1': 'KINDERGARTEN', 'PP2': 'KINDERGARTEN',
        'Grade 1': 'LOWER_PRIMARY', 'Grade 2': 'LOWER_PRIMARY', 'Grade 3': 'LOWER_PRIMARY',
        'Grade 4': 'UPPER_PRIMARY', 'Grade 5': 'UPPER_PRIMARY', 'Grade 6': 'UPPER_PRIMARY',
        'Grade 7': 'JSS', 'Grade 8': 'JSS', 'Grade 9': 'JSS',
        'Grade 10': 'SS_CBC', 'Grade 11': 'SS_CBC', 'Grade 12': 'SS_CBC',
        'Form 3': 'SS_844', 'Form 4': 'SS_844',
        # Aliases
        'Class 1': 'LOWER_PRIMARY', 'Class 2': 'LOWER_PRIMARY', 'Class 3': 'LOWER_PRIMARY',
        'Class 4': 'UPPER_PRIMARY', 'Class 5': 'UPPER_PRIMARY', 'Class 6': 'UPPER_PRIMARY',
        'Class 7': 'JSS', 'Class 8': 'JSS',
        'Form 1': 'JSS', 'Form 2': 'JSS', # Some schools use Form 1/2 for JSS
    }
    
    for grade in grades:
        if not grade.category:
            cat_code = standard_map.get(grade.name)
            if cat_code:
                cat, _ = GradeCategory.objects.get_or_create(code=cat_code)
                grade.category = cat
                grade.save()

    assessments = Assessment.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school, grade_categories__isnull=False).distinct().prefetch_related('grade_categories')

    # Security: Teachers only see their assigned subjects and grades
    if request.user.role == User.Role.TEACHER:
        assignments = SubjectAssignment.objects.filter(teacher=request.user.teacher_profile)
        assigned_subject_ids = assignments.values_list('subject_id', flat=True)
        assigned_grade_ids = assignments.values_list('stream__grade_id', flat=True)
        
        subjects = subjects.filter(id__in=assigned_subject_ids)
        grades = grades.filter(id__in=assigned_grade_ids)

    if request.method == 'POST':
        assessment_id = request.POST.get('assessment')
        subject_id = request.POST.get('subject')
        max_score = request.POST.get('max_score', 100)

        student_ids = request.POST.getlist('student_id')
        scores = request.POST.getlist('score')

        subject = get_object_or_404(Subject, id=subject_id, school=school)
        
        # Security Check for POST
        if request.user.role == User.Role.TEACHER:
            if student_ids:
                first_student = get_object_or_404(Student, id=student_ids[0], school=school)
                if not SubjectAssignment.objects.filter(
                    teacher=request.user.teacher_profile,
                    subject=subject,
                    stream=first_student.stream
                ).exists():
                    return HttpResponseForbidden("You are not authorized to enter marks for this stream.")

        for sid, score in zip(student_ids, scores):
            if score == "": continue

            student = get_object_or_404(Student, id=sid, school=school)
            assessment = get_object_or_404(Assessment, id=assessment_id, school=school)

            Mark.objects.update_or_create(
                student=student,
                assessment=assessment,
                subject=subject,
                school=school,
                defaults={
                    'score': float(score),
                    'max_score': int(max_score)
                }
            )

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'status': 'success'})

        messages.success(request, "Marks saved successfully!")
        return redirect('portal:marks_entry')

    # Mapping for frontend filtering
    grade_cat_map = {str(g.id): g.category.code if g.category else "" for g in grades}
    subject_cat_map = {str(s.id): [c.code for c in s.grade_categories.all()] for s in subjects}

    return render(request, 'portal/marks_entry.html', {
        'grades': grades,
        'assessments': assessments,
        'subjects': subjects,
        'grade_cat_map': grade_cat_map,
        'subject_cat_map': subject_cat_map
    })

@login_required
def reports_home(request):
    school = request.user.school
    total_students = Student.objects.filter(school=school).count()
    total_assessments = Assessment.objects.filter(school=school).count()
    active_assessment = Assessment.objects.filter(school=school, is_active=True).first()
    
    # Calculate basic completion for active assessment
    completion_data = []
    if active_assessment:
        streams = StreamDefinition.objects.filter(school=school).select_related('grade')
        subjects = Subject.objects.filter(school=school)
        for stream in streams:
            student_count = Student.objects.filter(stream=stream).count()
            if student_count == 0: continue
            
            expected_marks = student_count * subjects.count()
            actual_marks = Mark.objects.filter(
                student__stream=stream,
                assessment=active_assessment,
                school=school
            ).count()
            
            percent = (actual_marks / expected_marks * 100) if expected_marks > 0 else 0
            completion_data.append({
                'stream': f"{stream.grade.name} {stream.name}",
                'completion': round(percent, 1),
                'actual': actual_marks,
                'expected': expected_marks
            })

    return render(request, 'portal/reports/reports_home.html', {
        'total_students': total_students,
        'total_assessments': total_assessments,
        'active_assessment': active_assessment,
        'completion_data': completion_data
    })

@login_required
def branding_setup(request):
    school = request.user.school
    branding, created = SchoolBranding.objects.get_or_create(school=school)

    if request.method == 'POST':
        if 'logo' in request.FILES: branding.logo = request.FILES['logo']
        if 'head_signature' in request.FILES: branding.head_signature = request.FILES['head_signature']
        if 'school_stamp' in request.FILES: branding.school_stamp = request.FILES['school_stamp']
        branding.save()
        messages.success(request, "Branding updated successfully!")
        return redirect('portal:branding_setup')

    return render(request, 'portal/reports/branding_setup.html', {'branding': branding})

@login_required
def class_teachers_setup(request):
    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    grades = GradeDefinition.objects.filter(school=school)

    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        stream_id = request.POST.get('stream_id')
        is_ct = request.POST.get('is_class_teacher') == 'on'
        signature = request.FILES.get('signature')

        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)

        if signature:
            teacher.signature = signature

        teacher.is_class_teacher = is_ct
        if is_ct and stream_id:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            teacher.assigned_stream = stream
            teacher.assigned_grade = stream.grade
        elif not is_ct:
            teacher.assigned_stream = None
            teacher.assigned_grade = None

        teacher.save()
        messages.success(request, f"Updated assignment for {teacher.first_name}")
        return redirect('portal:class_teachers_setup')

    return render(request, 'portal/reports/class_teachers.html', {
        'teachers': teachers,
        'streams': streams,
        'grades': grades
    })
@login_required
def view_rankings(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school)
    
    grade_id = request.GET.get('grade')
    selected_assessment_ids = request.GET.getlist('assessments')
    grading_system = request.GET.get('grading_system', '844')
    
    rankings = []
    valid_assessment_ids = []
    if grade_id and selected_assessment_ids:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        students = Student.objects.filter(grade=grade, school=school)
        subjects = Subject.objects.filter(school=school)
        
        # Get weights
        weights = {}
        for aid in selected_assessment_ids:
            if not aid: continue
            try:
                weight = request.GET.get(f'weight_{aid}', 100)
                weights[int(aid)] = float(weight) if weight else 100.0
                valid_assessment_ids.append(int(aid))
            except ValueError:
                continue
            
        total_weight = sum(weights.values())
        if total_weight == 0: total_weight = 1 # Prevent division by zero
        
        for student in students:
            student_total = 0
            subject_averages = []
            
            for subject in subjects:
                weighted_score = 0
                has_any_mark = False
                for aid, weight in weights.items():
                    mark = Mark.objects.filter(student=student, subject=subject, assessment_id=aid).first()
                    if mark:
                        weighted_score += (mark.score * (weight / total_weight))
                        has_any_mark = True
                
                if has_any_mark:
                    subject_averages.append(weighted_score)
            
            avg = sum(subject_averages) / len(subject_averages) if subject_averages else 0
            rankings.append({
                'student': student,
                'total_avg': round(avg, 2),
                'grade': get_844_grade(avg) if grading_system == '844' else get_cbc_grade(avg)[0]
            })
            
        rankings = sorted(rankings, key=lambda x: x['total_avg'], reverse=True)
        # Assign rank numbers
        for idx, item in enumerate(rankings):
            item['rank'] = idx + 1

    return render(request, 'portal/reports/view_rankings.html', {
        'grades': grades,
        'assessments': assessments,
        'rankings': rankings,
        'selected_grade': grade_id,
        'selected_assessments': valid_assessment_ids,
        'grading_system': grading_system,
        'request_get': request.GET
    })

@login_required
def generate_reports(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school)
    
    # Safely parse assessment IDs
    selected_aid_strings = request.GET.getlist('assessment_id')
    valid_aids = []
    for aid in selected_aid_strings:
        if aid and aid.isdigit():
            valid_aids.append(int(aid))

    return render(request, 'portal/reports/generate_form.html', {
        'grades': grades,
        'assessments': assessments,
        'selected_grade': request.GET.get('grade_id'),
        'selected_assessments': valid_aids,
        'system': request.GET.get('system', '844'),
        'request_get': request.GET
    })

@login_required
def download_reports_xlsx(request):
    school = request.user.school
    assessment_id = request.GET.get('assessment_id')
    grade_id = request.GET.get('grade_id')

    if not assessment_id:
        messages.error(request, "Assessment ID is required.")
        return redirect('portal:generate_reports')

    assessment = get_object_or_404(Assessment, id=assessment_id, school=school)

    wb = openpyxl.Workbook()
    wb.remove(wb.active) # Remove default sheet

    query = Student.objects.filter(school=school)
    if grade_id:
        query = query.filter(grade_id=grade_id)

    # Group by stream for multiple sheets
    streams = StreamDefinition.objects.filter(id__in=query.values_list('stream_id', flat=True))

    subjects = Subject.objects.filter(school=school)

    for stream in streams:
        ws = wb.create_sheet(title=f"{stream.grade.name} {stream.name}"[:30])
        headers = ["ADM No", "Student Name"] + [s.name for s in subjects] + ["Total", "Average", "Grade"]
        ws.append(headers)

        students = query.filter(stream=stream)
        for student in students:
            row = [student.admission_number, f"{student.first_name} {student.last_name}"]
            total = 0
            count = 0
            for subject in subjects:
                mark = Mark.objects.filter(student=student, subject=subject, assessment=assessment).first()
                if mark:
                    row.append(mark.score)
                    total += mark.score
                    count += 1
                else:
                    row.append("")

            avg = total / count if count > 0 else 0
            row.extend([total, avg, get_844_grade(avg)])
            ws.append(row)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Reports_{assessment.name}.xlsx"'
    return response

def get_844_grade(score):
    if score >= 80: return "A"
    if score >= 75: return "A-"
    if score >= 70: return "B+"
    if score >= 65: return "B"
    if score >= 60: return "B-"
    if score >= 55: return "C+"
    if score >= 50: return "C"
    if score >= 45: return "C-"
    if score >= 40: return "D+"
    if score >= 35: return "D"
    if score >= 30: return "D-"
    return "E"

def get_844_comment(grade):
    comments = {
        "A": "Excellent", "A-": "Very Good", "B+": "Good", "B": "Good", "B-": "Fairly Good",
        "C+": "Fair", "C": "Fair", "C-": "Average", "D+": "Below Average", "D": "Poor",
        "D-": "Very Poor", "E": "Extremely Poor"
    }
    return comments.get(grade, "")

    return comments.get(grade, "")

def get_cbc_grade(score):
    if score >= 80: return "EE", "Exceeding Expectation"
    if score >= 60: return "ME", "Meeting Expectation"
    if score >= 40: return "AE", "Approaching Expectation"
    return "BE", "Below Expectation"

@login_required
def download_report_pdf(request):
    school = request.user.school
    selected_assessment_ids = request.GET.getlist('assessment_id')
    grade_id = request.GET.get('grade_id')
    student_id = request.GET.get('student_id')
    system = request.GET.get('system', '844') # '844' or 'CBC'

    if not selected_assessment_ids:
        return HttpResponse("At least one Assessment ID required")

    branding = SchoolBranding.objects.filter(school=school).first()

    students = Student.objects.filter(school=school)
    if student_id:
        students = students.filter(id=student_id)
    elif grade_id:
        students = students.filter(grade_id=grade_id)

    # Get weights
    weights = {}
    for aid in selected_assessment_ids:
        if not aid: continue
        try:
            weight = request.GET.get(f'weight_{aid}', 100)
            weights[int(aid)] = float(weight) if weight else 100.0
        except ValueError:
            continue
            
    if not weights:
        return HttpResponse("No valid assessments selected")
        
    total_weight = sum(weights.values())
    if total_weight == 0: total_weight = 1

    response = HttpResponse(content_type='application/pdf')
    assessment_names = "_".join([Assessment.objects.get(id=aid).name for aid in selected_assessment_ids])
    response['Content-Disposition'] = f'attachment; filename="Reports_{assessment_names}.pdf"'

    c = canvas.Canvas(response, pagesize=letter)
    width, height = letter

    for student in students:
        # Drawing Header
        y = height - 0.5 * inch
        if branding and branding.logo:
            try: c.drawImage(branding.logo.path, 1 * inch, y - 0.6 * inch, width=0.8 * inch, preserveAspectRatio=True, mask='auto')
            except: pass

        c.setFont("Helvetica-Bold", 18)
        c.drawCentredString(width/2, y, school.name.upper())
        y -= 0.25 * inch
        c.setFont("Helvetica", 10)
        c.drawCentredString(width/2, y, school.address or "Official Student Progress Report")
        y -= 0.3 * inch

        c.setFont("Helvetica-Bold", 14)
        title_text = f"REPORT FORM: {assessment_names.upper()}"
        if len(title_text) > 60: title_text = title_text[:57] + "..."
        c.drawCentredString(width/2, y, title_text)
        y -= 0.4 * inch

        # Student Info Box
        c.rect(0.75 * inch, y - 0.8 * inch, width - 1.5 * inch, 0.8 * inch)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(1 * inch, y - 0.25 * inch, f"NAME: {student.first_name} {student.last_name}")
        c.drawString(4.5 * inch, y - 0.25 * inch, f"ADM NO: {student.admission_number}")
        c.drawString(1 * inch, y - 0.5 * inch, f"GRADE: {student.grade.name}")
        c.drawString(3 * inch, y - 0.5 * inch, f"STREAM: {student.stream.name}")
        c.drawString(5 * inch, y - 0.5 * inch, f"YEAR: 2026")
        y -= 1.2 * inch

        # Marks Table Header
        headers = ["SUBJECT", "SCORE", "GRADE", "COMMENT", "TEACHER"]
        cols = [0.75, 2.5, 3.5, 4.5, 6.5] # In inches
        c.setFont("Helvetica-Bold", 10)
        for i, header in enumerate(headers):
            c.drawString(cols[i] * inch, y, header)

        y -= 0.1 * inch
        c.line(0.75 * inch, y, width - 0.75 * inch, y)
        y -= 0.2 * inch

        # Marks Rows
        subjects = Subject.objects.filter(school=school)
        c.setFont("Helvetica", 9)
        total_score_acc = 0
        subject_count = 0

        for sub in subjects:
            weighted_score = 0
            has_marks = False
            for aid, weight in weights.items():
                mark = Mark.objects.filter(student=student, subject=sub, assessment_id=aid).first()
                if mark:
                    weighted_score += (mark.score * (weight / total_weight))
                    has_marks = True

            assignment = SubjectAssignment.objects.filter(subject=sub, stream=student.stream).first()
            teacher = f"{assignment.teacher.last_name[0]}. {assignment.teacher.first_name}" if assignment else "-"

            if has_marks:
                score_val = round(weighted_score, 1)
                total_score_acc += weighted_score
                subject_count += 1

                if system == 'CBC':
                    g_code, g_desc = get_cbc_grade(weighted_score)
                    grade_val, comment_val = g_code, g_desc
                else:
                    grade_val = get_844_grade(weighted_score)
                    comment_val = get_844_comment(grade_val)
            else:
                score_val, grade_val, comment_val = "-", "-", "-"

            c.drawString(cols[0] * inch, y, sub.name)
            c.drawString(cols[1] * inch, y, str(score_val))
            c.drawString(cols[2] * inch, y, grade_val)
            c.drawString(cols[3] * inch, y, comment_val)
            c.drawString(cols[4] * inch, y, teacher)
            y -= 0.25 * inch

            if y < 2 * inch: # Page break if many subjects
                c.showPage()
                y = height - 1 * inch
                c.setFont("Helvetica", 9)

        # Summary
        y -= 0.2 * inch
        c.line(0.75 * inch, y + 0.15 * inch, width - 0.75 * inch, y + 0.15 * inch)
        avg = total_score_acc / subject_count if subject_count > 0 else 0
        c.setFont("Helvetica-Bold", 10)
        c.drawString(1 * inch, y, f"TOTAL: {round(total_score_acc, 1)}")
        c.drawString(3 * inch, y, f"AVERAGE: {avg:.2f}")
        c.drawString(5 * inch, y, f"MEAN GRADE: {get_844_grade(avg) if system == '844' else get_cbc_grade(avg)[0]}")

        # Remarks & Signatures
        y -= 0.6 * inch
        ct = TeacherProfile.objects.filter(assigned_stream=student.stream, is_class_teacher=True).first()
        c.setFont("Helvetica-Bold", 10)
        c.drawString(0.75 * inch, y, "CLASS TEACHER'S REMARKS:")
        c.setFont("Helvetica", 10)
        c.drawString(3 * inch, y, "A very promising performance. Keep it up.")

        y -= 0.4 * inch
        sig_drawn = False
        if ct and ct.signature:
            try:
                if os.path.exists(ct.signature.path):
                    c.drawImage(ct.signature.path, 1.5 * inch, y - 0.2 * inch, width=1.2 * inch, height=0.4 * inch, mask='auto')
                    sig_drawn = True
            except Exception: pass
        
        if sig_drawn:
            c.drawString(0.75 * inch, y, "SIGNATURE:")
        else:
            c.drawString(0.75 * inch, y, "SIGNATURE: ____________________")

        y -= 0.8 * inch
        c.setFont("Helvetica-Bold", 10)
        c.drawString(0.75 * inch, y, "HEADTEACHER'S REMARKS:")
        c.setFont("Helvetica", 10)
        c.drawString(3 * inch, y, "Good work. Maintain this standard.")

        y -= 0.4 * inch
        sig_drawn = False
        if branding and branding.head_signature:
            try:
                if os.path.exists(branding.head_signature.path):
                    c.drawImage(branding.head_signature.path, 1.5 * inch, y - 0.2 * inch, width=1.5 * inch, height=0.5 * inch, preserveAspectRatio=True, mask='auto')
                    sig_drawn = True
            except Exception: pass
        
        if sig_drawn:
            c.drawString(0.75 * inch, y, "SIGNATURE:")
        else:
            c.drawString(0.75 * inch, y, "SIGNATURE: ____________________")

        if branding and branding.school_stamp:
            try:
                if os.path.exists(branding.school_stamp.path):
                    c.drawImage(branding.school_stamp.path, width - 2.5 * inch, y - 0.5 * inch, width=1.2 * inch, height=1.2 * inch, mask='auto', preserveAspectRatio=True)
            except Exception: pass
        
        c.showPage()

    c.save()
    return response

@login_required
def preview_report_pdf(request):
    school = request.user.school
    branding = SchoolBranding.objects.filter(school=school).first()

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="Report_Preview.pdf"'

    c = canvas.Canvas(response, pagesize=letter)
    width, height = letter
    import os

    # Drawing Header
    y = height - 0.5 * inch
    if branding and branding.logo:
        try:
            if os.path.exists(branding.logo.path):
                c.drawImage(branding.logo.path, 1 * inch, y - 0.6 * inch, width=0.8 * inch, preserveAspectRatio=True, mask='auto')
        except Exception: pass

    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(width/2, y, school.name.upper())
    y -= 0.25 * inch
    c.setFont("Helvetica", 10)
    c.drawCentredString(width/2, y, school.address or "Official Student Progress Report")
    y -= 0.3 * inch

    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width/2, y, "SAMPLE REPORT FORM")
    y -= 0.4 * inch

    # Student Info Box (Dummy Data)
    c.rect(0.75 * inch, y - 0.8 * inch, width - 1.5 * inch, 0.8 * inch)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(1 * inch, y - 0.25 * inch, "NAME: JOHN DOE (SAMPLE)")
    c.drawString(4.5 * inch, y - 0.25 * inch, "ADM NO: 1234")
    c.drawString(1 * inch, y - 0.5 * inch, "GRADE: GRADE 7")
    c.drawString(3 * inch, y - 0.5 * inch, "STREAM: EAST")
    c.drawString(5 * inch, y - 0.5 * inch, "YEAR: 2026")
    y -= 1.2 * inch

    # Marks Table Header
    headers = ["SUBJECT", "SCORE", "GRADE", "COMMENT", "TEACHER"]
    cols = [0.75, 2.5, 3.5, 4.5, 6.5]
    c.setFont("Helvetica-Bold", 10)
    for i, header in enumerate(headers):
        c.drawString(cols[i] * inch, y, header)

    y -= 0.1 * inch
    c.line(0.75 * inch, y, width - 0.75 * inch, y)
    y -= 0.2 * inch

    # Sample Data
    sample_subjects = [
        ("Mathematics", 85, "A", "Excellent"),
        ("English", 78, "A-", "Very Good"),
        ("Kiswahili", 82, "A", "Excellent"),
        ("Science", 65, "B", "Good"),
        ("Social Studies", 72, "B+", "Good"),
    ]

    c.setFont("Helvetica", 9)
    for name, score, grade, comment in sample_subjects:
        c.drawString(cols[0] * inch, y, name)
        c.drawString(cols[1] * inch, y, str(score))
        c.drawString(cols[2] * inch, y, grade)
        c.drawString(cols[3] * inch, y, comment)
        c.drawString(cols[4] * inch, y, "J. Smith")
        y -= 0.25 * inch

    # Summary
    y -= 0.2 * inch
    c.line(0.75 * inch, y + 0.15 * inch, width - 0.75 * inch, y + 0.15 * inch)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(1 * inch, y, "TOTAL: 382")
    c.drawString(3 * inch, y, "AVERAGE: 76.4")
    c.drawString(5 * inch, y, "MEAN GRADE: B+")

    # Signatures
    y -= 0.8 * inch
    c.drawString(0.75 * inch, y, "CLASS TEACHER'S REMARKS: A very promising performance.")
    y -= 0.4 * inch
    c.drawString(0.75 * inch, y, "SIGNATURE: ____________________")

    y -= 0.8 * inch
    c.setFont("Helvetica-Bold", 10)
    c.drawString(0.75 * inch, y, "HEADTEACHER'S REMARKS: Well done. Maintain this standard.")
    y -= 0.4 * inch
    sig_drawn = False
    if branding and branding.head_signature:
        try:
            if os.path.exists(branding.head_signature.path):
                c.drawImage(branding.head_signature.path, 1.5 * inch, y - 0.2 * inch, width=1.5 * inch, height=0.5 * inch, preserveAspectRatio=True, mask='auto')
                sig_drawn = True
        except Exception: pass
    
    if sig_drawn:
        c.drawString(0.75 * inch, y, "SIGNATURE:")
    else:
        c.drawString(0.75 * inch, y, "SIGNATURE: ____________________")

    if branding and branding.school_stamp:
        try:
            if os.path.exists(branding.school_stamp.path):
                c.drawImage(branding.school_stamp.path, width - 2.5 * inch, y - 0.5 * inch, width=1.2 * inch, height=1.2 * inch, mask='auto', preserveAspectRatio=True)
        except Exception: pass

    c.showPage()
    c.save()
    return response

@login_required
def broadsheet_view(request):
    school = request.user.school
    grade_id = request.GET.get('grade_id')
    assessment_id = request.GET.get('assessment_id')
    
    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school)
    
    data = []
    subjects = []
    if grade_id and assessment_id:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
        students = Student.objects.filter(grade=grade, school=school).order_by('last_name')
        subjects = Subject.objects.filter(school=school, grade_categories=grade.category)
        
        for student in students:
            row = {'student': student, 'marks': [], 'total': 0, 'avg': 0}
            count = 0
            for sub in subjects:
                mark = Mark.objects.filter(student=student, subject=sub, assessment=assessment).first()
                score = mark.score if mark else "-"
                row['marks'].append(score)
                if mark:
                    row['total'] += mark.score
                    count += 1
            row['avg'] = row['total'] / count if count > 0 else 0
            data.append(row)
            
    return render(request, 'portal/reports/broadsheet.html', {
        'grades': grades,
        'assessments': assessments,
        'subjects': subjects,
        'data': data,
        'selected_grade': grade_id,
        'selected_assessment': assessment_id
    })

# ----------------------------------------------------------------------
# 12. Timetabling Views
# ----------------------------------------------------------------------

@login_required
def timetable_dashboard(request):
    school = request.user.school
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    teachers = TeacherProfile.objects.filter(school=school)
    locations = Location.objects.filter(school=school)
    
    return render(request, 'portal/timetable/dashboard.html', {
        'streams': streams,
        'teachers': teachers,
        'locations': locations,
    })

@login_required
def timetable_periods(request):
    school = request.user.school
    periods = TimetablePeriod.objects.filter(school=school).prefetch_related('categories')
    all_categories = GradeCategory.objects.all()
    
    # Prepare automation helper data
    last_periods_by_cat = {}
    for cat in all_categories:
        last = TimetablePeriod.objects.filter(school=school, categories=cat).order_by('-sequence', '-end_time').first()
        if last:
            last_periods_by_cat[str(cat.id)] = {
                'sequence': last.sequence,
                'end_time': last.end_time.strftime('%H:%M'),
                'name': last.name
            }
    
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        name = request.POST.get('name')
        start = request.POST.get('start_time')
        end = request.POST.get('end_time')
        is_break = request.POST.get('is_break') == 'on'
        seq = request.POST.get('sequence', 0)
        category_ids = request.POST.getlist('categories')
        
        period = TimetablePeriod.objects.create(
            school=school,
            name=name,
            start_time=start,
            end_time=end,
            is_break=is_break,
            sequence=seq
        )
        if category_ids:
            period.categories.set(category_ids)
            
        messages.success(request, f"Period '{name}' created and synchronized with selected levels.")
        return redirect('portal:timetable_periods')
        
    import json
    return render(request, 'portal/timetable/periods.html', {
        'periods': periods,
        'all_categories': all_categories,
        'last_periods': json.dumps(last_periods_by_cat)
    })

@login_required
def delete_timetable_period(request, period_id):
    if request.user.role == User.Role.ADMIN:
        period = get_object_or_404(TimetablePeriod, id=period_id, school=request.user.school)
        name = period.name
        period.delete()
        messages.success(request, f"Period '{name}' deleted.")
    return redirect('portal:timetable_periods')

@login_required
def timetable_assignments(request):

    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    assignments = SubjectAssignment.objects.filter(school=school).select_related('teacher', 'subject', 'stream__grade')
    
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        teacher_id = request.POST.get('teacher_id')
        subject_id = request.POST.get('subject_id')
        stream_id = request.POST.get('stream_id')
        lessons_per_week = request.POST.get('lessons_per_week', 5)
        
        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        
        SubjectAssignment.objects.update_or_create(
            subject=subject,
            stream=stream,
            school=school,
            defaults={'teacher': teacher, 'lessons_per_week': lessons_per_week}
        )
        messages.success(request, f"Assigned {teacher.first_name} to {subject.name} in {stream}")
        return redirect('portal:timetable_assignments')
        
    return render(request, 'portal/timetable/assignments.html', {
        'teachers': teachers,
        'subjects': subjects,
        'streams': streams,
        'assignments': assignments
    })

@login_required
def edit_assignment_inline(request, assignment_id):
    school = request.user.school
    assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=school)
    
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        teacher_id = request.POST.get('teacher_id')
        subject_id = request.POST.get('subject_id')
        stream_id = request.POST.get('stream_id')
        lessons = request.POST.get('lessons_per_week', 5)
        
        assignment.teacher_id = teacher_id
        assignment.subject_id = subject_id
        assignment.stream_id = stream_id
        assignment.lessons_per_week = lessons
        assignment.save()
        
        # Return the read-only row
        return render(request, 'portal/timetable/partials/assignment_row.html', {'assignment': assignment})
        
    # GET request: return the editable row
    teachers = TeacherProfile.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    
    return render(request, 'portal/timetable/partials/assignment_edit_row.html', {
        'assignment': assignment,
        'teachers': teachers,
        'subjects': subjects,
        'streams': streams
    })

@login_required
def timetable_edit(request, stream_id):
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school, categories=stream.grade.category)
    days = TimetableEntry.Day.choices
    
    # Get existing entries
    entries = TimetableEntry.objects.filter(stream=stream, school=school).select_related('period', 'assignment__subject', 'assignment__teacher', 'location')
    
    # Structure entries for easy lookup in template: {(day, period_id): entry}
    grid_data = {}
    for entry in entries:
        grid_data[f"{entry.day}_{entry.period_id}"] = entry
        
    # Get available assignments for this stream to populate dropdowns
    available_assignments = SubjectAssignment.objects.filter(stream=stream, school=school).select_related('subject', 'teacher')
    
    return render(request, 'portal/timetable/grid_editor.html', {
        'stream': stream,
        'periods': periods,
        'days': days,
        'grid_data': grid_data,
        'available_assignments': available_assignments
    })

def self_can_schedule(stream, assignment, day, period, school):
    # Check if slot is taken in this stream
    if TimetableEntry.objects.filter(stream=stream, day=day, period=period, school=school).exists():
        return False
    # Check teacher availability
    if TimetableEntry.objects.filter(day=day, period=period, assignment__teacher=assignment.teacher, school=school).exists():
        return False
    # Check explicit un-availability
    if TeacherAvailability.objects.filter(teacher=assignment.teacher, day=day, period=period, school=school).exists():
        return False
    return True

def self_get_location(assignment, day, period, school):
    location = None
    if assignment.subject.requires_lab:
        available_labs = Location.objects.filter(school=school, is_lab=True)
        for lab in available_labs:
            if not TimetableEntry.objects.filter(day=day, period=period, location=lab, school=school).exists():
                location = lab
                break
    return location

@login_required
def auto_generate_timetable(request, stream_id):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    
    # 1. Validation
    assignments = list(SubjectAssignment.objects.filter(stream=stream, school=school))
    if not assignments:
        messages.error(request, f"No subject teachers assigned to {stream}. Please assign teachers first.")
        return redirect('portal:timetable_assignments')
        
    periods = TimetablePeriod.objects.filter(school=school, categories=stream.grade.category, is_break=False).order_by('sequence')
    if not periods:
        messages.error(request, f"No timetable periods defined for {stream.grade.category}. Please setup periods first.")
        return redirect('portal:timetable_periods')
        
    days = [d[0] for d in TimetableEntry.Day.choices]
    
    # 2. Clear existing entries for this stream
    TimetableEntry.objects.filter(stream=stream, school=school).delete()
    
    # 3. Simple Greedy Distributive Algorithm (Improved)
    
    total_lessons_scheduled = 0
    total_lessons_required = sum(a.lessons_per_week for a in assignments)
    
    # Randomize assignments order to avoid bias, but prioritize those with more lessons or lab requirements
    import random
    random.shuffle(assignments)
    # Sort: Hardest first (Lab required, then most lessons)
    assignments.sort(key=lambda a: (a.subject.requires_lab, a.lessons_per_week), reverse=True)
    
    # We try to fill the grid by spreading lessons across the week
    for assignment in assignments:
        lessons_needed = assignment.lessons_per_week
        lessons_scheduled = 0
        
        # Shuffle days so that it doesn't always start with Monday
        shuffled_days = list(days)
        random.shuffle(shuffled_days)
        
        # First pass: try to schedule at most 1 lesson per day to ensure distribution
        for day in shuffled_days:
            if lessons_scheduled >= lessons_needed: break
            
            for period in periods:
                if lessons_scheduled >= lessons_needed: break
                
                # Check constraints (Stream busy, Teacher busy, Explicit Unavailable, Lab needed)
                if not self_can_schedule(stream, assignment, day, period, school):
                    continue
                
                location = self_get_location(assignment, day, period, school)
                if assignment.subject.requires_lab and not location:
                    continue
                
                TimetableEntry.objects.create(
                    school=school, stream=stream, day=day, period=period,
                    assignment=assignment, location=location
                )
                lessons_scheduled += 1
                total_lessons_scheduled += 1
                break # Move to next day

        # Second pass: if still need more, allow second lesson per day
        if lessons_scheduled < lessons_needed:
            for day in shuffled_days:
                if lessons_scheduled >= lessons_needed: break
                for period in periods:
                    if lessons_scheduled >= lessons_needed: break
                    
                    if not self_can_schedule(stream, assignment, day, period, school):
                        continue
                    
                    location = self_get_location(assignment, day, period, school)
                    if assignment.subject.requires_lab and not location:
                        continue
                        
                    TimetableEntry.objects.create(
                        school=school, stream=stream, day=day, period=period,
                        assignment=assignment, location=location
                    )
                    lessons_scheduled += 1
                    total_lessons_scheduled += 1

    if total_lessons_scheduled == 0:
        messages.warning(request, "No lessons could be scheduled due to teacher or lab conflicts.")
    elif total_lessons_scheduled < total_lessons_required:
        messages.warning(request, f"Scheduled {total_lessons_scheduled} out of {total_lessons_required} required lessons. Some conflicts may exist.")
    else:
        messages.success(request, f"Timetable for {stream} generated successfully!")
        
    return redirect('portal:timetable_edit', stream_id=stream.id)

@login_required
def export_timetable_pdf(request, stream_id):
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school, categories=stream.grade.category).order_by('sequence')
    days = TimetableEntry.Day.choices
    entries = TimetableEntry.objects.filter(stream=stream, school=school).select_related('period', 'assignment__subject', 'assignment__teacher', 'location')
    
    grid_data = {}
    for entry in entries:
        grid_data[f"{entry.day}_{entry.period_id}"] = entry
        
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="Timetable_{stream.grade.name}_{stream.name}.pdf"'

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    doc = SimpleDocTemplate(response, pagesize=landscape(letter))
    elements = []
    styles = getSampleStyleSheet()

    # Title
    elements.append(Paragraph(f"{school.name.upper()}", styles['Title']))
    elements.append(Paragraph(f"CLASS TIMETABLE: {stream.grade.name} {stream.name}", styles['Heading2']))
    elements.append(Spacer(1, 0.2 * inch))

    # Table Data
    data = []
    header = ["Period"] + [d[1] for d in days]
    data.append(header)

    for period in periods:
        row = [f"{period.name}\n({period.start_time.strftime('%H:%M')} - {period.end_time.strftime('%H:%M')})"]
        for day_code, day_name in days:
            if period.is_break:
                row.append("BREAK")
            else:
                entry = grid_data.get(f"{day_code}_{period.id}")
                if entry:
                    loc = f"\n[{entry.location.name}]" if entry.location else ""
                    row.append(f"{entry.assignment.subject.name}\n{entry.assignment.teacher.first_name}{loc}")
                else:
                    row.append("-")
        data.append(row)

    # Styling
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.black),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
        ('BACKGROUND', (0, 1), (-1, -1), colors.whitesmoke),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
    ]))
    
    # Handle BREAK rows spanning
    for i, period in enumerate(periods, 1):
        if period.is_break:
            t.setStyle(TableStyle([
                ('BACKGROUND', (1, i), (-1, i), colors.beige),
                ('SPAN', (1, i), (-1, i)),
            ]))

    elements.append(t)
    doc.build(elements)
    return response

@login_required
def manage_locations(request):
    school = request.user.school
    locations = Location.objects.filter(school=school)
    
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        name = request.POST.get('name')
        is_lab = request.POST.get('is_lab') == 'on'
        
        Location.objects.create(school=school, name=name, is_lab=is_lab)
        messages.success(request, f"Location '{name}' added.")
        return redirect('portal:manage_locations')
        
    return render(request, 'portal/timetable/locations.html', {
        'locations': locations
    })

@login_required
def delete_location(request, location_id):
    if request.user.role == User.Role.ADMIN:
        location = get_object_or_404(Location, id=location_id, school=request.user.school)
        name = location.name
        location.delete()
        messages.success(request, f"Location '{name}' removed.")
    return redirect('portal:manage_locations')

@login_required
def manage_teacher_availability(request, teacher_id):
    school = request.user.school
    teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school).order_by('sequence')
    days = TimetableEntry.Day.choices
    
    # Get existing unavailabilities
    unavailabilities = TeacherAvailability.objects.filter(teacher=teacher, school=school)
    grid_data = {}
    for ua in unavailabilities:
        grid_data[f"{ua.day}_{ua.period_id}"] = True
        
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        day = request.POST.get('day')
        period_id = request.POST.get('period_id')
        period = get_object_or_404(TimetablePeriod, id=period_id, school=school)
        
        # Toggle availability
        ua, created = TeacherAvailability.objects.get_or_create(
            teacher=teacher,
            day=day,
            period=period,
            school=school
        )
        if not created:
            ua.delete()
            return HttpResponse('<div class="w-2 h-2 bg-emerald-500 rounded-full mx-auto"></div>')
        else:
            return HttpResponse('<div class="w-4 h-4 bg-rose-500/20 border border-rose-500/40 rounded flex items-center justify-center mx-auto text-[8px] text-rose-600 font-black">X</div>')

    return render(request, 'portal/timetable/teacher_availability.html', {
        'teacher': teacher,
        'periods': periods,
        'days': days,
        'grid_data': grid_data
    })

@login_required
def view_location_timetable(request, location_id):
    school = request.user.school
    location = get_object_or_404(Location, id=location_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school).order_by('sequence')
    days = TimetableEntry.Day.choices
    entries = TimetableEntry.objects.filter(location=location, school=school).select_related('period', 'assignment__subject', 'stream')
    
    grid_data = {}
    for entry in entries:
        grid_data[f"{entry.day}_{entry.period_id}"] = entry
        
    return render(request, 'portal/timetable/view_location.html', {
        'location': location,
        'periods': periods,
        'days': days,
        'grid_data': grid_data
    })

@login_required
def delete_all_timetable_entries(request, stream_id):
    if request.user.role == User.Role.ADMIN:
        school = request.user.school
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        TimetableEntry.objects.filter(stream=stream, school=school).delete()
        messages.success(request, f"Timetable for {stream} has been cleared.")
    return redirect('portal:timetable_edit', stream_id=stream_id)

@login_required
def save_timetable_entry(request):
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        school = request.user.school
        stream_id = request.POST.get('stream_id')
        day = request.POST.get('day')
        period_id = request.POST.get('period_id')
        assignment_id = request.POST.get('assignment_id')
        
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        period = get_object_or_404(TimetablePeriod, id=period_id, school=school)
        
        if not assignment_id:
            # Clear entry if empty
            TimetableEntry.objects.filter(stream=stream, day=day, period=period, school=school).delete()
            return render(request, 'portal/timetable/partials/grid_cell.html', {
                'stream': stream, 'day': day, 'period': period, 'available_assignments': SubjectAssignment.objects.filter(stream=stream, school=school).select_related('subject', 'teacher')
            })

        assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=school)
        available_assignments = SubjectAssignment.objects.filter(stream=stream, school=school).select_related('subject', 'teacher')
        
        # Conflict Check: Is the teacher busy elsewhere at this same time?
        conflict = TimetableEntry.objects.filter(
            day=day, 
            period=period, 
            assignment__teacher=assignment.teacher,
            school=school
        ).exclude(stream=stream).first()
        
        if conflict:
            return render(request, 'portal/timetable/partials/grid_cell.html', {
                'stream': stream, 'day': day, 'period': period, 'error': f"Conflict: {conflict.stream}", 'available_assignments': available_assignments
            })

        # Lab Check
        location = None
        if assignment.subject.requires_lab:
            available_labs = Location.objects.filter(school=school, is_lab=True)
            for lab in available_labs:
                if not TimetableEntry.objects.filter(day=day, period=period, location=lab, school=school).exists():
                    location = lab
                    break
            if not location:
                return render(request, 'portal/timetable/partials/grid_cell.html', {
                    'stream': stream, 'day': day, 'period': period, 'error': "No Lab Available", 'available_assignments': available_assignments
                })

        entry, created = TimetableEntry.objects.update_or_create(
            stream=stream,
            day=day,
            period=period,
            school=school,
            defaults={'assignment': assignment, 'location': location}
        )
        
        return render(request, 'portal/timetable/partials/grid_cell.html', {
            'stream': stream, 'day': day, 'period': period, 'entry': entry, 'available_assignments': available_assignments
        })
    
    return HttpResponse(status=400)

@login_required
def delete_timetable_entry(request):
    if request.method == 'POST' and request.user.role == User.Role.ADMIN:
        entry_id = request.POST.get('entry_id')
        entry = get_object_or_404(TimetableEntry, id=entry_id, school=request.user.school)
        entry.delete()
        return HttpResponse("Deleted")
    return HttpResponse(status=400)

@login_required
def view_class_timetable(request, stream_id):
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school, categories=stream.grade.category)
    days = TimetableEntry.Day.choices
    entries = TimetableEntry.objects.filter(stream=stream, school=school).select_related('period', 'assignment__subject', 'assignment__teacher')
    
    grid_data = {}
    for entry in entries:
        grid_data[f"{entry.day}_{entry.period_id}"] = entry
        
    return render(request, 'portal/timetable/view_class.html', {
        'stream': stream,
        'periods': periods,
        'days': days,
        'grid_data': grid_data
    })

@login_required
def view_teacher_timetable(request, teacher_id):
    school = request.user.school
    teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
    periods = TimetablePeriod.objects.filter(school=school)
    days = TimetableEntry.Day.choices
    entries = TimetableEntry.objects.filter(assignment__teacher=teacher, school=school).select_related('period', 'assignment__subject', 'stream')
    
    grid_data = {}
    for entry in entries:
        grid_data[f"{entry.day}_{entry.period_id}"] = entry
        
    return render(request, 'portal/timetable/view_teacher.html', {
        'teacher': teacher,
        'periods': periods,
        'days': days,
        'grid_data': grid_data
    })




