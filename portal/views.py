import os
import random
import string
import csv
import json
import io
import logging
import xlrd
import re
import openpyxl
from io import BytesIO
from decimal import Decimal
from datetime import timedelta
from PIL import Image, ImageDraw, ImageFont
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

from django.http import JsonResponse, HttpResponse, HttpResponseForbidden
from django.db import IntegrityError, models, transaction
from django.db.models import Q, Avg, Sum, Count
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib import messages
from django.utils import timezone
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.urls import reverse_lazy, reverse
from django.views.generic import ListView, DetailView
from django.core.mail import EmailMessage, send_mail
from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.tokens import default_token_generator
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.template.loader import render_to_string
from django.core.cache import cache

try:
    from allauth.socialaccount.models import SocialAccount
except ImportError:
    SocialAccount = None

from .models import (
    School, GradeDefinition, StreamDefinition, Student, 
    TeacherProfile, User, Subject, Mark, Assessment, SchoolBranding,
    SubjectAssignment, GradeCategory, Pathway, Book, BookCategory, Borrowing,
    FeeCategory, FeeStructure, StudentFee, Transaction,
    BlogCategory, BlogPost, UpgradeRequest, AcademicTerm, GradeScale, Track,
    SchoolEnabledPathway
)
from .forms import PasswordResetRequestForm

from reportlab.lib.pagesizes import letter, landscape
from reportlab.pdfgen import canvas
from reportlab.lib.units import inch
from reportlab.lib import colors

def add_pdf_watermark_and_footer(c, school):
    """
    Adds a 'TEST ONLY' watermark for free accounts and a marketing footer.
    For pro accounts, adds a subtle 'Powered by' footer.
    """
    width, height = c._pagesize
    if not school.is_paid:
        # Watermark
        c.saveState()
        c.setFont("Helvetica-Bold", 50)
        c.setStrokeColor(colors.lightgrey)
        c.setFillAlpha(0.1)
        c.translate(width/2, height/2)
        c.rotate(45)
        c.drawCentredString(0, 0, "TEST ONLY - FREE ACCOUNT")
        c.restoreState()

        # Footer message
        c.saveState()
        c.setFont("Helvetica-Oblique", 9)
        c.setFillAlpha(0.8)
        footer_msg = "Upgrade to Pro at mwalimuease.com to remove this watermark and unlock official reporting."
        c.drawCentredString(width/2, 0.4 * inch, footer_msg)
        c.restoreState()
    else:
        # Pro Footer
        c.saveState()
        c.setFont("Helvetica", 8)
        c.setFillAlpha(0.6)
        c.drawCentredString(width/2, 0.4 * inch, "Powered by Mwalimu Ease - The Future of Stress-Free School Management")
        c.restoreState()


def parse_assessment_weights(request, assessment_ids, default_weight=100.0):
    weights = {}
    valid_ids = []
    for aid in assessment_ids:
        if not aid:
            continue
        try:
            raw_val = request.GET.get(f'weight_{aid}', default_weight)
            if raw_val is None or str(raw_val).strip() == "":
                raw_val = default_weight
            weight = float(raw_val)
            weights[int(aid)] = weight
            valid_ids.append(int(aid))
        except (ValueError, TypeError):
            continue
    return weights, valid_ids


def get_pathway_enabled_subjects(school, pathway):
    subject_ids = []
    seen_ids = set()

    if not pathway:
        return Subject.objects.none()

    for track in pathway.tracks.all():
        for subject_id in track.available_subjects or []:
            try:
                subject_id = int(subject_id)
            except (TypeError, ValueError):
                continue
            if subject_id not in seen_ids:
                seen_ids.add(subject_id)
                subject_ids.append(subject_id)

    return Subject.objects.filter(
        school=school,
        id__in=subject_ids
    ).exclude(name__icontains="test").order_by('name')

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
        book.available_copies = max(0, book.available_copies + diff) # Adjust available copies based on change in total, clamped to 0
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
@require_POST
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
    students = Student.objects.filter(school=school).order_by('first_name', 'last_name')
    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    grades = GradeDefinition.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    
    if request.method == 'POST':
        book_id = request.POST.get('book')
        borrower_type = request.POST.get('borrower_type') # 'student' or 'teacher'
        borrower_id = request.POST.get('borrower_id')
        due_date = request.POST.get('due_date')
        
        book = get_object_or_404(Book, id=book_id, school=school)

        if book.available_copies <= 0:
            messages.error(request, "No copies available of this book.")
            return redirect('portal:issue_book')

        if not borrower_id:
            messages.error(request, "Please select a borrower.")
            return redirect('portal:issue_book')
        
        # Check if borrower already has an active borrowing for this book
        active_borrowing_exists = Borrowing.objects.filter(
            school=school,
            book=book,
            status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE]
        ).filter(
            models.Q(student_id=borrower_id) if borrower_type == 'student' else models.Q(teacher_id=borrower_id)
        ).exists()

        if active_borrowing_exists:
            messages.error(request, "This borrower already has an active borrowing for this book.")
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
            
        with transaction.atomic():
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
    grade_id = request.GET.get('grade_filter') or request.GET.get('grade_id')
    stream_id = request.GET.get('stream_filter') or request.GET.get('stream_id')
    pathway_id = request.GET.get('pathway_id') or request.GET.get('pathway')

    students = Student.objects.filter(school=school)
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    if pathway_id and pathway_id != 'all':
        students = students.filter(pathway_id=pathway_id)

    return render(request, 'portal/library/partials/student_options.html', {'students': students})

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
@require_POST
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
    """
    RESTRICTED ACCESS: 
    - Admins: View school-wide financial summary.
    - Class Teachers: Redirected to their specific class finance view.
    - Other Teachers: Access denied.
    """
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if teacher and teacher.is_class_teacher and teacher.assigned_stream:
            # If they are a class teacher, send them to their specific class view
            messages.info(request, f"Redirected to Finance for your class: {teacher.assigned_stream}")
            return redirect(f"{reverse('portal:stream_finance_view')}?stream={teacher.assigned_stream.id}")
        
        # Otherwise, they have no business here
        messages.error(request, "Access Denied: Only administrators or class teachers can access finance.")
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
    """
    RESTRICTED: Only administrators can create new fee categories.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage fee categories.")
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
def edit_fee_category(request, pk):
    """
    RESTRICTED: Only administrators can edit fee categories.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can modify fee categories.")
        return redirect('portal:dashboard')
    
    category = get_object_or_404(FeeCategory, id=pk, school=request.user.school)
    
    if request.method == 'POST':
        category.name = request.POST.get('name')
        category.description = request.POST.get('description')
        category.save()
        messages.success(request, f"Fee category '{category.name}' updated.")
        return redirect('portal:fee_categories')
    
    return render(request, 'portal/finance/edit_category.html', {'category': category})

@login_required
@require_POST
def delete_fee_category(request, pk):
    """
    RESTRICTED: Only administrators can delete fee categories.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete fee categories.")
        return redirect('portal:dashboard')
    
    category = get_object_or_404(FeeCategory, id=pk, school=request.user.school)
    name = category.name
    category.delete()
    messages.success(request, f"Fee category '{name}' deleted.")
    return redirect('portal:fee_categories')

@login_required
def fee_structure(request):
    """
    RESTRICTED: Only administrators can define the fee structure for different grades.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage the fee structure.")
        return redirect('portal:dashboard')
        
    school = request.user.school
    structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade')
    categories = FeeCategory.objects.filter(school=school)
    grades = GradeDefinition.objects.filter(school=school)
    active_term = AcademicTerm.objects.filter(school=school, is_active=True).first()
    
    if request.method == 'POST':
        if not active_term:
            messages.error(request, "Set an active academic term before creating a fee structure.")
            return redirect('portal:academic_term_settings')

        category_id = request.POST.get('category')
        grade_id = request.POST.get('grade')
        amount = request.POST.get('amount')
        term = str(active_term)
        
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
        'grades': grades,
        'active_term': active_term
    })

@login_required
def assign_fees_bulk(request):
    """
    RESTRICTED: Only administrators can assign fees in bulk to entire grades or streams.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can perform bulk fee assignments.")
        return redirect('portal:dashboard')
        
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade')
    
    if request.method == 'POST':
        grade_id = request.POST.get('grade')
        stream_id = request.POST.get('stream')
        structure_id = request.POST.get('structure')
        
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        structure = get_object_or_404(FeeStructure, id=structure_id, school=school)
        
        students = Student.objects.filter(school=school, grade=grade)
        if stream_id:
            students = students.filter(stream_id=stream_id)
            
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
        
        target_name = f"{grade.name}"
        if stream_id:
            stream = StreamDefinition.objects.get(id=stream_id, school=school)
            target_name += f" - {stream.name}"
            
        messages.success(request, f"Assigned fees to {count} students in {target_name}.")
        return redirect('portal:finance_dashboard')
        
    return render(request, 'portal/finance/assign_bulk.html', {
        'grades': grades,
        'structures': structures
    })

@login_required
def stream_finance_view(request):
    """
    RESTRICTED ACCESS:
    - Admins: Can view financial status of any stream.
    - Class Teachers: Can ONLY view the financial status of their assigned stream.
    """
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    
    selected_stream_id = request.GET.get('stream')
    
    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not (teacher and teacher.is_class_teacher and teacher.assigned_stream):
            messages.error(request, "Access Denied: You are not a class teacher.")
            return redirect('portal:dashboard')
        
        # If they are a class teacher, enforce that they only see THEIR stream
        if selected_stream_id != str(teacher.assigned_stream.id):
            messages.warning(request, "Access restricted to your assigned class.")
            return redirect(f"{reverse('portal:stream_finance_view')}?stream={teacher.assigned_stream.id}")

    selected_stream = None
    students_data = []
    
    if selected_stream_id:
        selected_stream = get_object_or_404(StreamDefinition, id=selected_stream_id, school=school)
        
        # Optimized: Use annotate to fetch totals in one query
        students = Student.objects.filter(school=school, stream=selected_stream).order_by('first_name', 'last_name').annotate(
            total_due_annotated=Sum('fees__amount_due'),
            total_paid_annotated=Sum('fees__transactions__amount')
        )
        
        for student in students:
            total_due = student.total_due_annotated or 0
            total_paid = student.total_paid_annotated or 0
            balance = total_due - total_paid
            
            students_data.append({
                'student': student,
                'total_due': total_due,
                'total_paid': total_paid,
                'balance': balance
            })
            
    return render(request, 'portal/finance/stream_view.html', {
        'grades': grades,
        'selected_stream': selected_stream,
        'students_data': students_data,
    })

@login_required
def download_stream_finance_xlsx(request, stream_id):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
        
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Finance - {stream.name}"
    
    # Headers
    headers = ["ADM No", "Student Name", "Total Due (KSH)", "Total Paid (KSH)", "Balance (KSH)"]
    ws.append(headers)
    
    # Data (Optimized with annotations)
    students = Student.objects.filter(school=school, stream=stream).order_by('first_name', 'last_name').annotate(
        total_due_annotated=Sum('fees__amount_due'),
        total_paid_annotated=Sum('fees__transactions__amount')
    )
    for student in students:
        total_due = student.total_due_annotated or 0
        total_paid = student.total_paid_annotated or 0
        balance = total_due - total_paid
        
        ws.append([
            student.admission_number,
            f"{student.first_name} {student.last_name}",
            float(total_due),
            float(total_paid),
            float(balance)
        ])
    
    # Styling (Optional but nice)
    from openpyxl.styles import Font
    for cell in ws[1]:
        cell.font = Font(bold=True)
        
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    
    filename = f"Finance_{stream.grade.name}_{stream.name}.xlsx".replace(" ", "_")
    response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

@login_required
def student_finance_detail(request, student_id):
    """
    RESTRICTED ACCESS:
    - Admins: Full access to any student's financial records.
    - Class Teachers: Access to students within their assigned class only.
    """
    school = request.user.school
    student = get_object_or_404(Student, id=student_id, school=school)
    
    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        # Check if teacher is the class teacher for THIS student's stream
        if not (teacher and teacher.is_class_teacher and teacher.assigned_stream_id == student.stream_id):
            messages.error(request, "Access Denied: You are not the class teacher for this student.")
            return redirect('portal:dashboard')

    fees = StudentFee.objects.filter(student=student).select_related('fee_structure__category')
    transactions = Transaction.objects.filter(student_fee__student=student).order_by('-date')
    
    # Fees that can still be assigned (those not already assigned)
    assigned_structure_ids = fees.values_list('fee_structure_id', flat=True)
    available_structures = FeeStructure.objects.filter(
        school=school
    ).exclude(id__in=assigned_structure_ids).select_related('category', 'grade').order_by('grade__name', 'category__name', 'term')
    
    # Determine if the current user has modification rights (Admin or Class Teacher for this student)
    can_modify = request.user.role == User.Role.ADMIN
    if not can_modify:
        teacher = getattr(request.user, 'teacher_profile', None)
        can_modify = teacher and teacher.is_class_teacher and teacher.assigned_stream_id == student.stream_id

    return render(request, 'portal/finance/student_detail.html', {
        'student': student,
        'fees': fees,
        'transactions': transactions,
        'available_structures': available_structures,
        'payment_methods': Transaction.Method.choices,
        'is_admin': request.user.role == User.Role.ADMIN,
        'can_modify': can_modify
    })

@login_required
def assign_fee_individual(request, student_id):
    """
    RESTRICTED: Admins or the student's Class Teacher can assign specific fees.
    """
    school = request.user.school
    student = get_object_or_404(Student, id=student_id, school=school)
    
    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not (teacher and teacher.is_class_teacher and teacher.assigned_stream_id == student.stream_id):
            messages.error(request, "Access Denied: You cannot assign fees to this student.")
            return redirect('portal:dashboard')
            
    if request.method == 'POST':
        structure_id = request.POST.get('structure')
        structure = get_object_or_404(FeeStructure, id=structure_id, school=school)
        
        if not StudentFee.objects.filter(student=student, fee_structure=structure).exists():
            StudentFee.objects.create(
                school=school,
                student=student,
                fee_structure=structure,
                amount_due=structure.amount
            )
            messages.success(request, f"Assigned {structure.category.name} to {student.first_name}.")
        else:
            messages.warning(request, "This fee is already assigned to the student.")
        return redirect('portal:student_finance_detail', student_id=student.id)

    return redirect('portal:student_finance_detail', student_id=student.id)

@login_required
@transaction.atomic
def record_payment(request):
    """
    RESTRICTED: Admins or the student's Class Teacher can record a payment transaction.
    """
    if request.method == 'POST':
        school = request.user.school
        student_fee_id = request.POST.get('student_fee_id')
        amount_str = request.POST.get('amount')
        method = request.POST.get('method')
        reference = request.POST.get('reference')
        
        student_fee = get_object_or_404(StudentFee, id=student_fee_id, school=school)
        
        # Permission Check
        if request.user.role != User.Role.ADMIN:
            teacher = getattr(request.user, 'teacher_profile', None)
            if not (teacher and teacher.is_class_teacher and teacher.assigned_stream == student_fee.student.stream):
                messages.error(request, "Access Denied: You cannot record payments for this student.")
                return redirect('portal:dashboard')

        try:
            amount = Decimal(amount_str)
        except (TypeError, ValueError):
            messages.error(request, "Invalid amount provided.")
            return redirect('portal:student_finance_detail', student_id=student_fee.student.id)

        Transaction.objects.create(
            school=school,
            student_fee=student_fee,
            amount=amount,
            method=method,
            reference=reference
        )
        messages.success(request, f"Payment of KSH {amount} recorded for {student_fee.student.first_name}.")
        return redirect('portal:student_finance_detail', student_id=student_fee.student.id)
    return redirect('portal:finance_dashboard')

@login_required
@transaction.atomic
def promote_students_view(request):
    """
    Promotes students based on the sequence defined in GradeDefinition.
    If a student is in the highest grade, they become ALUMNI.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can promote students.")
        return redirect('portal:dashboard')
    
    school = request.user.school
    
    if request.method == 'POST':
        grades = list(GradeDefinition.objects.filter(school=school).order_by('sequence'))
        if not grades:
            messages.warning(request, "Please define your school grades first.")
            return redirect('portal:structure')

        promotion_count = 0
        graduated_count = 0
        
        # IMPORTANT: Snapshot the list to prevent encountering the same student again in the same loop
        students = list(Student.objects.filter(school=school, is_alumni=False))
        current_year = timezone.now().year

        for student in students:
            if not student.grade: continue
            
            # Find current grade's index in the sorted list
            try:
                current_idx = next(i for i, g in enumerate(grades) if g.id == student.grade.id)
            except StopIteration: continue
                
            # Prepare to save previous state
            prev_grade = student.grade
            prev_stream = student.stream

            if current_idx + 1 < len(grades):
                next_grade = grades[current_idx + 1]
                target_stream = StreamDefinition.objects.filter(school=school, grade=next_grade, name__iexact=student.stream.name).first()
                if not target_stream:
                    target_stream = StreamDefinition.objects.filter(school=school, grade=next_grade).first()

                if target_stream:
                    student.previous_grade = prev_grade
                    student.previous_stream = prev_stream
                    student.previous_is_alumni = student.is_alumni
                    student.grade = next_grade
                    student.stream = target_stream
                    student.save()
                    promotion_count += 1
                else:
                    # Next grade exists but has no streams defined - treat as graduation
                    student.previous_grade = prev_grade
                    student.previous_stream = prev_stream
                    student.previous_is_alumni = student.is_alumni
                    student.is_alumni = True
                    student.graduation_year = current_year
                    student.grade = None
                    student.stream = None
                    student.save()
                    graduated_count += 1
            else:
                # Graduating student -> ALUMNI
                student.previous_grade = prev_grade
                student.previous_stream = prev_stream
                student.previous_is_alumni = student.is_alumni
                student.is_alumni = True
                student.graduation_year = current_year
                student.grade = None
                student.stream = None
                student.save()
                graduated_count += 1        
        msg = f"Successfully promoted {promotion_count} students."
        if graduated_count > 0:
            msg += f" {graduated_count} students graduated to Alumni registry."
        messages.success(request, msg + " Sawa.")
        return redirect('portal:student_list')
        
    return redirect('portal:student_list')

@login_required
@transaction.atomic
def revert_promotions_view(request):
    """
    Reverts the last promotion action for all students who have a 'previous_grade' set.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')
    
    school = request.user.school
    if request.method == 'POST':
        # Find ANY student that has history, active or alumni
        students = Student.objects.filter(school=school).exclude(previous_grade__isnull=True)
        revert_count = 0
        
        for student in students:
            # Move back
            student.grade = student.previous_grade
            student.stream = student.previous_stream

            # Reset life-cycle
            student.is_alumni = student.previous_is_alumni
            if not student.is_alumni:
                student.graduation_year = None

            # IMPORTANT: Clear the history so we don't revert again to the same thing
            student.previous_grade = None
            student.previous_stream = None
            student.previous_is_alumni = False

            student.save()
            revert_count += 1            
        if revert_count > 0:
            messages.success(request, f"Reverted promotion for {revert_count} students. Wamerudi madarasa yao ya zamani.")
        else:
            messages.info(request, "No promotion history found to revert.")
            
    return redirect('portal:student_list')

@login_required
def alumni_list_view(request):
    """
    Displays the Alumni Hub with graduation year filtering.
    """
    school = request.user.school
    alumni = Student.objects.filter(school=school, is_alumni=True).order_by('-graduation_year', 'last_name')
    
    year_filter = request.GET.get('year')
    if year_filter:
        alumni = alumni.filter(graduation_year=year_filter)
        
    # Get unique graduation years for filtering
    graduation_years = Student.objects.filter(school=school, is_alumni=True).values_list('graduation_year', flat=True).distinct().order_by('-graduation_year')
    
    return render(request, 'portal/students/alumni_list.html', {
        'alumni': alumni,
        'graduation_years': graduation_years,
        'selected_year': year_filter
    })

# ----------------------------------------------------------------------
# 13. Public Pages
# ----------------------------------------------------------------------

def landing_page(request):
    if request.user.is_authenticated:
        return redirect('portal:dashboard')
    return render(request, 'portal/public/landing.html')

def about_page(request):
    return render(request, 'portal/public/about.html')
def contact_page(request):
    return render(request, 'portal/public/contact.html')

def pricing_page(request):
    return render(request, 'portal/public/pricing.html')

@login_required
def support_page(request):
    # 0. User-based Rate Limiting (Abuse Prevention)
    rate_limit_key = f"support_rate_limit_{request.user.id}"
    request_count = cache.get(rate_limit_key, 0)
    
    if request_count >= 3:  # Max 3 requests per hour
        messages.error(request, "Too many support requests. Please try again in an hour.")
        return render(request, 'portal/public/support.html', {
            'name': request.user.get_full_name() or request.user.username,
            'email': request.user.email
        })

    if request.method == 'POST':
        name = request.user.get_full_name() or request.user.username
        email = request.user.email
        subject = request.POST.get('subject')
        message = request.POST.get('message')
        screenshot = request.FILES.get('screenshot')
        
        if not subject or not message:
            messages.error(request, "Please fill in all required fields.")
            return render(request, 'portal/public/support.html', {
                'name': name,
                'email': email
            })
        
        # 1. Validation and Compression of the Screenshot
        attached_file = None
        attached_filename = None
        attached_content_type = None
        
        if screenshot:
            # Server-side size validation: reject if > 10MB to prevent abuse
            if screenshot.size > 10 * 1024 * 1024:
                messages.error(request, "The uploaded screenshot is too large. Maximum file size is 10 MB.")
                return render(request, 'portal/public/support.html', {
                    'name': name,
                    'email': email
                })
            
            # Compress using Pillow
            try:
                img = Image.open(screenshot)
                # Convert to RGB (JPEG doesn't support RGBA)
                if img.mode in ('RGBA', 'LA', 'P'):
                    img = img.convert('RGB')
                
                # Downscale if extremely large (e.g. max width/height of 1920px)
                max_size = (1920, 1920)
                img.thumbnail(max_size, Image.Resampling.LANCZOS)
                
                # Save to bytes buffer as JPEG with compression quality 70
                buffer = BytesIO()
                img.save(buffer, format='JPEG', quality=70, optimize=True)
                compressed_content = buffer.getvalue()
                
                attached_file = compressed_content
                # Ensure the filename ends with .jpg
                base_name = os.path.splitext(screenshot.name)[0]
                attached_filename = f"{base_name}_compressed.jpg"
                attached_content_type = 'image/jpeg'
            except Exception as e:
                # If compression fails, fall back to original uploaded file
                screenshot.seek(0)
                attached_file = screenshot.read()
                attached_filename = screenshot.name
                attached_content_type = screenshot.content_type
        
        # 2. Construct and send email
        display_email = email or "Not provided on account"
        email_subject = f"[Mwalimu Ease Support] {subject} (from {email or name})"
        email_body = (
            f"Mwalimu Ease Support Inquiry\n"
            f"=============================\n\n"
            f"Name: {name}\n"
            f"Email: {display_email}\n"
            f"User ID: {request.user.id}\n"
            f"School: {request.user.school.name if request.user.school else 'N/A'} ({request.user.school.code if request.user.school else 'N/A'})\n"
            f"Subject: {subject}\n"
            f"Date/Time: {timezone.now().strftime('%Y-%m-%d %H:%M:%S')} (Africa/Nairobi)\n\n"
            f"Message:\n"
            f"-----------------------------\n"
            f"{message}\n"
            f"-----------------------------\n"
        )
        
        try:
            support_email = EmailMessage(
                subject=email_subject,
                body=email_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=['support@mwalimuease.com', 'wecarecenter790@gmail.com'],
                reply_to=[email] if email else None
            )
            
            if attached_file:
                support_email.attach(attached_filename, attached_file, attached_content_type)
            
            support_email.send(fail_silently=False)
            
            # Increment rate limit counter
            cache.set(rate_limit_key, request_count + 1, 3600) # 1 hour window
            
            messages.success(request, "Your support request has been sent successfully. We will get back to you shortly!")
            return redirect('portal:support')
        except Exception as e:
            messages.error(request, f"There was an error sending your message: {str(e)}. Please try again later.")
            return render(request, 'portal/public/support.html', {
                'name': name,
                'email': email
            })
            
    return render(request, 'portal/public/support.html', {
        'name': request.user.get_full_name() or request.user.username,
        'email': request.user.email
    })

def terms_page(request):
    return render(request, 'portal/public/terms.html')

def privacy_page(request):
    return render(request, 'portal/public/privacy.html')

@login_required
def subject_teachers_setup(request):
    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    assignments = SubjectAssignment.objects.filter(school=school).select_related('teacher', 'subject', 'stream__grade')\
        .exclude(subject__name__icontains="test")
    
    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        subject_id = request.POST.get('subject_id')
        stream_id = request.POST.get('stream_id')
        
        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        
        # Check if this subject is already assigned to another teacher in this stream
        existing = SubjectAssignment.objects.filter(
            subject=subject,
            stream=stream,
            school=school
        ).exclude(teacher=teacher).first()
        
        if existing:
            messages.error(request, f"{subject.name} is already assigned to {existing.teacher.first_name} in {stream.grade.name} {stream.name}. Each learning area can only have one teacher per stream.")
            return redirect('portal:subject_teachers_setup')
        
        # Create or update the assignment for this teacher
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
@require_POST
def delete_subject_teacher(request, assignment_id):
    assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=request.user.school)
    assignment.delete()
    messages.success(request, "Subject assignment removed.")
    return redirect('portal:subject_teachers_setup')

# --- AUTHENTICATION VIEWS ---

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
            logout(request)
            return redirect(self.next_page)
        return super().dispatch(request, *args, **kwargs)

def password_reset_request(request):
    if request.method == "POST":
        # Rate Limiting
        from .middleware import RateLimitMiddleware
        ip = RateLimitMiddleware(None).get_client_ip(request)
        cache_key = f"reset_limit_{ip}"
        reset_count = cache.get(cache_key, 0)
        
        if reset_count >= 5: # Limit to 5 attempts per window
            messages.error(request, "Too many reset attempts. Please try again in an hour.")
            return redirect('portal:password_reset')
            
        # Increment BEFORE sending to prevent bypass via engineering failures
        cache.set(cache_key, reset_count + 1, 3600)

        form = PasswordResetRequestForm(request.POST)
        if form.is_valid():
            school_code = form.cleaned_data['school_code']
            username = form.cleaned_data['username']
            
            try:
                schools = School.objects.filter(code__iexact=school_code)
                user = User.objects.filter(username__iexact=username, school__in=schools).first()
                
                if user:
                    school = user.school
                    
                    # Target email list: prioritize the dedicated school recovery_email
                    recipient_emails = []
                    if school.recovery_email:
                        recipient_emails.append(school.recovery_email)
                    
                    # Fallback: Find all admins for this school if no recovery email exists
                    if not recipient_emails:
                        admins = User.objects.filter(school=school, role=User.Role.ADMIN)
                        recipient_emails = [a.email for a in admins if a.email]
                    
                    if recipient_emails:
                        token = default_token_generator.make_token(user)
                        uid = urlsafe_base64_encode(force_bytes(user.pk))
                        domain = request.get_host()
                        protocol = 'https' if request.is_secure() else 'http'
                        
                        context = {
                            'user': user,
                            'protocol': protocol,
                            'domain': domain,
                            'uid': uid,
                            'token': token,
                            'school': school,
                        }
                        
                        subject = render_to_string('portal/public/password_reset_subject.txt', context).strip()
                        email_text = render_to_string('portal/public/password_reset_email_text.txt', context)
                        email_html = render_to_string('portal/public/password_reset_email.html', context)
                        
                        send_mail(
                            subject,
                            email_text,
                            None,
                            recipient_emails,
                            html_message=email_html,
                            fail_silently=False,
                        )
                
                return redirect('portal:password_reset_done')
                
            except (School.DoesNotExist, User.DoesNotExist):
                return redirect('portal:password_reset_done')
    else:
        form = PasswordResetRequestForm()
    
    return render(request, "portal/public/password_reset.html", {"form": form})

def generate_temp_password(length=10):
    """Generates a secure-ish random temporary password."""
    characters = string.ascii_letters + string.digits + "@#$%"
    return ''.join(random.choice(characters) for i in range(length))

@login_required
def admin_profile(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
    
    school = request.user.school
    context = {
        'school': school,
        'user': request.user
    }

    if request.method == 'POST':
        new_username = request.POST.get('username')
        new_password = request.POST.get('password')
        school_name = request.POST.get('school_name')
        
        if new_username:
            request.user.username = new_username
        
        if new_password:
            request.user.set_password(new_password)
            request.user.save()
            update_session_auth_hash(request, request.user)
        else:
            request.user.save()

        if school_name:
            school.name = school_name
        school.save()
            
        messages.success(request, "Settings updated successfully!")
        
        if new_password:
            # Pass via session (flash) instead of context to prevent leaking in logs/DevTools
            request.session['setup_u'] = request.user.username
            request.session['setup_p'] = new_password
            request.session['setup_s'] = school.name
            request.session['setup_c'] = school.code
            request.session['new_password_flash'] = new_password

        return redirect(reverse('portal:admin_profile') + '?updated=1')

    new_password = request.session.pop('new_password_flash', None)
    context['new_password'] = new_password
    context['updated'] = new_password is not None or request.GET.get('updated') == '1'
    return render(request, 'portal/admin_profile.html', context)

@login_required
def school_address(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
    
    school = request.user.school
    context = {
        'school': school,
        'user': request.user
    }

    if request.method == 'POST':
        address = request.POST.get('address', '').strip()
        school.address = address
        school.save()
        messages.success(request, "School address updated successfully!")
        return redirect(reverse('portal:school_address') + '?updated=1')

    context['updated'] = request.GET.get('updated') == '1'
    return render(request, 'portal/settings_address.html', context)

@login_required
def school_motto(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')
    
    school = request.user.school
    context = {
        'school': school,
        'user': request.user
    }

    if request.method == 'POST':
        motto = request.POST.get('motto', '').strip()
        school.motto = motto
        school.save()
        messages.success(request, "School motto updated successfully!")
        return redirect(reverse('portal:school_motto') + '?updated=1')

    context['updated'] = request.GET.get('updated') == '1'
    return render(request, 'portal/settings_motto.html', context)

@login_required
def download_credentials(request):
    # Retrieve from session (used after initial school setup)
    # This prevents leaking passwords in URL query parameters
    username = request.session.get('setup_u') or request.user.username
    password = request.session.get('setup_p') or "********"
    school_name = request.session.get('setup_s') or (request.user.school.name if request.user.school else "Mwalimu Ease")
    school_code = request.session.get('setup_c') or (request.user.school.code if request.user.school else "N/A")

    width, height = 1200, 1600
    background = (15, 23, 42)
    accent = (79, 70, 229)
    white = (255, 255, 255)
    light = (226, 232, 240)
    gold = (251, 191, 36)

    image = Image.new('RGB', (width, height), background)
    draw = ImageDraw.Draw(image)

    try:
        title_font = ImageFont.truetype('arialbd.ttf', 64)
        subtitle_font = ImageFont.truetype('arial.ttf', 32)
        body_font = ImageFont.truetype('arial.ttf', 28)
        small_font = ImageFont.truetype('arial.ttf', 22)
    except (IOError, OSError):
        logger.warning("Custom fonts not available, falling back to default font")
        title_font = ImageFont.load_default()
        subtitle_font = ImageFont.load_default()
        body_font = ImageFont.load_default()
        small_font = ImageFont.load_default()

    padding = 80
    draw.rectangle([(0, 0), (width, height)], fill=background)
    draw.rectangle([(padding, padding), (width - padding, 420)], fill=accent)

    draw.text((padding + 20, padding + 20), 'Welcome to Mwalimu Ease', font=title_font, fill=white)
    draw.text((padding + 20, padding + 110), 'Your school admin account is ready.', font=subtitle_font, fill=light)
    draw.text((padding + 20, padding + 180), 'Save this image and return anytime to keep your school running smoothly.', font=body_font, fill=light)

    card_top = 460
    card_left = padding
    card_right = width - padding
    card_bottom = 1120
    draw.rounded_rectangle([(card_left, card_top), (card_right, card_bottom)], radius=40, fill=light)

    draw.text((card_left + 40, card_top + 40), 'School Information', font=subtitle_font, fill=background)
    draw.text((card_left + 40, card_top + 110), f'School Name: {school_name}', font=body_font, fill=background)
    draw.text((card_left + 40, card_top + 160), f'School Code: {school_code}', font=body_font, fill=background)

    draw.text((card_left + 40, card_top + 240), 'Administrator Login', font=subtitle_font, fill=background)
    draw.text((card_left + 40, card_top + 310), f'Username: {username}', font=body_font, fill=background)
    draw.text((card_left + 40, card_top + 360), f'Temporary Password: {password}', font=body_font, fill=background)

    draw.line((card_left + 40, card_top + 430, card_right - 40, card_top + 430), fill=background, width=3)

    marketing_texts = [
        'Return to Mwalimu Ease anytime to complete setup, manage teachers,',
        'upload students, and generate beautiful report cards for your school.',
        'Your school is now one step closer to being paper-free and fully organised.'
    ]

    y_text = card_top + 470
    for line in marketing_texts:
        draw.text((card_left + 40, y_text), line, font=small_font, fill=(55, 65, 81))
        y_text += 42

    footer_top = card_bottom + 40
    draw.text((padding + 20, footer_top), 'Keep this image safe and share it only with your trusted school administrator.', font=small_font, fill=gold)
    draw.text((padding + 20, footer_top + 50), 'Mwalimu Ease • Stress-free school management for Kenyan schools', font=small_font, fill=light)

    output = io.BytesIO()
    image.save(output, format='PNG')
    output.seek(0)

    response = HttpResponse(output.getvalue(), content_type='image/png')
    response['Content-Disposition'] = f'attachment; filename="{school_code}_credentials.png"'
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
        is_social_user = SocialAccount and SocialAccount.objects.filter(user=user).exists()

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
        school_code = request.POST.get('school_code').strip().upper()
        recovery_email = request.POST.get('recovery_email')
        school_phone = request.POST.get('school_phone', '').strip()

        if School.objects.filter(code=school_code).exists():
            messages.error(request, f"The school code '{school_code}' is already taken. Please choose another one.")
            return render(request, 'portal/setup_school.html')

        try:
            with transaction.atomic():
                # 3. Create the School
                new_school = School.objects.create(
                    name=school_name,
                    code=school_code,
                    recovery_email=recovery_email
                    ,
                    phone=school_phone
                )

                # 4. Generate Credentials
                user_email = user.email
                if not user_email:
                    social_acc = SocialAccount and SocialAccount.objects.filter(user=user).first()
                    if social_acc:
                        user_email = social_acc.extra_data.get('email', '')

                if user_email:
                    generated_username = user_email.strip().lower()
                else:
                    prefix = "".join([word[0] for word in school_name.split() if word]).upper()
                    if not prefix:
                        prefix = "SCH"
                    generated_username = f"{prefix}{random.randint(1000, 9999)}"

                # Ensure username uniqueness
                base_username = generated_username
                counter = 1
                while User.objects.filter(username=generated_username).exists():
                    generated_username = f"{base_username}{counter}"
                    counter += 1

                cleaned_school_name = re.sub(r'[^a-z0-9]', '', school_name.lower())
                temp_password = cleaned_school_name or generate_temp_password()

                # Store them temporarily in the school object
                new_school.temp_admin_username = generated_username
                new_school.temp_admin_password = temp_password
                new_school.save()

                # 5. Create the Local Admin User
                new_admin = User.objects.create_user(
                    username=generated_username,
                    password=temp_password,
                    email=user_email,
                    school=new_school
                )
                new_admin.role = 'ADMIN'
                new_admin.is_staff = True
                new_admin.has_completed_setup = True
                new_admin.save()
                
                # 6. Link CURRENT Google user to the school as an admin too
                user.school = new_school
                user.role = 'ADMIN'
                user.has_completed_setup = False
                if user_email and not user.email:
                    user.email = user_email
                user.save()

                # Securely store setup credentials in session for the PDF download
                request.session['setup_u'] = generated_username
                request.session['setup_p'] = temp_password
                request.session['setup_s'] = school_name
                request.session['setup_c'] = school_code

                return render(request, 'portal/setup_success.html', {
                    'username': generated_username,
                    'password': temp_password,
                    'school_name': school_name,
                    'school_code': school_code
                })
        except Exception as e:
            messages.error(request, f"An error occurred during setup: {str(e)}. Please try again.")
            return render(request, 'portal/setup_school.html')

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

        # Clear setup session keys
        request.session.pop('setup_u', None)
        request.session.pop('setup_p', None)
        request.session.pop('setup_s', None)
        request.session.pop('setup_c', None)
        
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
            social_acc = SocialAccount and SocialAccount.objects.filter(user=user).first()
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

    # 40-Day Free Trial Activation (Runs once on first dashboard sign-in)
    if not school.is_paid and school.pro_expiry_date is None:
        try:
            school.is_paid = True
            school.pro_expiry_date = timezone.now().date() + timedelta(days=40)
            school.save(update_fields=['is_paid', 'pro_expiry_date'])
            messages.success(request, f"Welcome! We've activated a 40-day free Pro trial for {school.name}.")
        except Exception:
            logger.error("Failed to activate free trial for school %s", school.pk, exc_info=True)
            messages.warning(request, "We couldn't activate your free trial automatically. Please contact support.")

    # If setup not finished, handle appropriately

    if not user.has_completed_setup:
        # If this is a Google/social user who has a school, they're done — mark complete and proceed
        if SocialAccount and SocialAccount.objects.filter(user=user).exists():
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
    student_count = Student.objects.filter(school=school, is_alumni=False).count()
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
        'recent_students': Student.objects.filter(school=school, is_alumni=False).order_by('-id')[:5],
    }

    return render(request, 'portal/dashboards/dashboard_main.html', context)

@login_required
def download_student_template(request):
    template_type = request.GET.get('type')
    wb = openpyxl.Workbook()
    ws = wb.active

    if template_type == 'senior':
        ws.title = "Senior Students Template"
        headers = ["First Name", "Last Name", "Gender", "Admission Number", "Assessment Number", "Pathway"]
        ws.append(headers)
        # Add 3 examples with different Kenyan CBE pathways (STEM, Social Sciences, Arts and Sports Science)
        ws.append(["Jane", "Smith", "F", "ADM/101", "A100000001", "STEM"])
        ws.append(["James", "Karanja", "M", "ADM/102", "A100000002", "Social Sciences"])
        ws.append(["Mercy", "Achieng", "F", "ADM/103", "A100000003", "Arts and Sports Science"])

        for i, width in enumerate([15, 15, 10, 20, 20, 25], 1):
            ws.column_dimensions[get_column_letter(i)].width = width

        filename = "senior_student_upload_template.xlsx"
    else:
        ws.title = "Students Template"
        headers = ["First Name", "Last Name", "Gender", "Admission Number", "Assessment Number"]
        ws.append(headers)
        ws.append(["John", "Doe", "M", "ADM/001", "123456789"])

        for i, width in enumerate([15, 15, 10, 20, 20], 1):
            ws.column_dimensions[get_column_letter(i)].width = width

        filename = "student_upload_template.xlsx"

    # Freeze header
    ws.freeze_panes = "A2"

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

@login_required
def bulk_upload_students(request):
    """
    RESTRICTED: Only administrators can perform bulk student uploads.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can perform bulk uploads.")
        return redirect('portal:dashboard')

    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')


    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            from .models import Pathway

            first_names = request.POST.getlist('first_name')
            last_names = request.POST.getlist('last_name')
            genders = request.POST.getlist('gender')
            admission_numbers = request.POST.getlist('admission_number')
            assessment_numbers = request.POST.getlist('assessment_number')
            stream_ids = request.POST.getlist('stream_id')
            grade_ids = request.POST.getlist('grade_id')
            pathway_ids = request.POST.getlist('pathway_id')

            created_count = 0
            failed_rows = []
            for i in range(len(first_names)):
                # If stream_id provided use it; otherwise try grade_id for grades without streams
                if not first_names[i] or not last_names[i] or not admission_numbers[i]:
                    failed_rows.append(f"Row {i+1}: Missing required fields.")
                    continue

                try:
                    pathway = None
                    if stream_ids and i < len(stream_ids) and stream_ids[i]:
                        # Stream provided
                        stream = StreamDefinition.objects.get(id=stream_ids[i], school=school)
                        target_grade = stream.grade
                        target_stream = stream
                    else:
                        # Expect grade_id to be provided for grade-only registration
                        if not grade_ids or i >= len(grade_ids) or not grade_ids[i]:
                            failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): Missing class assignment (stream or grade).")
                            continue
                        try:
                            target_grade = GradeDefinition.objects.get(id=grade_ids[i], school=school)
                        except GradeDefinition.DoesNotExist:
                            failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): Selected Grade not found.")
                            continue
                        # Ensure grade has no streams (students must go to streams if streams exist)
                        if target_grade.streams.exists():
                            failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): Grade {target_grade.name} has defined streams; select a stream instead.")
                            continue
                        target_stream = None

                    # Check if pathway is required for this grade
                    if target_grade.requires_pathway:
                        if i >= len(pathway_ids) or not pathway_ids[i]:
                            failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): Pathway is required for {target_grade.name}.")
                            continue
                        try:
                            pathway = Pathway.objects.get(id=pathway_ids[i])
                        except Pathway.DoesNotExist:
                            failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): Selected pathway not found.")
                            continue

                    Student.objects.create(
                        first_name=first_names[i],
                        last_name=last_names[i],
                        gender=genders[i] if i < len(genders) else None,
                        admission_number=admission_numbers[i],
                        assessment_number=assessment_numbers[i],
                        grade=target_grade,
                        stream=target_stream,
                        pathway=pathway,
                        school=school
                    )
                    created_count += 1
                except Exception as e:
                    failed_rows.append(f"Row {i+1} ({admission_numbers[i]}): {str(e)}")

            if created_count > 0:
                messages.success(request, f"Successfully uploaded {created_count} students.")
                # We'll use a special tag for confetti
                request.session['show_confetti'] = True

            if failed_rows:
                for error in failed_rows[:10]: # Limit to 10 messages to avoid flooding
                    messages.error(request, error)
                if len(failed_rows) > 10:
                    messages.error(request, f"...and {len(failed_rows) - 10} more errors.")

            return redirect('portal:student_list')            

        excel_file = request.FILES.get('file')
        paste_data = request.POST.get('paste_data', '').strip()
        stream_id = request.POST.get('stream_id')
        grade_id = request.POST.get('grade_id')

        if not paste_data and not excel_file:
            messages.error(request, "Please upload a file or paste CSV/JSON text.")
            return redirect('portal:bulk_upload')

        # Allow either a stream selection OR a grade-only selection (for schools without streams)
        if not stream_id and not grade_id:
            messages.error(request, "Please select a Stream or a Grade (if the grade has no streams).")
            return redirect('portal:bulk_upload')

        batch_stream = None
        batch_grade = None
        if stream_id:
            try:
                batch_stream = StreamDefinition.objects.get(id=stream_id, school=school)
                batch_grade = batch_stream.grade
            except StreamDefinition.DoesNotExist:
                messages.error(request, "Selected Stream not found.")
                return redirect('portal:bulk_upload')
        else:
            try:
                batch_grade = GradeDefinition.objects.get(id=grade_id, school=school)
            except GradeDefinition.DoesNotExist:
                messages.error(request, "Selected Grade not found.")
                return redirect('portal:bulk_upload')
            # If grade actually has streams, require selecting a stream instead
            if batch_grade.streams.exists():
                messages.error(request, f"Grade {batch_grade.name} has defined streams; please select a specific stream.")
                return redirect('portal:bulk_upload')

        try:
            raw_data = []
            headers = []
            parsed_type = ""

            if paste_data:
                # Try JSON first, then fallback to CSV
                try:
                    parsed = json.loads(paste_data)
                    if not isinstance(parsed, list):
                        raise ValueError("JSON text must be a list of student records.")
                    raw_data = parsed
                    parsed_type = "json"
                except (json.JSONDecodeError, ValueError):
                    try:
                        reader = csv.reader(io.StringIO(paste_data))
                        for row in reader:
                            if any(cell.strip() for cell in row):
                                raw_data.append(row)
                        if raw_data:
                            headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                            raw_data = raw_data[1:]
                            parsed_type = "csv"
                        else:
                            raise ValueError("No CSV rows found in pasted content.")
                    except (ValueError, csv.Error, json.JSONDecodeError, UnicodeDecodeError) as e:
                        logger.warning("Failed to parse pasted bulk upload content: %s", e)
                        messages.error(request, "Could not parse pasted content. Please provide valid CSV or JSON.")
                        return redirect('portal:bulk_upload')
            else:
                # Content-based recognition (Sniffing)
                head = excel_file.read(1024)
                excel_file.seek(0) # Reset pointer

                # 1. Check for XLSX (starts with PK signature for zip)
                if head.startswith(b'PK\x03\x04'):
                    parsed_type = "xlsx"
                    wb = openpyxl.load_workbook(excel_file, data_only=True)
                    ws = wb.active
                    for row in ws.iter_rows(values_only=True):
                        if any(row): raw_data.append(list(row))
                    if raw_data:
                        headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                        raw_data = raw_data[1:]

                # 2. Check for legacy XLS (starts with D0 CF 11 E0)
                elif head.startswith(b'\xd0\xcf\x11\xe0'):
                    parsed_type = "xls"
                    wb = xlrd.open_workbook(file_contents=excel_file.read())
                    ws = wb.sheet_by_index(0)
                    for r_idx in range(ws.nrows):
                        row = ws.row_values(r_idx)
                        if any(row): raw_data.append(row)
                    if raw_data:
                        headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                        raw_data = raw_data[1:]

                # 3. Check for HTML Table (often used as fake XLS)
                elif b'<table' in head.lower() or b'<html' in head.lower() or b'<!doctype html' in head.lower():
                    parsed_type = "html_xls"
                    excel_file.seek(0)
                    try:
                        content = excel_file.read().decode('utf-8')
                    except UnicodeDecodeError:
                        excel_file.seek(0)
                        content = excel_file.read().decode('latin-1')
                    rows = re.findall(r'<tr[^>]*>(.*?)</tr>', content, re.DOTALL | re.IGNORECASE)
                    for row in rows:
                        cells = re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.DOTALL | re.IGNORECASE)
                        clean_cells = [re.sub(r'<[^>]+>', '', cell).replace(' ', ' ').strip() for cell in cells]
                        if any(clean_cells):
                            raw_data.append(clean_cells)
                    if raw_data:
                        headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                        raw_data = raw_data[1:]

                else:
                    decoded_head = head.decode('utf-8-sig', errors='ignore').strip()
                    if decoded_head.startswith(('[', '{')):
                        try:
                            raw_data = json.load(excel_file)
                            if isinstance(raw_data, list):
                                parsed_type = "json"
                        except json.JSONDecodeError:
                            excel_file.seek(0)

                    if not parsed_type:
                        parsed_type = "csv"
                        try:
                            content = excel_file.read().decode('utf-8-sig')
                            excel_file.seek(0)
                            dialect = csv.Sniffer().sniff(content[:2048])
                            reader = csv.reader(io.StringIO(content), dialect)
                        except (csv.Error, UnicodeDecodeError):
                            excel_file.seek(0)
                            content = excel_file.read().decode('utf-8-sig')
                            reader = csv.reader(io.StringIO(content))
                        for row in reader:
                            if any(row): raw_data.append(row)
                        if raw_data:
                            headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                            raw_data = raw_data[1:]

            if not raw_data:
                messages.error(request, "The file appears to be empty or invalid.")
                return redirect('portal:bulk_upload')

            def find_idx(keywords):
                for i, h in enumerate(headers):
                    if any(k in h for k in keywords):
                        return i
                return -1

            idx_f_name = find_idx(['first name', 'fname', 'first_name'])
            idx_l_name = find_idx(['last name', 'lname', 'surname', 'last_name'])
            idx_full_name = find_idx(['full name', 'name', 'student name', 'names', 'student_name'])
            idx_gender = find_idx(['gender', 'sex', 'gender_'])
            idx_adm = find_idx(['admission no', 'adm no', 'admission number', 'admission', 'adm', 'adm_no'])
            idx_asm = find_idx(['ass no', 'assessment number', 'assessment no', 'assessment', 'asm', 'asm_no'])
            idx_pathway = find_idx(['pathway', 'path', 'specialization', 'stream_pathway', 'track'])

            # Determine next ADM
            existing_adms = Student.objects.filter(school=school).values_list('admission_number', flat=True)
            next_adm_int = 0
            for adm in existing_adms:
                try:
                    num = int(str(adm).strip())
                    if num > next_adm_int: next_adm_int = num
                except (ValueError, TypeError):
                    continue

            # Pre-scan for manual ADMs
            if parsed_type != "json":
                for row in raw_data:
                    try:
                        val = row[idx_adm] if idx_adm != -1 else None
                        if val:
                            num = int(str(val).strip())
                            if num > next_adm_int: next_adm_int = num
                    except (ValueError, TypeError, IndexError):
                        continue
            else:
                for entry in raw_data:
                    val = next((v for k, v in entry.items() if any(kw in k.lower() for kw in ['admission', 'adm'])), None)
                    if val:
                        try:
                            num = int(str(val).strip())
                            if num > next_adm_int: next_adm_int = num
                        except (ValueError, TypeError):
                            continue

            next_adm_int += 1
            students_data = []
            has_errors = False

            for i, item in enumerate(raw_data, start=2):
                f_name, l_name, gender, adm_no, asm_no, pathway_name = "", "", "", "", "", ""
                
                if parsed_type == "json":
                    def get_json_val(kws):
                        for k, v in item.items():
                            if any(kw in k.lower() for kw in kws): return str(v).strip()
                        return ""
                    f_name = get_json_val(['first name', 'fname', 'first_name'])
                    l_name = get_json_val(['last name', 'lname', 'surname', 'last_name'])
                    if not f_name or not l_name:
                        full_name = get_json_val(['full name', 'name', 'student name', 'names', 'student_name'])
                        if full_name:
                            parts = full_name.split()
                            if len(parts) >= 1: f_name = parts[0]
                            if len(parts) >= 2: l_name = parts[1]
                    gender_val = get_json_val(['gender', 'sex', 'gender_']).upper()
                    adm_no = get_json_val(['admission no', 'adm no', 'admission number', 'admission', 'adm', 'adm_no'])
                    asm_no = get_json_val(['ass no', 'assessment number', 'assessment no', 'assessment', 'asm', 'asm_no'])
                    pathway_name = get_json_val(['pathway', 'path', 'specialization', 'stream_pathway', 'track'])
                else:
                    def get_item_val(idx):
                        if idx != -1 and idx < len(item) and item[idx] is not None:
                            return str(item[idx]).strip()
                        return ""
                    f_name = get_item_val(idx_f_name)
                    l_name = get_item_val(idx_l_name)
                    if (not f_name or not l_name) and idx_full_name != -1:
                        full_name = get_item_val(idx_full_name)
                        if full_name:
                            parts = full_name.split()
                            if len(parts) >= 1: f_name = parts[0]
                            if len(parts) >= 2: l_name = parts[1]
                    gender_val = get_item_val(idx_gender).upper()
                    adm_no = get_item_val(idx_adm)
                    asm_no = get_item_val(idx_asm)
                    pathway_name = get_item_val(idx_pathway)

                if gender_val in ['MALE', 'M', 'BOY']: gender = 'M'
                elif gender_val in ['FEMALE', 'F', 'GIRL']: gender = 'F'

                is_auto_adm = False
                if not adm_no:
                    adm_no = str(next_adm_int)
                    next_adm_int += 1
                    is_auto_adm = True

                error = None
                if not f_name or not l_name: error = "Missing Name."
                elif Student.objects.filter(admission_number=adm_no, school=school).exists():
                    error = f"ADM {adm_no} exists."
                
                # Resilient pathway resolution
                pathway_id = None
                pathway_obj = None
                if pathway_name:
                    from django.db.models import Q
                    from .models import Pathway
                    pathway_obj = Pathway.objects.filter(
                        Q(name__iexact=pathway_name) | 
                        Q(code__iexact=pathway_name) |
                        Q(name__icontains=pathway_name) |
                        Q(code__icontains=pathway_name)
                    ).first()
                    if pathway_obj:
                        pathway_id = pathway_obj.id
                        pathway_name = pathway_obj.name

                if batch_grade.requires_pathway:
                    if not pathway_obj:
                        if pathway_name:
                            error = f"Pathway '{pathway_name}' not found. Use: STEM, Social Sciences, or Arts and Sports Science."
                        else:
                            error = "Pathway is required for this grade."
                
                if error: has_errors = True

                students_data.append({
                    'row_idx': i,
                    'first_name': f_name, 'last_name': l_name, 'gender': gender,
                    'admission_number': adm_no, 'assessment_number': asm_no,
                    'grade_name': batch_grade.name, 'stream_name': batch_stream.name if batch_stream else '', 'stream_id': batch_stream.id if batch_stream else '',
                    'grade_id': batch_grade.id, 'pathway_name': pathway_name, 'pathway_id': pathway_id,
                    'error': error, 'is_auto_adm': is_auto_adm
                })

            has_pathways_in_upload = any(s.get('pathway_name') or s.get('pathway_id') for s in students_data)

            return render(request, 'portal/students/bulk_upload_confirm.html', {
                'students': students_data,
                'has_errors': has_errors,
                'has_pathways': has_pathways_in_upload or batch_grade.requires_pathway
            })


        except Exception as e:
            messages.error(request, f"File error: {str(e)}")
            return redirect('portal:bulk_upload')

    return render(request, 'portal/students/bulk_upload_form.html', {'grades': grades})

@login_required
def add_teacher(request):
    """
    RESTRICTED: Only administrators can add new teachers or staff members to the system.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can add teachers.")
        return redirect('portal:dashboard')

    school = request.user.school
    default_password = f"{school.name.replace(' ', '')}2026"

    if request.method == 'POST':
        f_name = request.POST.get('first_name', '').strip()
        l_name = request.POST.get('last_name', '').strip()
        role = request.POST.get('role', User.Role.TEACHER)

        if not f_name or not l_name:
            messages.error(request, "First name and Last name are required.")
            return redirect('portal:add_teacher')
        
        if len(f_name.split()) > 1 or len(l_name.split()) > 1:
            messages.error(request, "Only a single name is allowed in each box (no spaces).")
            return redirect('portal:add_teacher')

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
            'school_name': school.name,
            'school_code': school.code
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
        teacher.first_name = request.POST.get('first_name', '').strip()
        teacher.last_name = request.POST.get('last_name', '').strip()

        if len(teacher.first_name.split()) > 1 or len(teacher.last_name.split()) > 1:
            messages.error(request, "Only a single name is allowed in each box (no spaces).")
            return redirect('portal:edit_teacher', pk=pk)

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
@require_POST
def delete_teacher(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    teacher = get_object_or_404(TeacherProfile, id=pk, school=request.user.school)
    user = teacher.user
    
    name = f"{teacher.first_name} {teacher.last_name}"
    user.delete() # This will also delete the profile via CASCADE
    
    messages.success(request, f"Teacher {name} has been removed from the system.")
    return redirect('portal:teacher_list')

@login_required
def add_student(request):
    """
    RESTRICTED: 
    - Admins: Can add students to any grade/stream.
    - Class Teachers: Can only add students to their assigned stream.
    """
    from .models import Pathway
    
    school = request.user.school
    
    # Permission & Data Scope Check
    if request.user.role == User.Role.ADMIN:
        grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    else:
        teacher = getattr(request.user, 'teacher_profile', None)
        if teacher and teacher.is_class_teacher and teacher.assigned_grade_id and teacher.assigned_stream_id:
            # Only show their own grade/stream
            grades = GradeDefinition.objects.filter(id=teacher.assigned_grade_id).prefetch_related('streams')
        else:
            messages.error(request, "Access Denied: You are not authorized to enroll students or your class assignment is missing.")
            return redirect('portal:dashboard')
    from .models import SchoolEnabledPathway
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
        ).distinct()

    

    if request.method == 'POST':
        f_name = request.POST.get('first_name', '').strip()
        l_name = request.POST.get('last_name', '').strip()

        if len(f_name.split()) > 1 or len(l_name.split()) > 1:
            messages.error(request, "Only a single name is allowed in each box (no spaces).")
            return redirect('portal:add_student')

        stream_id = request.POST.get('stream')
        grade_id = request.POST.get('grade_id')

        selected_stream = None
        target_grade = None

        if stream_id:
            selected_stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            target_grade = selected_stream.grade

            # Security check for teacher POST
            if request.user.role != User.Role.ADMIN:
                if selected_stream.id != teacher.assigned_stream_id:
                    messages.error(request, "Access Denied: You can only enroll students in your own class.")
                    return redirect('portal:add_student')
        else:
            # grade-only enrollment
            if not grade_id:
                messages.error(request, "Please select a Stream or Grade.")
                return redirect('portal:add_student')
            target_grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
            # If grade has streams, require selecting a stream
            if target_grade.streams.exists():
                messages.error(request, f"Grade {target_grade.name} has defined streams; please select a stream.")
                return redirect('portal:add_student')

        # Check if pathway is required for this grade
        if target_grade and target_grade.requires_pathway:
            pathway_id = request.POST.get('pathway')
            if not pathway_id:
                messages.error(request, f"Pathway selection is required for {target_grade.name}.")
                return redirect('portal:add_student')
            try:
                pathway = Pathway.objects.get(id=pathway_id)
            except Pathway.DoesNotExist:
                messages.error(request, "Selected pathway not found.")
                return redirect('portal:add_student')
        else:
            pathway = None

        try:
            student = Student.objects.create(
                first_name=f_name,
                last_name=l_name,
                gender=request.POST.get('gender'),
                admission_number=request.POST.get('admission_number'),
                assessment_number=request.POST.get('assessment_number'),
                grade=target_grade,
                stream=selected_stream,
                pathway=pathway,
                school=school
            )
        except IntegrityError as exc:
            if 'unique_adm_per_school' in str(exc):
                messages.error(request, "Duplicate admission number for this school. Please use a different admission number.")
                return redirect('portal:add_student')
            raise

        # Handle Photo
        photo_file = request.FILES.get('photo')
        photo_base64 = request.POST.get('photo_base64')

        if photo_file:
            student.photo = photo_file
            student.save()
        elif photo_base64 and photo_base64.startswith('data:image'):
            import base64
            from django.core.files.base import ContentFile
            format, imgstr = photo_base64.split(';base64,')
            ext = format.split('/')[-1]
            data = ContentFile(base64.b64decode(imgstr), name=f"student_{student.id}.{ext}")
            student.photo = data
            student.save()

        messages.success(request, f"Student {f_name} enrolled successfully.")
        return redirect('portal:student_list')

    return render(request, 'portal/students/add_student_form.html', {'grades': grades, 'pathways': pathways})

@login_required
def teacher_list(request):
    teachers = TeacherProfile.objects.filter(school=request.user.school)
    return render(request, 'portal/teachers/teacher_list.html', {'teachers': teachers})

@login_required
def student_list(request):
    school = request.user.school
    # Only show active students (not alumni)
    students = Student.objects.filter(school=school, is_alumni=False).select_related('grade', 'stream')

    # 1. Search Logic
    search_query = request.GET.get('search', '').strip()
    if search_query:
        from django.db.models import Q
        tokens = search_query.split()
        if len(tokens) > 1:
            # Tokenized search for better name matching (e.g., "Chebet Ann" matches "Ann Chebet")
            query_filter = Q()
            for token in tokens:
                query_filter &= (
                    Q(first_name__icontains=token) |
                    Q(last_name__icontains=token) |
                    Q(admission_number__icontains=token)
                )
            students = students.filter(query_filter)
        else:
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

    # 3. Sorting Logic
    sort_by = request.GET.get('sort', 'name')
    if sort_by == 'admission':
        students = students.order_by('admission_number', 'first_name', 'last_name')
    elif sort_by == 'assessment':
        students = students.order_by('assessment_number', 'first_name', 'last_name')
    else:  # Default to name
        students = students.order_by('first_name', 'last_name')
        
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')

    show_confetti = request.session.pop('show_confetti', False)

    return render(request, 'portal/students/student_list.html', {
        'students': students,
        'grades': grades,
        'search_query': search_query,
        'selected_grade': grade_id,
        'selected_stream': stream_id,
        'sort_by': sort_by,
        'show_confetti': show_confetti,
    })

@login_required
def edit_student(request, pk):
    """
    RESTRICTED: Admins or the student's Class Teacher can edit student details.
    """
    student = get_object_or_404(Student, pk=pk, school=request.user.school)
    
    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not (teacher and teacher.is_class_teacher and teacher.assigned_stream_id == student.stream_id):
            messages.error(request, "Access Denied: You can only edit students in your own class.")
            return redirect('portal:student_list')

    # Fetch grades for the dropdown
    if request.user.role == User.Role.ADMIN:
        grades = GradeDefinition.objects.filter(school=request.user.school).prefetch_related('streams')
    else:
        # Teachers can only see their own grade to prevent moving students out of their class
        teacher = getattr(request.user, 'teacher_profile', None)
        if teacher and teacher.assigned_grade_id:
            grades = GradeDefinition.objects.filter(id=teacher.assigned_grade_id).prefetch_related('streams')
        else:
            messages.error(request, "Access Denied: Your class assignment is missing.")
            return redirect('portal:student_list')
    
    if request.method == 'POST':
        student.first_name = request.POST.get('first_name')
        student.last_name = request.POST.get('last_name')
        student.gender = request.POST.get('gender')
        student.admission_number = request.POST.get('admission_number')
        student.assessment_number = request.POST.get('assessment_number')

        stream_id = request.POST.get('stream')
        if stream_id:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=request.user.school)

            # Security check for teacher: can't move student out of their class
            if request.user.role != User.Role.ADMIN and stream.id != teacher.assigned_stream_id:
                messages.error(request, "Access Denied: You cannot move students to other classes.")
                return redirect('portal:edit_student', pk=pk)

            student.stream = stream
            student.grade = stream.grade

        # Handle Photo Update/Removal
        photo_file = request.FILES.get('photo')
        photo_base64 = request.POST.get('photo_base64')
        remove_photo = request.POST.get('remove_photo') == 'true'

        if remove_photo:
            student.photo = None
        elif photo_file:
            student.photo = photo_file
        elif photo_base64 and photo_base64.startswith('data:image'):
            import base64
            from django.core.files.base import ContentFile
            format, imgstr = photo_base64.split(';base64,')
            ext = format.split('/')[-1]
            data = ContentFile(base64.b64decode(imgstr), name=f"student_{student.id}.{ext}")
            student.photo = data

        student.save()
        messages.success(request, f"Student {student.first_name} updated successfully.")
        return redirect('portal:student_list')
        
    return render(request, 'portal/students/edit_student.html', {
        'student': student,
        'grades': grades
    })

@login_required
@require_POST
def delete_student(request, pk):
    """
    RESTRICTED: Admins or the student's Class Teacher can delete a student record.
    """
    student = get_object_or_404(Student, pk=pk, school=request.user.school)

    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not (teacher and teacher.is_class_teacher and teacher.assigned_stream_id == student.stream_id):
            messages.error(request, "Access Denied: You can only delete students in your own class.")
            return redirect('portal:student_list')

    name = f"{student.first_name} {student.last_name}"
    student.delete()
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True, 'message': f"Student {name} has been removed."})

    messages.success(request, f"Student {name} has been removed from the registry.")
    return redirect('portal:student_list')

@login_required
def bulk_delete_students(request):
    """
    RESTRICTED: Only administrators can perform bulk deletions.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can perform bulk deletions.")
        return redirect('portal:student_list')

    school = request.user.school

    if request.method == 'POST':
        target = request.POST.get('target', 'specific') # 'all', 'grade', 'stream'
        grade_ids = request.POST.getlist('grade_ids')
        stream_ids = request.POST.getlist('stream_ids')
        confirmation = request.POST.get('confirmation_text', '').strip().upper()

        if confirmation != "DELETE":
            messages.error(request, "Bulk deletion cancelled: Confirmation text 'DELETE' was not entered correctly.")
            return redirect('portal:student_list')

        queryset = Student.objects.filter(school=school, is_alumni=False)

        if target == 'grade' and grade_ids:
            queryset = queryset.filter(grade_id__in=grade_ids)
        elif target == 'stream' and stream_ids:
            queryset = queryset.filter(stream_id__in=stream_ids)
        elif target == 'all':
            # No additional filtering needed
            pass
        else:
            if target != 'all':
                messages.error(request, "Please select at least one grade or stream.")
                return redirect('portal:student_list')

        count = queryset.count()
        if count == 0:
            messages.info(request, "No students found matching the selected criteria.")
            return redirect('portal:student_list')

        # Perform deletion
        with transaction.atomic():
            queryset.delete()

        messages.success(request, f"Successfully deleted {count} student records.")
        return redirect('portal:student_list')

    return redirect('portal:student_list')

@login_required
def print_student_registry(request):
    school = request.user.school
    students = Student.objects.filter(school=school).select_related('grade', 'stream')
    
    # Apply same filters as main list
    search_query = request.GET.get('search', '').strip()
    if search_query:
        from django.db.models import Q
        tokens = search_query.split()
        if len(tokens) > 1:
            query_filter = Q()
            for token in tokens:
                query_filter &= (
                    Q(first_name__icontains=token) |
                    Q(last_name__icontains=token) |
                    Q(admission_number__icontains=token)
                )
            students = students.filter(query_filter)
        else:
            students = students.filter(
                Q(first_name__icontains=search_query) |
                Q(last_name__icontains=search_query) |
                Q(admission_number__icontains=search_query)
            )
    
    grade_id = request.GET.get('grade')
    stream_id = request.GET.get('stream')
    gender = request.GET.get('gender')
    adm_range = request.GET.get('adms')

    # Sanitize IDs to avoid "None" string or non-numeric values
    if grade_id == 'None' or not (grade_id or '').isdigit():
        grade_id = None
    if stream_id == 'None' or not (stream_id or '').isdigit():
        stream_id = None
    if gender == 'None':
        gender = None

    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    if gender:
        students = students.filter(gender=gender)
    if adm_range:
        # Support comma or space separated list of admission numbers
        adms = [a.strip() for a in adm_range.replace(',', ' ').split() if a.strip()]
        if adms:
            students = students.filter(admission_number__in=adms)

    # Sorting
    sort_by = request.GET.get('sort', 'name')
    if sort_by == 'admission':
        students = students.order_by('admission_number')
    else:
        students = students.order_by('first_name', 'last_name')

    # PDF Generation
    from django.http import HttpResponse
    from reportlab.lib.pagesizes import letter, landscape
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
    
    if gender:
        gender_label = "Male" if gender == 'M' else "Female"
        filter_text += f" | Gender: {gender_label}"

    c.setFont("Helvetica-Bold", 10)
    c.drawString(0.5 * inch, y, filter_text)
    c.drawRightString(width - 0.5 * inch, y, f"Total: {students.count()}")
    
    y -= 0.3 * inch
    
    # Table Header
    headers = ["#", "ADM No", "Student Name", "Gender", "Grade", "Stream", "        ", "        "]
    cols = [0.5, 0.9, 1.7, 3.7, 4.3, 5.3, 6.3, 7.3]
    col_widths = [0.4, 0.8, 2.0, 0.6, 1.0, 1.0, 1.0, 1.0]
    
    c.setFont("Helvetica-Bold", 9)
    # Draw header background
    c.setFillColorRGB(0.95, 0.95, 0.95)
    c.rect(0.5 * inch, y - 0.1 * inch, 7.8 * inch, 0.3 * inch, fill=1)
    c.setFillColorRGB(0, 0, 0)
    
    for i, h in enumerate(headers):
        c.drawString(cols[i] * inch + 2, y, h)
    
    y -= 0.1 * inch
    # Vertical lines for header
    for x in cols:
        c.line(x * inch, y + 0.3 * inch, x * inch, y)
    c.line(8.3 * inch, y + 0.3 * inch, 8.3 * inch, y)
    
    y -= 0.25 * inch
    c.setFont("Helvetica", 9)
    
    row_height = 0.3
    for idx, s in enumerate(students, 1):
        if y < 1 * inch:
            # Close the bottom of the current page's grid
            c.line(0.5 * inch, y + row_height * inch, 8.3 * inch, y + row_height * inch)
            c.showPage()
            y = height - 0.8 * inch
            c.setFont("Helvetica", 9)
            # Redraw headers on new page if needed? (Usually yes for grid)
            c.setFont("Helvetica-Bold", 9)
            c.setFillColorRGB(0.95, 0.95, 0.95)
            c.rect(0.5 * inch, y - 0.1 * inch, 7.8 * inch, 0.3 * inch, fill=1)
            c.setFillColorRGB(0, 0, 0)
            for i, h in enumerate(headers):
                c.drawString(cols[i] * inch + 2, y, h)
            # Vertical lines for header on new page
            for x in cols:
                c.line(x * inch, y + 0.2 * inch, x * inch, y - 0.1 * inch)
            c.line(8.3 * inch, y + 0.2 * inch, 8.3 * inch, y - 0.1 * inch)
            y -= 0.35 * inch
            c.setFont("Helvetica", 9)
            
        # Draw horizontal line above the row
        c.line(0.5 * inch, y + 0.2 * inch, 8.3 * inch, y + 0.2 * inch)
        
        c.drawString(cols[0] * inch + 2, y, str(idx))
        c.drawString(cols[1] * inch + 2, y, s.admission_number)
        c.drawString(cols[2] * inch + 2, y, f"{s.first_name} {s.last_name}")
        c.drawString(cols[3] * inch + 2, y, s.get_gender_display() or "-")
        c.drawString(cols[4] * inch + 2, y, s.grade.name if s.grade else "-")
        c.drawString(cols[5] * inch + 2, y, s.stream.name if s.stream else "-")
        # Blank columns 6 and 7 don't need drawing
        
        # Vertical lines for the row
        for x in cols:
            c.line(x * inch, y + 0.2 * inch, x * inch, y - 0.1 * inch)
        c.line(8.3 * inch, y + 0.2 * inch, 8.3 * inch, y - 0.1 * inch)
        
        y -= row_height * inch

    # Bottom line for the last row
    c.line(0.5 * inch, y + 0.2 * inch, 8.3 * inch, y + 0.2 * inch)

    add_pdf_watermark_and_footer(c, school)
    c.save()
    return response

@login_required
def structure_view(request):
    """
    Shows the school grades and streams. Teachers can view, but only admins can modify.
    Supports JSON for React frontend.
    """
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    
    standard_grades = [
        {"name": "PP1", "cat": "KINDERGARTEN"}, {"name": "PP2", "cat": "KINDERGARTEN"},
        {"name": "Grade 1", "cat": "LOWER_PRIMARY"}, {"name": "Grade 2", "cat": "LOWER_PRIMARY"}, {"name": "Grade 3", "cat": "LOWER_PRIMARY"},
        {"name": "Grade 4", "cat": "UPPER_PRIMARY"}, {"name": "Grade 5", "cat": "UPPER_PRIMARY"}, {"name": "Grade 6", "cat": "UPPER_PRIMARY"},
        {"name": "Grade 7", "cat": "JSS"}, {"name": "Grade 8", "cat": "JSS"}, {"name": "Grade 9", "cat": "JSS"},
        {"name": "Grade 10", "cat": "SS_CBC"}, {"name": "Grade 11", "cat": "SS_CBC"}, {"name": "Grade 12", "cat": "SS_CBC"},
        {"name": "Form 3", "cat": "SS_844"}, {"name": "Form 4", "cat": "SS_844"}
    ]

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
        from django.db.models import Count
        data = []
        # Annotate with student count and mark count
        grades_annotated = grades.annotate(
            student_count=Count('student', distinct=True),
            mark_count=Count('student__mark', distinct=True)
        )
        for g in grades_annotated:
            data.append({
                'id': g.id,
                'name': g.name,
                'category_code': g.category.code if g.category else None,
                'streams': [{'id': s.id, 'name': s.name} for s in g.streams.all()],
                'student_count': g.student_count,
                'mark_count': g.mark_count
            })

        return JsonResponse({
            'grades': data,
            'standard_grades': standard_grades,
            'is_admin': request.user.role == User.Role.ADMIN
        })

    return render(request, 'portal/structure.html', {
        'grades': grades,
        'standard_grades': standard_grades,
        'is_admin': request.user.role == User.Role.ADMIN
    })

@login_required
@require_POST
def pathway_create_api(request):
    """AJAX: create a new custom pathway for this school."""
    import json as _json
    try:
        data = _json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    name = data.get('name', '').strip()
    if not name:
        return JsonResponse({'error': 'Pathway name is required'}, status=400)

    # Generate a code from the name
    import re
    code = re.sub(r'[^A-Z0-9]', '_', name.upper())[:20]
    # Ensure uniqueness
    if Pathway.objects.filter(code=code).exists():
        code = code[:15] + '_' + str(Pathway.objects.count())

    if Pathway.objects.filter(name=name).exists():
        return JsonResponse({'error': f'A pathway named "{name}" already exists'}, status=400)

    pathway = Pathway.objects.create(name=name, code=code)
    return JsonResponse({'id': pathway.id, 'name': pathway.name, 'code': pathway.code})

@login_required
@require_POST
def save_structure(request):
    """
    Asynchronous endpoint to save the entire school structure (Grades & Streams).
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access Denied'}, status=403)

    try:
        import json
        data = json.loads(request.body)
        grades_data = data.get('grades', [])
        school = request.user.school

        with transaction.atomic():
            active_grade_ids = []
            
            for index, g_data in enumerate(grades_data):
                grade_name = g_data.get('name')
                cat_code = g_data.get('category_code')
                
                cat = None
                if cat_code:
                    cat, _ = GradeCategory.objects.get_or_create(code=cat_code, defaults={'name': cat_code.replace('_', ' ').title()})
                
                grade, _ = GradeDefinition.objects.update_or_create(
                    school=school,
                    name=grade_name,
                    defaults={'sequence': index, 'category': cat}
                )
                active_grade_ids.append(grade.id)
                
                # Sync streams for this grade
                stream_names = [s.get('name').strip() for s in g_data.get('streams', []) if s.get('name', '').strip()]
                active_stream_ids = []
                
                for s_name in stream_names:
                    stream, _ = StreamDefinition.objects.get_or_create(
                        school=school,
                        grade=grade,
                        name=s_name
                    )
                    active_stream_ids.append(stream.id)
                
                # Remove streams no longer in the list
                StreamDefinition.objects.filter(grade=grade, school=school).exclude(id__in=active_stream_ids).delete()

            # Remove grades no longer in the list
            GradeDefinition.objects.filter(school=school).exclude(id__in=active_grade_ids).delete()

        return JsonResponse({'success': True, 'message': 'Structure saved successfully.'})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=400)

@login_required
def initialize_standard_structure(request):
    """
    RESTRICTED: Only administrators can initialize or sync standard school grades.
    Supports both traditional POST and AJAX/JSON requests for React.
    """
    if request.user.role != User.Role.ADMIN:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'error': 'Access Denied'}, status=403)
        messages.error(request, "Access Denied: Only administrators can modify school structure.")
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
        "SS_CBC": "Senior Secondary (CBE)",
        "SS_844": "Senior Secondary (8-4-4)"
    }
    for code, full_name in category_names.items():
        GradeCategory.objects.get_or_create(code=code, defaults={'name': full_name})

    if request.method == 'POST':
        school = request.user.school

        if request.content_type == 'application/json':
            import json
            data = json.loads(request.body)
            selected_names = data.get('selected_grades', [])
            streams = data.get('streams', [])
        else:
            selected_names = request.POST.getlist('selected_grades')
            streams = request.POST.get('streams', '').split(',')
            streams = [s.strip() for s in streams if s.strip()]

        # 1. Create/Ensure selected ones exist
        for index, (name, cat_code) in enumerate(standard_grades_data):
            if name in selected_names:
                cat = GradeCategory.objects.get(code=cat_code)
                grade, _ = GradeDefinition.objects.update_or_create(
                    name=name,
                    school=school,
                    defaults={'sequence': index, 'category': cat}
                )
                
                # Sync streams for this grade
                for s_name in streams:
                    StreamDefinition.objects.get_or_create(grade=grade, school=school, name=s_name)
                StreamDefinition.objects.filter(grade=grade, school=school).exclude(name__in=streams).delete()

        # 2. Remove ones that were deselected (Sync)
        standard_names = [d[0] for d in standard_grades_data]
        GradeDefinition.objects.filter(
            school=school,
            name__in=standard_names
        ).exclude(name__in=selected_names).delete()

        if request.content_type == 'application/json':
            return JsonResponse({'success': True, 'message': 'School structure updated successfully.'})

        messages.success(request, "School structure updated successfully.")
        return redirect('portal:structure')

    # For GET: show which ones already exist
    existing_grades = GradeDefinition.objects.filter(school=request.user.school).values_list('name', flat=True)
    existing_streams = StreamDefinition.objects.filter(school=request.user.school).values_list('name', flat=True).distinct()
    standard_names = [d[0] for d in standard_grades_data]

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
        return JsonResponse({
            'standard_grades': standard_names,
            'existing_grades': list(existing_grades),
            'existing_streams': list(existing_streams)
        })

    return render(request, 'portal/init_structure.html', {
        'standard_grades': standard_names,
        'existing_grades': existing_grades
    })
def _ensure_default_pathways():
    """Auto-seed the three Kenyan CBE pathways + tracks on first visit to subject setup."""
    import os as _os, json as _j
    data_path = _os.path.join(_os.path.dirname(__file__), 'pathway_data.json')
    try:
        with open(data_path) as f:
            pathways_data = _j.load(f)
    except FileNotFoundError:
        return  # gracefully do nothing if file is missing

    for pd in pathways_data:
        pathway, _ = Pathway.objects.update_or_create(
            code=pd['pathway_code'],
            defaults={
                'name': pd['pathway_name'],
                'description': _j.dumps({'compulsory_subjects': pd.get('compulsory_subjects', [])}),
            }
        )
        active_names = []
        for td in pd.get('tracks', []):
            Track.objects.update_or_create(
                pathway=pathway,
                name=td['track_name'],
                defaults={'suggested_subjects': td.get('subjects', [])},
            )
            active_names.append(td['track_name'])
        Track.objects.filter(pathway=pathway).exclude(name__in=active_names).delete()

@login_required
def subject_setup(request):
    from .models import Track
    import json as _json
    
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).select_related('category')
    
    if not grades.exists():
        messages.warning(request, "Please set up your school grades first before adding subjects.")
        return redirect('portal:structure')
    
    # Check if school has grade 10, 11, or 12 (requires pathway)
    has_senior_secondary = grades.filter(requires_pathway=True).exists()
    
    # Auto-seed the three CBE pathways if they don't exist yet
    if has_senior_secondary and not Pathway.objects.exists():
        _ensure_default_pathways()
    
    # ... rest of the view unchanged ...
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
            "English",
            "Kiswahili (or Kenyan Sign Language)",
            "Mathematics",
            "Physical Education (PE)",
            "Community Service Learning (CSL) - structured as a project-based portfolio assessment",
            "Physics",
            "Chemistry",
            "Biology",
            "Agriculture",
            "Home Science",
            "Computer Science",
            "Aviation Technology",
            "Building & Construction",
            "Electrical Technology",
            "Metalwork",
            "Power Mechanics",
            "Woodwork",
            "Advanced Computing",
            "Mathematical Frameworks",
            "History & Citizenship",
            "Geography",
            "Religious Education (CRE / IRE / HRE)",
            "Accounting",
            "Entrepreneurship",
            "Commerce-related areas",
            "Literature in English",
            "Fasihi ya Kiswahili",
            "Foreign Languages (French, German, Arabic, Mandarin)",
            "Indigenous Languages",
            "Fine Art & Design",
            "Music & Dance",
            "Theatre & Film",
            "Sports and Recreation",
            "Physical Education & Sports Training"
        ],
        'SS_844': [
            "Mathematics", "English", "Kiswahili", "Biology", "Physics", "Chemistry", 
            "History", "Geography", "CRE", "IRE", "HRE", "Agriculture", "Business Studies", 
            "Computer Studies", "Home Science", "Art and Design", "Music"
        ]
    }

    if has_senior_secondary:
        # Automatically ensure all SS_CBC predefined subjects are created for the school
        # and associated with the SS_CBC GradeCategory
        ss_cbc_cat, _ = GradeCategory.objects.get_or_create(code='SS_CBC', defaults={'name': 'Senior Secondary (CBE)'})
        for sub_name in PREDEFINED_SUBJECTS['SS_CBC']:
            subject = Subject.objects.filter(name__iexact=sub_name, school=school).first()
            if not subject:
                subject = Subject.objects.create(name=sub_name, school=school, system='CBC')
            if ss_cbc_cat not in subject.grade_categories.all():
                subject.grade_categories.add(ss_cbc_cat)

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

            if sub_name and category_ids:

                # Robustly find or create subject
                subject = Subject.objects.filter(name__iexact=sub_name, school=school).first()
                if not subject:
                    subject = Subject.objects.create(name=sub_name, school=school, system=system)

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
        
        elif action == 'configure_track':
            # Handle track subject configuration
            track_id = request.POST.get('track_id')
            compulsory_ids = request.POST.getlist('compulsory_subjects')
            available_ids = request.POST.getlist('available_subjects')
            
            try:
                track = Track.objects.get(id=track_id)
                # Only save IDs for subjects that belong to this school
                available_subject_ids = [int(id_) for id_ in available_ids if Subject.objects.filter(id=id_, school=school).exists()]
                compulsory_subject_ids = [int(id_) for id_ in compulsory_ids if id_ in [str(x) for x in available_subject_ids]]
                
                track.available_subjects = available_subject_ids
                track.compulsory_subjects = compulsory_subject_ids
                track.save()
                messages.success(request, f"Updated subjects for {track.pathway.name} - {track.name}")
            except Track.DoesNotExist:
                messages.error(request, "Invalid track selected.")
            return redirect('portal:subject_setup')
        
        elif action == 'enable_pathway':
            # Handle pathway enabling/disabling
            pathway_id = request.POST.get('pathway_id')
            enabled = request.POST.get('enabled') == 'true'
            
            try:
                pathway = Pathway.objects.get(id=pathway_id)
                school_pathway, created = SchoolEnabledPathway.objects.get_or_create(
                    school=school,
                    pathway=pathway
                )
                school_pathway.enabled = enabled
                school_pathway.save()
                status = "enabled" if enabled else "disabled"
                messages.success(request, f"Pathway '{pathway.name}' {status} for your school.")
            except Pathway.DoesNotExist:
                messages.error(request, "Invalid pathway selected.")
            return redirect('portal:subject_setup')
        
        elif action == 'save_pathway_subjects':
            # Handle saving all subjects (compulsory + track-specific) for a pathway
            pathway_id = request.POST.get('pathway_id')
            
            try:
                pathway = Pathway.objects.get(id=pathway_id)
                
                # Process each track in the pathway
                all_compulsory = set()
                all_available = set()
                
                for track in pathway.tracks.all():
                    # Get compulsory subjects for this track
                    compulsory_ids = request.POST.getlist(f'track_{track.id}_compulsory')
                    available_ids = request.POST.getlist(f'track_{track.id}_available')
                    
                    # Validate and convert to integers
                    compulsory_subject_ids = [
                        int(id_) for id_ in compulsory_ids 
                        if Subject.objects.filter(id=id_, school=school).exists()
                    ]
                    available_subject_ids = [
                        int(id_) for id_ in available_ids 
                        if Subject.objects.filter(id=id_, school=school).exists()
                    ]
                    
                    # Ensure compulsory subjects are in available subjects
                    compulsory_subject_ids = [
                        id_ for id_ in compulsory_subject_ids 
                        if id_ in available_subject_ids
                    ]
                    
                    # Update track
                    track.compulsory_subjects = compulsory_subject_ids
                    track.available_subjects = available_subject_ids
                    track.save()
                    
                    all_compulsory.update(compulsory_subject_ids)
                    all_available.update(available_subject_ids)
                
                messages.success(request, f"Saved all subjects for {pathway.name} pathway and its tracks.")
            except Pathway.DoesNotExist:
                messages.error(request, "Invalid pathway selected.")
            return redirect('portal:subject_setup')
        
        return redirect('portal:subject_setup')

    # Get subjects already offered grouped by category
    offered_subjects = {}
    offered_names = {}
    for cat in active_categories:
        subs = Subject.objects.filter(school=school, grade_categories=cat)
        offered_subjects[cat.id] = subs
        offered_names[cat.id] = list(subs.values_list('name', flat=True))

    # Pathways and offered subjects list for pathway configuration
    from .models import SchoolEnabledPathway
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
        ).distinct()

    all_offered_subjects = Subject.objects.filter(school=school).order_by('name')
    
    pathway_subject_ids = {p.id: list(p.subjects.filter(school=school).values_list('id', flat=True)) for p in pathways}
    pathway_subject_ids_json = _json.dumps(pathway_subject_ids)
    
    # Create JSON-serializable structure for pathways with their tracks and subject configuration
    pathways_with_tracks = {}
    for p in pathways:
        tracks_data = []
        for t in p.tracks.all():
            tracks_data.append({
                'id': t.id,
                'name': t.name,
                'code': t.code,
                'compulsory_subjects': t.compulsory_subjects or [],
                'available_subjects': t.available_subjects or []
            })
        pathways_with_tracks[p.id] = {
            'id': p.id,
            'name': p.name,
            'code': p.code,
            'tracks': tracks_data
        }
    pathways_with_tracks_json = _json.dumps(pathways_with_tracks)

    persisted_categories = request.GET.getlist('c')

    # Get enabled pathways for this school
    enabled_pathways = SchoolEnabledPathway.objects.filter(school=school, enabled=True).values_list('pathway_id', flat=True)
    all_pathways = Pathway.objects.all()
    school_pathways = []
    for p in all_pathways:
        school_pathways.append({
            'pathway': p,
            'enabled': p.id in enabled_pathways
        })

    # Prepare pathway data for React
    school_pathways_json_data = []
    for item in school_pathways:
        school_pathways_json_data.append({
            'pathway': {
                'id': item['pathway'].id,
                'name': item['pathway'].name,
                'code': item['pathway'].code,
                'tracks': [{'id': t.id, 'name': t.name} for t in item['pathway'].tracks.all()]
            },
            'enabled': item['enabled']
        })
    school_pathways_json = _json.dumps(school_pathways_json_data)

    return render(request, 'portal/subject_setup.html', {
        'active_categories': active_categories,
        'predefined': PREDEFINED_SUBJECTS,
        'offered_subjects': offered_subjects,
        'offered_names': offered_names,
        'all_categories': GradeCategory.objects.all(),
        'persisted_categories': persisted_categories,
        'pathways': pathways,
        'school_pathways': school_pathways,
        'school_pathways_json': school_pathways_json,
        'all_offered_subjects': all_offered_subjects,
        'pathway_subject_ids': pathway_subject_ids,
        'pathway_subject_ids_json': pathway_subject_ids_json,
        'pathways_with_tracks_json': pathways_with_tracks_json,
        'has_senior_secondary': has_senior_secondary,
    })

@login_required
@require_POST
def delete_subject(request, subject_id):
    """
    RESTRICTED: Only administrators can remove subjects from the school curriculum.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete subjects.")
        return redirect('portal:dashboard')

    subject = get_object_or_404(Subject, id=subject_id, school=request.user.school)
    name = subject.name
    subject.delete()
    messages.success(request, f"Subject '{name}' removed.")
    return redirect('portal:subject_setup')

@login_required
def add_stream(request):
    """
    RESTRICTED: Only administrators can add new streams (classes) to a grade.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can add streams.")
        return redirect('portal:dashboard')

    if request.method == 'POST':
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
    """
    RESTRICTED: Only administrators can perform bulk stream creation.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can bulk manage streams.")
        return redirect('portal:dashboard')

    if request.method == 'POST':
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
@require_POST
def delete_stream(request, stream_id):
    """
    RESTRICTED: Only administrators can delete streams.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete streams.")
        return redirect('portal:dashboard')

    stream = get_object_or_404(StreamDefinition, id=stream_id, school=request.user.school)
    grade_name = stream.grade.name
    stream.delete()
    messages.success(request, f"Stream removed from {grade_name}.")
    return redirect('portal:structure')

@login_required
@require_POST
def delete_grade(request, grade_id):
    """
    RESTRICTED: Only administrators can delete entire grades.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete grades.")
        return redirect('portal:dashboard')

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=request.user.school)
    name = grade.name
    grade.delete()
    messages.success(request, f"Grade '{name}' and all its streams have been removed.")
    return redirect('portal:structure')

@login_required
def assessment_settings(request):
    """
    RESTRICTED: Only administrators can create or configure new assessment types.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: You do not have permission to configure assessments.")
        return redirect('portal:dashboard')

    school = request.user.school
    assessments = Assessment.objects.filter(school=school).order_by('-created_at')
    grades = GradeDefinition.objects.filter(school=school)
    academic_terms = AcademicTerm.objects.filter(school=school).order_by('-year', 'name')

    if request.method == 'POST':
        name = request.POST.get('name')
        eval_type = request.POST.get('type') # ALL or SPECIFIC
        selected_grades = request.POST.getlist('grades')

        # New: Use AcademicTerm if provided, otherwise fallback to legacy fields
        term_id = request.POST.get('academic_term')
        academic_term = None
        year = request.POST.get('academic_year', timezone.now().year)
        term = request.POST.get('term', 'TERM_1')

        if term_id:
            academic_term = get_object_or_404(AcademicTerm, id=term_id, school=school)
            year = academic_term.year
            # Infer the term choice from name for legacy compatibility
            term_map = {"Term 1": "TERM_1", "Term 2": "TERM_2", "Term 3": "TERM_3"}
            term = term_map.get(academic_term.name, 'TERM_1')

        assessment = Assessment.objects.create(
            name=name,
            type=eval_type,
            academic_term=academic_term,
            academic_year=year,
            term=term,
            school=school
        )

        if eval_type == Assessment.Type.SPECIFIC_CLASSES:
            assessment.applicable_grades.set(selected_grades)

        messages.success(request, f"Assessment '{name}' has been configured.")
        return redirect('portal:assessment_settings')

    return render(request, 'portal/assessment_settings.html', {
        'assessments': assessments,
        'grades': grades,
        'academic_terms': academic_terms,
        'types': Assessment.Type.choices
    })

@login_required
@require_POST
def delete_assessment(request, assessment_id):
    """
    RESTRICTED: Only administrators can delete assessments.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: You do not have permission to delete assessments.")
        return redirect('portal:dashboard')

    assessment = get_object_or_404(Assessment, id=assessment_id, school=request.user.school)
    name = assessment.name
    assessment.delete()
    messages.success(request, f"Assessment '{name}' deleted.")
    return redirect('portal:assessment_settings')


from django.http import JsonResponse

@login_required
def get_students_for_marks(request):
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    pathway_id = request.GET.get('pathway_id')
    assessment_id = request.GET.get('assessment_id')
    subject_id = request.GET.get('subject_id')
    missing_only = request.GET.get('missing_only') == 'true'

    if not all([assessment_id, subject_id]) or not (stream_id or grade_id):
        return JsonResponse({'students': []})

    school = request.user.school
    sort_by = request.GET.get('sort', 'name')

    students = Student.objects.filter(school=school)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    else:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        if grade.streams.exists():
            return JsonResponse({'students': []})
        students = students.filter(grade=grade, stream__isnull=True)

    if pathway_id and pathway_id != 'all':
        students = students.filter(pathway_id=pathway_id)

    if missing_only:
        # Exclude students who already have a mark for this assessment and subject
        marked_student_ids = Mark.objects.filter(
            assessment_id=assessment_id,
            subject_id=subject_id,
            school=school
        ).values_list('student_id', flat=True)
        students = students.exclude(id__in=marked_student_ids)

    if sort_by == 'admission':
        students = students.order_by('admission_number', 'first_name', 'last_name')
    elif sort_by == 'assessment':
        students = students.order_by('assessment_number', 'first_name', 'last_name')
    elif sort_by == 'score':
        from django.db.models import OuterRef, Subquery
        score_subquery = Mark.objects.filter(
            student=OuterRef('pk'),
            assessment_id=assessment_id,
            subject_id=subject_id,
            school=school
        ).values('score')[:1]
        students = students.annotate(current_score=Subquery(score_subquery)).order_by('-current_score', 'first_name', 'last_name')
    else:
        students = students.order_by('first_name', 'last_name')

    # Pre-fetch marks for all students in this stream/assessment/subject
    marks = Mark.objects.filter(
        student__in=students,
        assessment_id=assessment_id,
        subject_id=subject_id
    ).values('student_id', 'score')
    
    marks_map = {m['student_id']: m['score'] for m in marks}

    data = []
    for student in students:
        data.append({
            'id': student.id,
            'name': f"{student.first_name} {student.last_name}",
            'adm': student.admission_number,
            'gender': student.get_gender_display() or student.gender or "N/A",
            'assessment_no': student.assessment_number,
            'score': marks_map.get(student.id, "")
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
        active_grades = grades.prefetch_related('streams')
        if grade_id:
            active_grades = active_grades.filter(id=grade_id)
            
        # Bulk fetch student counts per stream
        from django.db.models import Count
        student_counts = Student.objects.filter(school=school, is_alumni=False).values('stream_id').annotate(count=Count('id'))
        stream_student_map = {item['stream_id']: item['count'] for item in student_counts}

        # Bulk fetch subject assignments
        all_assignments = SubjectAssignment.objects.filter(school=school).select_related('subject', 'teacher', 'stream')\
            .exclude(subject__name__icontains="test")
        
        # Bulk fetch marks counts per stream/subject/assessment
        mark_counts = Mark.objects.filter(
            school=school, 
            assessment_id=assessment_id
        ).values('student__stream_id', 'subject_id').annotate(count=Count('id'))
        
        # marks_map[(stream_id, subject_id)] = count
        marks_map = {(m['student__stream_id'], m['subject_id']): m['count'] for m in mark_counts}

        for grade in active_grades:
            streams = grade.streams.all()
            
            # Map subjects for this grade
            grade_assignments = [a for a in all_assignments if a.stream.grade_id == grade.id]
            subjects_in_grade = {} # subject_id -> {'obj': subject, 'teacher': name}
            for a in grade_assignments:
                if a.subject_id not in subjects_in_grade:
                    subjects_in_grade[a.subject_id] = {
                        'obj': a.subject,
                        'teacher': f"{a.teacher.first_name} {a.teacher.last_name}" if a.teacher else "Unassigned"
                    }

            grade_student_count = sum(stream_student_map.get(s.id, 0) for s in streams)

            grade_info = {
                'grade_name': grade.name,
                'student_count': grade_student_count,
                'streams': [{'id': s.id, 'name': s.name, 'count': stream_student_map.get(s.id, 0)} for s in streams],
                'subjects': []
            }

            for sub_id, info in subjects_in_grade.items():
                subject_completion = {}
                for stream in streams:
                    s_count = stream_student_map.get(stream.id, 0)
                    m_count = marks_map.get((stream.id, sub_id), 0)
                    percent = (m_count / s_count * 100) if s_count > 0 else 0
                    subject_completion[stream.id] = {
                        'entered': m_count,
                        'percent': percent
                    }

                grade_info['subjects'].append({
                    'name': info['obj'].name,
                    'teacher': info['teacher'],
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
    
    # Fetch assessments and subjects
    assessments = Assessment.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school).prefetch_related('grade_categories')\
        .exclude(name__icontains="test")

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
        assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
        
        # Term Restriction: Only allow saving to the active academic term
        active_term = AcademicTerm.objects.filter(school=school, is_active=True).first()
        if active_term:
            # Check if assessment matches active term
            is_match = False
            if assessment.academic_term:
                is_match = (assessment.academic_term == active_term)
            else:
                # Legacy fallback
                term_map = {"Term 1": "TERM_1", "Term 2": "TERM_2", "Term 3": "TERM_3"}
                target_term = term_map.get(active_term.name)
                is_match = (assessment.academic_year == active_term.year and assessment.term == target_term)
            
            if not is_match:
                error_msg = f"Access Denied: You can only record marks for the active term ({active_term.name} {active_term.year})."
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return JsonResponse({'status': 'error', 'message': error_msg})
                messages.error(request, error_msg)
                return redirect('portal:marks_entry')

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
            student = get_object_or_404(Student, id=sid, school=school)
            
            if score == "":
                # X (Missing mark) - Delete record if it exists
                Mark.objects.filter(student=student, assessment=assessment, subject=subject).delete()
                continue

            try:
                # Handle Y marker (stored as -1 internally)
                numeric_score = float(score)
                max_score_val = int(max_score)
                
                # Validation: Score must be -1 (Y) or between 0 and max_score
                if numeric_score != -1 and (numeric_score < 0 or numeric_score > max_score_val):
                    continue

                Mark.objects.update_or_create(
                    student=student, assessment=assessment, subject=subject, school=school,
                    defaults={'score': numeric_score, 'max_score': max_score_val}
                )
            except ValueError:
                continue

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'status': 'success'})

        messages.success(request, "Academic records updated successfully! Sawa.")
        return redirect('portal:marks_entry')

    # Pathways (for grades that require a pathway selection)
    from .models import Pathway
    from .models import SchoolEnabledPathway
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
        ).distinct()

    # Mapping for frontend filtering
    grade_cat_map = {str(g.id): g.category.code if g.category else "" for g in grades}
    subject_cat_map = {str(s.id): [c.code for c in s.grade_categories.all()] for s in subjects}
    students_exist = Student.objects.filter(school=school).exists()

    return render(request, 'portal/marks_entry.html', {
        'grades': grades,
        'assessments': assessments,
        'subjects': subjects,
        'pathways': pathways,
        'grade_cat_map': grade_cat_map,
        'subject_cat_map': subject_cat_map,
        'students_exist': students_exist
    })


@login_required
def pathway_subjects(request):
    """AJAX endpoint: return JSON list of subjects and guidance for a given pathway.
    Expects GET parameter `pathway_id` (or `code`). Optionally `track_id` to filter by track.
    Returns subjects for the requesting user's school, plus curriculum guidance.
    """
    school = request.user.school
    pid = request.GET.get('pathway_id') or request.GET.get('code')
    grade_id = request.GET.get('grade_id')
    track_id = request.GET.get('track_id')
    pathway_info = {}

    if not pid:
        return JsonResponse({'subjects': [], 'tracks': [], 'compulsory': []})

    try:
        enabled_pathways = Pathway.objects.filter(
            schoolenabledpathway__school=school,
            schoolenabledpathway__enabled=True,
        )
        if pid.isdigit():
            pathway = enabled_pathways.get(id=int(pid))
        else:
            pathway = enabled_pathways.get(code=pid)
        
        # Get compulsory subjects from pathway description
        compulsory = []
        if pathway.description:
            try:
                desc_data = json.loads(pathway.description)
                compulsory = desc_data.get('compulsory_subjects', [])
            except (json.JSONDecodeError, ValueError):
                logger.warning("Malformed JSON in pathway %s description", pathway.pk)
        
        # Get tracks with their configurations
        tracks = []
        for track in pathway.tracks.all():
            tracks.append({
                'id': track.id,
                'name': track.name,
                'code': track.code,
                'description': track.description,
                'suggested_subjects': track.suggested_subjects or [],
                'compulsory_subjects': track.compulsory_subjects or [],
                'available_subjects': track.available_subjects or []
            })
        
        pathway_info = {
            'id': pathway.id,
            'name': pathway.name,
            'code': pathway.code,
            'compulsory_subjects': compulsory,
            'tracks': tracks
        }
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)

    if track_id:
        track = get_object_or_404(Track, id=track_id, pathway=pathway)
        configured_subject_ids = [
            int(subject_id)
            for subject_id in (track.available_subjects or [])
            if str(subject_id).isdigit()
        ]
        subjects_qs = Subject.objects.filter(
            school=school,
            id__in=configured_subject_ids,
        ).exclude(name__icontains="test").order_by('name')
    else:
        subjects_qs = get_pathway_enabled_subjects(school, pathway)

    if grade_id and str(grade_id).isdigit():
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        grade_subject_ids = list(grade.available_subjects.values_list('id', flat=True))
        if grade_subject_ids:
            subjects_qs = subjects_qs.filter(id__in=grade_subject_ids)

    subject_list = list(subjects_qs.values('id', 'name', 'system', 'code'))
    
    return JsonResponse({
        'pathway': pathway_info,
        'subjects': subject_list
    })


@login_required
def save_pathway_subjects_api(request):
    """AJAX API endpoint to save pathway subjects configuration (JSON POST)"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    school = request.user.school
    
    try:
        data = json.loads(request.body)
        pathway_id = data.get('pathway_id')
        enabled = data.get('enabled', True)
        tracks_config = data.get('tracks', {})
        
        pathway = Pathway.objects.get(id=pathway_id)
        
        # Save enabled status
        school_pathway, created = SchoolEnabledPathway.objects.get_or_create(
            school=school,
            pathway=pathway
        )
        school_pathway.enabled = enabled
        school_pathway.save()
        
        for track in pathway.tracks.all():
            track_id = str(track.id)
            if track_id in tracks_config:
                config = tracks_config[track_id]
                compulsory_ids = config.get('compulsory', [])
                available_ids = config.get('available', [])
                
                # Validate subjects belong to this school
                compulsory_subject_ids = [
                    int(id_) for id_ in compulsory_ids 
                    if Subject.objects.filter(id=id_, school=school).exists()
                ]
                available_subject_ids = [
                    int(id_) for id_ in available_ids 
                    if Subject.objects.filter(id=id_, school=school).exists()
                ]
                
                # Ensure compulsory subjects are in available subjects
                compulsory_subject_ids = [
                    id_ for id_ in compulsory_subject_ids 
                    if id_ in available_subject_ids
                ]
                
                track.compulsory_subjects = compulsory_subject_ids
                track.available_subjects = available_subject_ids
                track.save()
        
        return JsonResponse({'success': True, 'message': f'Saved all subjects for {pathway.name} pathway'})
    except Pathway.DoesNotExist:
        return JsonResponse({'error': 'Pathway not found'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)

@login_required
def save_grade_subject_configuration(request):
    """AJAX endpoint to validate and save grade subject selections for CBC."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    school = request.user.school
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except ValueError:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    grade_id = payload.get('grade_id')
    subject_ids = payload.get('subject_ids', [])

    if not grade_id or not isinstance(subject_ids, list):
        return JsonResponse({'error': 'grade_id and subject_ids are required'}, status=400)

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    allowed_subjects = Subject.objects.filter(id__in=grade.available_subjects.all(), school=school)
    valid_subject_ids = set(allowed_subjects.values_list('id', flat=True))
    chosen_subject_ids = [int(sid) for sid in subject_ids if isinstance(sid, int) or (isinstance(sid, str) and sid.isdigit())]

    invalid_subjects = [sid for sid in chosen_subject_ids if sid not in valid_subject_ids]
    if invalid_subjects:
        return JsonResponse({'error': 'Invalid subject selections', 'invalid_subject_ids': invalid_subjects}, status=400)

    compulsory_subjects = Subject.objects.filter(
        school=school,
        learning_stage=grade.learning_stage,
        pathway=grade.pathway,
        is_compulsory=True
    ).values_list('id', flat=True)

    missing_compulsory = [sid for sid in compulsory_subjects if sid not in chosen_subject_ids]
    if missing_compulsory:
        missing_names = list(Subject.objects.filter(id__in=missing_compulsory).values_list('name', flat=True))
        return JsonResponse({
            'error': 'Missing compulsory subjects for this grade configuration',
            'missing_compulsory': missing_names
        }, status=400)

    if not (grade.min_subjects <= len(chosen_subject_ids) <= grade.max_subjects):
        return JsonResponse({
            'error': 'Subject count outside allowed range',
            'min_subjects': grade.min_subjects,
            'max_subjects': grade.max_subjects,
            'selected_subjects': len(chosen_subject_ids)
        }, status=400)

    # Save the subject selection as a configuration record.
    grade.available_subjects.set(chosen_subject_ids)
    grade.save()

    return JsonResponse({
        'success': True,
        'message': 'Grade subject configuration saved successfully',
        'grade_id': grade.id,
        'selected_subject_ids': chosen_subject_ids
    })

@login_required
def bulk_upload_marks(request):
    """
    Handles bulk uploading of marks via CSV, JSON, or PDF.
    """
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    assessments = Assessment.objects.filter(school=school, is_active=True).order_by('-created_at')
    all_subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")

    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            # Final step: Save the marks
            assessment_id = request.POST.get('assessment_id')
            subject_mode = request.POST.get('subject_mode')
            single_subject_id = request.POST.get('single_subject_id')
            
            student_ids = request.POST.getlist('student_id')
            subject_ids = request.POST.getlist('subject_id')
            scores = request.POST.getlist('score')
            max_scores = request.POST.getlist('max_score')

            assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
            
            created_count = 0
            for i in range(len(student_ids)):
                try:
                    student = Student.objects.get(id=student_ids[i], school=school)
                    subject = Subject.objects.get(id=subject_ids[i], school=school)
                    score_val = scores[i]
                    max_val = int(max_scores[i]) if max_scores[i] else 100

                    if score_val == "" or score_val is None:
                        continue

                    numeric_score = float(score_val)
                    Mark.objects.update_or_create(
                        student=student, assessment=assessment, subject=subject, school=school,
                        defaults={'score': numeric_score, 'max_score': max_val}
                    )
                    created_count += 1
                except Exception as e:
                    continue

            messages.success(request, f"Successfully uploaded {created_count} marks.")
            return redirect('portal:marks_entry')

        # Step 1: Process Uploaded Data
        file = request.FILES.get('file')
        paste_data = request.POST.get('paste_data', '').strip()
        assessment_id = request.POST.get('assessment_id')
        stream_id = request.POST.get('stream_id')
        subject_mode = request.POST.get('subject_mode') # 'single' or 'all'
        single_subject_id = request.POST.get('single_subject_id')

        if not assessment_id or not stream_id:
            messages.error(request, "Please fill in all required fields.")
            return redirect('portal:bulk_upload_marks')

        if not paste_data and not file:
            messages.error(request, "Please upload a CSV or JSON file, or paste CSV/JSON text.")
            return redirect('portal:bulk_upload_marks')

        assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        
        single_subject = None
        if subject_mode == 'single':
            single_subject = get_object_or_404(Subject, id=single_subject_id, school=school)

        raw_data = []
        headers = []
        data_format = None

        try:
            if paste_data:
                # Try JSON first, then fall back to CSV
                try:
                    parsed = json.loads(paste_data)
                    if not isinstance(parsed, list):
                        raise ValueError("JSON pasted data must be a list of student records.")
                    raw_data = parsed
                    data_format = 'json'
                except (json.JSONDecodeError, ValueError):
                    try:
                        content = paste_data
                        reader = csv.reader(io.StringIO(content))
                        raw_data = list(reader)
                        if raw_data:
                            headers = [h.strip().lower() for h in raw_data[0]]
                            raw_data = raw_data[1:]
                        data_format = 'csv'
                    except (ValueError, csv.Error, UnicodeDecodeError) as e:
                        logger.warning("Failed to parse pasted bulk marks content: %s", e)
                        messages.error(request, "Could not parse pasted content. Please provide valid CSV or JSON.")
                        return redirect('portal:bulk_upload_marks')
            else:
                file_ext = os.path.splitext(file.name)[1].lower()
                if file_ext == '.csv':
                    content = file.read().decode('utf-8-sig')
                    reader = csv.reader(io.StringIO(content))
                    raw_data = list(reader)
                    if raw_data:
                        headers = [h.strip().lower() for h in raw_data[0]]
                        raw_data = raw_data[1:]
                    data_format = 'csv'
                elif file_ext == '.json':
                    raw_data = json.load(file)
                    if not isinstance(raw_data, list):
                        messages.error(request, "JSON file must be a list of student records.")
                        return redirect('portal:bulk_upload_marks')
                    data_format = 'json'
                else:
                    messages.error(request, "Unsupported file format. Please use CSV or JSON.")
                    return redirect('portal:bulk_upload_marks')

            if data_format == 'json' and not isinstance(raw_data, list):
                messages.error(request, "JSON upload must contain a list of student records.")
                return redirect('portal:bulk_upload_marks')

            # Match Logic
            processed_records = []
            
            def find_idx(keywords):
                # Priority 1: Exact matches
                for i, h in enumerate(headers):
                    if h in keywords:
                        return i
                # Priority 2: Keyword is in header
                for i, h in enumerate(headers):
                    if any(k in h for k in keywords):
                        return i
                return -1

            idx_adm = find_idx(['adm', 'admission', 'no', 'number', 'adm no', 'adm number'])
            idx_name = find_idx(['name', 'student', 'full name', 'names', 'student name', 'student names', 'names of student'])
            
            def map_header_to_subject(h):
                h_clean = h.strip().lower()
                # 1. Exact match with name or code
                subj = all_subjects.filter(Q(name__iexact=h_clean) | Q(code__iexact=h_clean)).first()
                if subj: return subj
                
                # 2. Common aliases
                aliases = {
                    'mathematics': ['mat', 'math', 'maths'],
                    'mathematical activities': ['mat', 'math', 'maths'],
                    'english': ['eng'],
                    'kiswahili': ['kis', 'kisw'],
                    'integrated science': ['sci', 'science'],
                    'social studies': ['ss', 'soc', 'social'],
                    'religious education activities': ['cre', 'religious', 'ire', 'hre'],
                    'cre': ['religious'],
                    'physical education': ['pe', 'phys ed'],
                    'psychomotor activities': ['pe', 'phys ed', 'psych'],
                }
                for official, alias_list in aliases.items():
                    if h_clean in alias_list:
                        s = all_subjects.filter(name__iexact=official).first()
                        if s: return s
                
                # 3. Fuzzy/Contains
                if len(h_clean) >= 3:
                    for s in all_subjects:
                        if h_clean in s.name.lower() or s.name.lower() in h_clean:
                            return s
                return None

            # Subject Mapping (for 'all' subjects mode)
            subject_map = {}
            if subject_mode == 'all':
                for i, h in enumerate(headers):
                    if i == idx_adm or i == idx_name: continue
                    subj = map_header_to_subject(h)
                    if subj:
                        subject_map[i] = subj

            students_in_stream = list(Student.objects.filter(stream=stream, school=school))
            
            # Prepare fuzzy matching
            import difflib
# Prepare fuzzy matching
            from .utils import names_match
            def get_best_match(name_query):
                name_query = name_query.lower().strip()
                if not name_query:
                    return None, 0

                exact_matches = []
                best_ratio = 0
                best_student = None

                for s in students_in_stream:
                    full_name = f"{s.first_name} {s.last_name}"
                    is_match, score = names_match(name_query, full_name, threshold=0.85)

                    if score == 1.0:
                        exact_matches.append(s)
                    elif is_match and score > best_ratio:
                        best_ratio = score
                        best_student = s

                if len(exact_matches) > 1:
                    return exact_matches, 1.0  # collision
                if len(exact_matches) == 1:
                    return exact_matches[0], 1.0

                if best_student:
                    return best_student, best_ratio
                return None, 0

            if data_format == 'json':
                for entry in raw_data:
                    if not isinstance(entry, dict):
                        processed_records.append({
                            'adm': '---', 'name': 'Invalid record',
                            'status': 'failed', 'error': 'JSON list must contain objects with student fields.'
                        })
                        continue

                    adm_no = None
                    name_val = None
                    for k, v in entry.items():
                        kl = k.lower()
                        if any(kw in kl for kw in ['adm', 'admission']):
                            adm_no = str(v).strip()
                        elif any(kw in kl for kw in ['name', 'student', 'full name', 'student name']):
                            name_val = str(v).strip()
                    
                    student = None
                    match_error = None
                    
                    if adm_no:
                        student = next((s for s in students_in_stream if s.admission_number == adm_no), None)
                    
                    if not student and name_val:
                        match_res, ratio = get_best_match(name_val)
                        if isinstance(match_res, list):
                            match_error = "COLLISION"
                        elif match_res:
                            student = match_res
                        else:
                            match_error = "NOT_FOUND"
                    
                    if not student and not match_error:
                        match_error = "NO_IDENTIFIER"

                    # Extraction logic (similar to before but using identified student)
                    if student:
                        if subject_mode == 'single':
                            score = entry.get('score') or entry.get(single_subject.name) or entry.get(single_subject.code)
                            if score is not None:
                                processed_records.append({
                                    'student_id': student.id, 'adm': student.admission_number, 'name': f"{student.first_name} {student.last_name}",
                                    'subject_id': single_subject.id, 'subject_name': single_subject.name,
                                    'score': score, 'status': 'success'
                                })
                        else:
                            for k, v in entry.items():
                                if any(kw in k.lower() for kw in ['adm', 'admission', 'name']): continue
                                subj = map_header_to_subject(k)
                                if subj:
                                    processed_records.append({
                                        'student_id': student.id, 'adm': student.admission_number, 'name': f"{student.first_name} {student.last_name}",
                                        'subject_id': subj.id, 'subject_name': subj.name,
                                        'score': v, 'status': 'success'
                                    })
                    else:
                        processed_records.append({
                            'adm': adm_no or '---', 'name': name_val or 'Unknown', 
                            'status': 'failed', 'error': 'Name collision found. Please enter manually.' if match_error == 'COLLISION' else f'Student not found: {name_val}'
                        })
            else:
                for row in raw_data:
                    adm_no = str(row[idx_adm]).strip() if idx_adm != -1 and idx_adm < len(row) else None
                    name_val = str(row[idx_name]).strip() if idx_name != -1 and idx_name < len(row) else None
                    
                    student = None
                    match_error = None

                    if adm_no:
                        student = next((s for s in students_in_stream if s.admission_number == adm_no), None)
                    
                    if not student and name_val:
                        match_res, ratio = get_best_match(name_val)
                        if isinstance(match_res, list):
                            match_error = "COLLISION"
                        elif match_res:
                            student = match_res
                        else:
                            match_error = "NOT_FOUND"

                    if student:
                        if subject_mode == 'single':
                            # Try to find a column that isn't ADM or Name
                            score = None
                            for i, val in enumerate(row):
                                if i != idx_adm and i != idx_name:
                                    score = val
                                    break
                            if score is not None:
                                processed_records.append({
                                    'student_id': student.id, 'adm': student.admission_number, 'name': f"{student.first_name} {student.last_name}",
                                    'subject_id': single_subject.id, 'subject_name': single_subject.name,
                                    'score': score, 'status': 'success'
                                })
                        else:
                            for i, subj in subject_map.items():
                                if i < len(row):
                                    score = row[i]
                                    if score:
                                        processed_records.append({
                                            'student_id': student.id, 'adm': student.admission_number, 'name': f"{student.first_name} {student.last_name}",
                                            'subject_id': subj.id, 'subject_name': subj.name,
                                            'score': score, 'status': 'success'
                                        })
                    else:
                         processed_records.append({
                            'adm': adm_no or '---', 'name': name_val or 'Unknown', 
                            'status': 'failed', 'error': 'Multiple students with this name. Match manually.' if match_error == 'COLLISION' else f'Student not found'
                        })

            # Clean and validate scores
            final_records = []
            for rec in processed_records:
                if rec['status'] == 'failed':
                    final_records.append(rec)
                    continue
                
                score_raw = str(rec['score']).strip().upper()
                if not score_raw: continue

                if score_raw == 'X':
                    continue # Skip X (delete handled by manual entry, bulk usually means adding)
                elif score_raw == 'Y':
                    rec['score'] = -1
                else:
                    try:
                        rec['score'] = float(score_raw)
                    except ValueError:
                        rec['status'] = 'failed'
                        rec['error'] = f"Invalid score: {score_raw}"
                
                final_records.append(rec)

            return render(request, 'portal/marks/bulk_upload_confirm.html', {
                'records': final_records,
                'assessment': assessment,
                'subject_mode': subject_mode,
                'single_subject': single_subject,
                'stream': stream
            })

        except Exception as e:
            messages.error(request, f"Error processing file: {str(e)}")
            return redirect('portal:bulk_upload_marks')

    return render(request, 'portal/marks/bulk_upload_form.html', {
        'grades': grades,
        'assessments': assessments,
        'subjects': all_subjects,
        'pre_grade_id': request.GET.get('grade_id'),
        'pre_stream_id': request.GET.get('stream_id'),
        'pre_assessment_id': request.GET.get('assessment_id'),
        'pre_subject_id': request.GET.get('subject_id'),
        'pre_subject_mode': request.GET.get('subject_mode', 'single'),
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
        subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")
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
def progress_report_view(request):
    school = request.user.school
    report_type = request.GET.get('type', 'student')
    
    grades = GradeDefinition.objects.filter(school=school)
    all_subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")
    years = Assessment.objects.filter(school=school).values_list('academic_year', flat=True).distinct().order_by('-academic_year')
    
    selected_grade_id = request.GET.get('grade_id')
    selected_subject_id = request.GET.get('subject_id')
    selected_year = request.GET.get('year')
    student_query = request.GET.get('student_query', '')
    
    data = []
    table_data = []
    error = None

    if report_type == 'student' and student_query:
        student = Student.objects.filter(
            Q(first_name__icontains=student_query) | 
            Q(last_name__icontains=student_query) | 
            Q(admission_number__icontains=student_query),
            school=school
        ).first()
        
        if student:
            marks = Mark.objects.filter(student=student).select_related('assessment').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
            if selected_year:
                marks = marks.filter(assessment__academic_year=selected_year)
            
            # Group marks by assessment
            assessment_groups = {}
            for m in marks:
                if not m.assessment: continue
                aid = m.assessment.id
                if aid not in assessment_groups:
                    assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name} ({m.assessment.academic_year})"}
                
                if m.score >= 0:
                    # Normalize to 100%
                    percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                    assessment_groups[aid]['sum'] += percentage
                    assessment_groups[aid]['count'] += 1
            
            for aid, group in assessment_groups.items():
                if group['count'] > 0:
                    avg = group['sum'] / group['count']
                    data.append({'label': group['label'], 'avg': avg})
                    table_data.append({'label': group['label'], 'avg': avg, 'count': group['count']})
        else:
            error = "Student not found."

    elif report_type == 'class' and selected_grade_id:
        marks = Mark.objects.filter(student__grade_id=selected_grade_id, school=school).select_related('assessment').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
        if selected_year:
            marks = marks.filter(assessment__academic_year=selected_year)
            
        assessment_groups = {}
        for m in marks:
            if not m.assessment: continue
            aid = m.assessment.id
            if aid not in assessment_groups:
                assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name}"}
            
            if m.score >= 0:
                percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                assessment_groups[aid]['sum'] += percentage
                assessment_groups[aid]['count'] += 1
        
        for aid, group in assessment_groups.items():
            if group['count'] > 0:
                avg = group['sum'] / group['count']
                data.append({'label': group['label'], 'avg': avg})
                table_data.append({'label': group['label'], 'avg': avg, 'count': group['count']})

    elif report_type == 'subject' and selected_subject_id:
        marks = Mark.objects.filter(subject_id=selected_subject_id, school=school).select_related('assessment').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
        if selected_grade_id:
            marks = marks.filter(student__grade_id=selected_grade_id)
        if selected_year:
            marks = marks.filter(assessment__academic_year=selected_year)
            
        assessment_groups = {}
        for m in marks:
            if not m.assessment: continue
            aid = m.assessment.id
            if aid not in assessment_groups:
                assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name}"}
            
            if m.score >= 0:
                percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                assessment_groups[aid]['sum'] += percentage
                assessment_groups[aid]['count'] += 1
        
        for aid, group in assessment_groups.items():
            if group['count'] > 0:
                avg = group['sum'] / group['count']
                data.append({'label': group['label'], 'avg': avg})
                table_data.append({'label': group['label'], 'avg': avg, 'count': group['count']})

    context = {
        'report_type': report_type,
        'grades': grades,
        'all_subjects': all_subjects,
        'years': years,
        'selected_grade_id': selected_grade_id,
        'selected_subject_id': selected_subject_id,
        'selected_year': selected_year,
        'student_query': student_query,
        'data': data,
        'table_data': table_data,
        'error': error
    }
    return render(request, 'portal/reports/progress_report.html', context)

@login_required
def branding_setup(request):
    """
    RESTRICTED: Only Administrators can modify school branding (logos, signatures, stamps).
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can modify school branding.")
        return redirect('portal:dashboard')

    school = request.user.school
    branding, created = SchoolBranding.objects.get_or_create(school=school)

    if request.method == 'POST':
        report_card_name = request.POST.get('report_card_name')
        head_designation = request.POST.get('head_designation')
        head_name = request.POST.get('head_name')
        
        if report_card_name is not None:
            branding.report_card_name = report_card_name
        
        if head_designation:
            branding.head_designation = head_designation
        
        if head_name is not None:
            branding.head_name = head_name

        # Removal Logic
        if request.POST.get('clear_logo') == 'true':
            if branding.logo: branding.logo.delete()
        if request.POST.get('clear_sig') == 'true':
            if branding.head_signature: branding.head_signature.delete()
        if request.POST.get('clear_stamp') == 'true':
            if branding.school_stamp: branding.school_stamp.delete()

        if 'logo' in request.FILES: branding.logo = request.FILES['logo']
        
        # Signature Handling (File or Base64)
        sig_base64 = request.POST.get('signature_base64')
        if sig_base64:
            from django.core.files.base import ContentFile
            import base64
            import uuid

            format, imgstr = sig_base64.split(';base64,')
            ext = format.split('/')[-1]
            filename = f"head_sig_{uuid.uuid4()}.{ext}"
            data = ContentFile(base64.b64decode(imgstr), name=filename)
            branding.head_signature = data
        elif 'head_signature' in request.FILES:
            branding.head_signature = request.FILES['head_signature']

        if 'school_stamp' in request.FILES: branding.school_stamp = request.FILES['school_stamp']
        branding.save()
        messages.success(request, "Branding updated successfully!")
        return redirect('portal:branding_setup')

    return render(request, 'portal/reports/branding_setup.html', {'branding': branding})

@login_required
def class_teachers_setup(request):
    """
    RESTRICTED: Only Administrators can assign teachers to specific classes.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can assign class teachers.")
        return redirect('portal:dashboard')

    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    grades = GradeDefinition.objects.filter(school=school)

    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        stream_id = request.POST.get('stream_id')
        is_ct = request.POST.get('is_class_teacher') == 'on'
        signature = request.FILES.get('signature')

        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)

        # Signature Handling (File or Base64)
        sig_base64 = request.POST.get('signature_base64')
        if sig_base64:
            from django.core.files.base import ContentFile
            import base64
            import uuid

            format, imgstr = sig_base64.split(';base64,')
            ext = format.split('/')[-1]
            filename = f"teacher_sig_{uuid.uuid4()}.{ext}"
            data = ContentFile(base64.b64decode(imgstr), name=filename)
            teacher.signature = data
        elif signature:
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
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    assessments = Assessment.objects.filter(school=school).order_by('-id')
    
    grade_id = request.GET.get('grade')
    stream_id = request.GET.get('stream')
    selected_pathway_id = request.GET.get('pathway')
    selected_assessment_ids = request.GET.getlist('assessments')
    if not selected_assessment_ids:
        selected_assessment_ids = request.GET.getlist('assessment_id')
    grading_system = request.GET.get('grading_system', 'CBC')
    
    rankings = []
    subjects = []
    summary = {
        'subject_stats': {},
        'stream_stats': {},
        'grade_counts': {},
        'comparison_data': []
    }
    pathway_rankings = []
    valid_assessment_ids = []
    selected_pathway_context = ''
    enabled_pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().order_by('name')

    if grade_id and selected_assessment_ids:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        all_students_in_grade = Student.objects.filter(grade=grade, school=school)
        selected_pathway = None
        if getattr(grade, 'requires_pathway', False) and selected_pathway_id:
            selected_pathway = enabled_pathways.filter(id=selected_pathway_id).first()
            if selected_pathway:
                selected_pathway_context = str(selected_pathway.id)
        
        # Determine the target students for the display (might be filtered by stream)
        display_students = all_students_in_grade
        if stream_id:
            display_students = display_students.filter(stream_id=stream_id)

        # Filter subjects relevant to this grade's category
        subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")
        if grade.category:
            subjects = subjects.filter(grade_categories=grade.category)

        # Get weights as direct percentage contributions.
        weights, valid_assessment_ids = parse_assessment_weights(request, selected_assessment_ids)
        total_weight = sum(weights.values())
        if total_weight > 100.0:
            messages.error(request, "Total selected assessment weights cannot exceed 100%. Please adjust the weights.")
            weights = {}
            valid_assessment_ids = []
        
        # PRE-FETCH: Get all marks for all students in the grade (to compute overall rank)
        all_marks = Mark.objects.filter(
            student__in=all_students_in_grade,
            assessment_id__in=valid_assessment_ids
        ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score')

        marks_lookup = {}
        for m in all_marks:
            sid, sub_id, aid = m['student_id'], m['subject_id'], m['assessment_id']
            if sid not in marks_lookup: marks_lookup[sid] = {}
            if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
            marks_lookup[sid][sub_id][aid] = normalize_score(float(m['score']), m['max_score'])

        # PREVIOUS POINTS LOGIC
        previous_avg_lookup = {}
        earliest_selected_id = min(valid_assessment_ids) if valid_assessment_ids else 0
        prev_assessment = Assessment.objects.filter(
            school=school,
            id__lt=earliest_selected_id
        ).order_by('-id').first()
        
        if prev_assessment:
            prev_marks = Mark.objects.filter(
                student__in=all_students_in_grade,
                assessment=prev_assessment
            ).values('student_id', 'subject_id', 'score', 'max_score')

            temp_prev = {}
            for pm in prev_marks:
                sid = pm['student_id']
                if sid not in temp_prev: temp_prev[sid] = []
                temp_prev[sid].append(normalize_score(pm['score'], pm['max_score']))
            
            for sid, scores in temp_prev.items():
                if scores:
                    previous_avg_lookup[sid] = round(sum(scores) / len(scores), 2)

        # Helper: compute rankings for a given student queryset/list
        def compute_rankings(student_iterable, ranking_subjects=None):
            ranking_subjects = list(subjects if ranking_subjects is None else ranking_subjects)
            results = []
            for student in student_iterable:
                subject_results = {}
                subject_averages = []
                student_marks = marks_lookup.get(student.id, {})

                # per-subject weighted score
                for subject in ranking_subjects:
                    weighted_score = 0
                    subject_weight_total = 0
                    subject_marks = student_marks.get(subject.id, {})
                    for aid, weight in weights.items():
                        mark_score = subject_marks.get(aid)
                        if mark_score is not None:
                            weighted_score += (mark_score * (weight / 100.0))
                            subject_weight_total += weight
                    if subject_weight_total > 0:
                        subject_results[subject.id] = round(weighted_score, 1)
                        subject_averages.append(subject_results[subject.id])
                    else:
                        subject_results[subject.id] = None

                # display maps
                subject_display = {}
                subject_score_map = {}
                subject_grade_map = {}
                for subject in ranking_subjects:
                    if subject_results.get(subject.id) is not None:
                        score_val = subject_results[subject.id]
                        if grading_system == 'CBC':
                            grade_code = get_cbc_grade(score_val)[0]
                        else:
                            grade_code = get_844_grade(score_val)
                        try:
                            score_int = int(round(float(score_val)))
                            score_str = f"{score_int:02d}"
                        except (ValueError, TypeError):
                            score_str = str(score_val)
                            score_int = score_val
                        subject_display[subject.id] = f"{score_str} {grade_code}"
                        subject_score_map[subject.id] = score_int
                        subject_grade_map[subject.id] = grade_code
                    else:
                        subject_display[subject.id] = None
                        subject_score_map[subject.id] = None
                        subject_grade_map[subject.id] = None

                avg = sum(subject_averages) / len(subject_averages) if subject_averages else 0
                prev_avg = previous_avg_lookup.get(student.id, 0)

                missing_count = sum(1 for sub in ranking_subjects if subject_results.get(sub.id) is None)

                results.append({
                    'student': student,
                    'subject_results': subject_results,
                    'subject_display': subject_display,
                    'subject_score_map': subject_score_map,
                    'subject_grade_map': subject_grade_map,
                    'total_avg': round(avg, 2),
                    'prev_avg': prev_avg if prev_avg > 0 else None,
                    'deviation': round(float(avg) - float(prev_avg), 2) if prev_avg > 0 else None,
                    'grade': get_844_grade(avg) if grading_system == '844' else get_cbc_grade(avg)[0],
                    'stream_id': student.stream_id,
                    'missing_count': missing_count
                })

            # Sort and assign overall/stream ranks
            results = sorted(results, key=lambda x: (x['missing_count'], -x['total_avg']))
            for idx, item in enumerate(results):
                item['overall_rank'] = idx + 1

            stream_counters_local = {}
            for item in results:
                sid = item['stream_id']
                if sid not in stream_counters_local: stream_counters_local[sid] = 0
                stream_counters_local[sid] += 1
                item['stream_rank'] = stream_counters_local[sid]

            return results

        # Compute rankings for the whole grade (institutional) as before
        all_rankings = compute_rankings(all_students_in_grade)

        # Also compute per-pathway rankings for senior grades that require pathways
        pathway_rankings = []
        if getattr(grade, 'requires_pathway', False):
            enabled = SchoolEnabledPathway.objects.filter(school=school, enabled=True).select_related('pathway')
            if selected_pathway:
                enabled = enabled.filter(pathway=selected_pathway)
            for ep in enabled:
                p = ep.pathway
                students_in_pathway = all_students_in_grade.filter(pathway=p)
                if students_in_pathway.exists():
                    pathway_subjects = list(get_pathway_enabled_subjects(school, p))
                    pr = compute_rankings(students_in_pathway, pathway_subjects)
                    pathway_rankings.append({'pathway': p, 'subjects': pathway_subjects, 'rankings': pr})

        # Filter for display (if stream_id is set)
        if stream_id:
            rankings = [r for r in all_rankings if str(r['stream_id']) == str(stream_id)]
        else:
            rankings = all_rankings
        if selected_pathway and pathway_rankings:
            selected_pathway_table = pathway_rankings[0]
            rankings = selected_pathway_table['rankings']
            subjects = selected_pathway_table['subjects']
            if stream_id:
                rankings = [r for r in rankings if str(r['stream_id']) == str(stream_id)]
                selected_pathway_table['rankings'] = rankings
        elif selected_pathway:
            subjects = list(get_pathway_enabled_subjects(school, selected_pathway))
            rankings = []
            pathway_rankings = [{
                'pathway': selected_pathway,
                'subjects': subjects,
                'rankings': rankings
            }]

        # COMPUTE SUMMARY STATISTICS
        if rankings:
            # 1. Subject Stats
            subject_assignments = SubjectAssignment.objects.filter(
                school=school,
                stream__grade=grade,
                subject__in=subjects
            ).select_related('teacher')
            
            # Map assignments for easy lookup [subject_id][stream_id] -> teacher_name
            teacher_map = {}
            for sa in subject_assignments:
                sub_id = sa.subject_id
                str_id = sa.stream_id
                if sub_id not in teacher_map: teacher_map[sub_id] = {}
                teacher_map[sub_id][str_id] = f"{sa.teacher.first_name} {sa.teacher.last_name}"

            for subject in subjects:
                scores = [r['subject_results'][subject.id] for r in rankings if r['subject_results'][subject.id] is not None]
                if scores:
                    subj_avg = sum(scores) / len(scores)
                    # Find top student(s) for this subject
                    max_score = max(scores)
                    
                    # Get top 3 students for this subject
                    subject_rankings = [
                        {'student': r['student'], 'score': r['subject_results'][subject.id]}
                        for r in rankings if r['subject_results'][subject.id] is not None
                    ]
                    subject_rankings = sorted(subject_rankings, key=lambda x: x['score'], reverse=True)
                    top_3 = subject_rankings[:3]

                    # Determine teacher(s) for this subject
                    assigned_teachers = []
                    if stream_id:
                        t_name = teacher_map.get(subject.id, {}).get(int(stream_id))
                        if t_name: assigned_teachers.append(t_name)
                    else:
                        # Institutional view: collect all teachers for this subject in this grade
                        t_names = list(set(teacher_map.get(subject.id, {}).values()))
                        assigned_teachers = t_names

                    summary['subject_stats'][subject.id] = {
                        'id': subject.id,
                        'name': subject.name,
                        'avg': round(subj_avg, 2),
                        'max': max_score,
                        'top_students': [ts['student'] for ts in top_3],
                        'top_scores': [ts['score'] for ts in top_3],
                        'teachers': assigned_teachers
                    }
            
            # Rank Subjects by Performance
            summary['ranked_subjects'] = sorted(
                [data for sid, data in summary['subject_stats'].items()],
                key=lambda x: x['avg'],
                reverse=True
            )
            for idx, item in enumerate(summary['ranked_subjects']):
                item['rank'] = idx + 1
            
            # 2. Grade Counts
            for r in rankings:
                g = r['grade']
                summary['grade_counts'][g] = summary['grade_counts'].get(g, 0) + 1
            
            # 3. Stream Stats (only if showing institutional view)
            if not stream_id:
                for s in grade.streams.all():
                    stream_rank_source = rankings if selected_pathway else all_rankings
                    s_results = [r['total_avg'] for r in stream_rank_source if r['stream_id'] == s.id]
                    if s_results:
                        summary['stream_stats'][s.id] = {
                            'avg': round(sum(s_results) / len(s_results), 2),
                            'count': len(s_results)
                        }

            # 4. Comparison chart data: compare current computed average to the previous assessment
            summary['comparison_data'] = []
            if rankings:
                current_avg = round(sum(r['total_avg'] for r in rankings) / len(rankings), 2)
                previous_values = [r['prev_avg'] for r in rankings if r.get('prev_avg') is not None]
                if previous_values:
                    previous_avg = round(sum(previous_values) / len(previous_values), 2)
                    summary['comparison_data'].append({
                        'label': prev_assessment.name if prev_assessment else 'Previous Assessment',
                        'value': previous_avg
                    })
                summary['comparison_data'].append({
                    'label': 'Current Selection',
                    'value': current_avg
                })

    branding = SchoolBranding.objects.filter(school=school).first()
    selected_assessment_objects = Assessment.objects.filter(id__in=valid_assessment_ids)

    grade_scale_844 = [
        {'grade': 'A', 'range': '80 - 100'},
        {'grade': 'A-', 'range': '75 - 79'},
        {'grade': 'B+', 'range': '70 - 74'},
        {'grade': 'B', 'range': '65 - 69'},
        {'grade': 'B-', 'range': '60 - 64'},
        {'grade': 'C+', 'range': '55 - 59'},
        {'grade': 'C', 'range': '50 - 54'},
        {'grade': 'C-', 'range': '45 - 49'},
        {'grade': 'D+', 'range': '40 - 44'},
        {'grade': 'D', 'range': '35 - 39'},
        {'grade': 'D-', 'range': '30 - 34'},
        {'grade': 'E', 'range': '0 - 29'}
    ]
    grade_scale_cbc = [
        {'grade': 'EE1', 'range': '90 - 100'},
        {'grade': 'EE2', 'range': '75 - 89'},
        {'grade': 'ME1', 'range': '58 - 74'},
        {'grade': 'ME2', 'range': '41 - 57'},
        {'grade': 'AE1', 'range': '31 - 40'},
        {'grade': 'AE2', 'range': '21 - 30'},
        {'grade': 'BE1', 'range': '11 - 20'},
        {'grade': 'BE2', 'range': '0 - 10'}
    ]

    return render(request, 'portal/reports/view_rankings.html', {
        'grades': grades,
        'assessments': assessments,
        'rankings': rankings,
        'subjects': subjects,
        'summary': summary,
        'pathway_rankings': pathway_rankings,
        'enabled_pathways': enabled_pathways,
        'selected_grade': grade_id,
        'selected_stream': stream_id,
        'selected_pathway': selected_pathway_context,
        'selected_assessments': valid_assessment_ids,
        'selected_assessment_objects': selected_assessment_objects,
        'branding': branding,
        'grading_system': grading_system,
        'grade_scale_844': grade_scale_844,
        'grade_scale_cbc': grade_scale_cbc,
        'request_get': request.GET,
        'active': 'rankings'
    })

@login_required
def generate_reports(request):
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    academic_terms = AcademicTerm.objects.filter(school=school).order_by('-year', '-is_active', 'name')
    fee_structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade').order_by('category__name', 'grade__name', 'term')
    enabled_pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().order_by('name')
    
    selected_term_id = request.GET.get('term_id')
    assessments = Assessment.objects.filter(school=school)
    
    if selected_term_id:
        assessments = assessments.filter(academic_term_id=selected_term_id)
    elif academic_terms.filter(is_active=True).exists():
        # Default to active term if no term selected
        active_term = academic_terms.filter(is_active=True).first()
        assessments = assessments.filter(Q(academic_term=active_term) | Q(academic_year=active_term.year))

    assessments = assessments.order_by('-created_at')

    # Safely parse assessment IDs
    selected_aid_strings = request.GET.getlist('assessment_id')
    valid_aids = []
    for aid in selected_aid_strings:
        if aid and aid.isdigit():
            valid_aids.append(int(aid))

    return render(request, 'portal/reports/generate_form.html', {
        'grades': grades,
        'streams': streams,
        'assessments': assessments,
        'academic_terms': academic_terms,
        'enabled_pathways': enabled_pathways,
        'selected_term_id': selected_term_id,
        'selected_grade': request.GET.get('grade_id'),
        'selected_stream': request.GET.get('stream_id'),
        'selected_pathway': request.GET.get('pathway_id', ''),
        'selected_fee': request.GET.get('outstanding_fee_id', 'all'),
        'fee_structures': fee_structures,
        'selected_assessments': valid_aids,
        'system': request.GET.get('system', 'CBC'),
        'request_get': request.GET
    })

@login_required
def check_report_requirements(request):
    school = request.user.school
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    pathway_id = request.GET.get('pathway_id')

    if not grade_id and not stream_id:
        return JsonResponse({'has_missing': False})

    streams = StreamDefinition.objects.filter(school=school)
    selected_grade = None

    if stream_id and stream_id.isdigit():
        streams = streams.filter(id=int(stream_id))
        if streams.exists():
            selected_grade = streams.first().grade
    elif grade_id and grade_id.isdigit():
        streams = streams.filter(grade_id=int(grade_id))
        selected_grade = GradeDefinition.objects.filter(id=int(grade_id), school=school).first()
    else:
        return JsonResponse({'has_missing': False})

    if not selected_grade:
        return JsonResponse({'has_missing': False})

    selected_pathway = None
    if selected_grade.requires_pathway and pathway_id and pathway_id != 'all':
        selected_pathway = Pathway.objects.filter(
            id=pathway_id,
            schoolenabledpathway__school=school,
            schoolenabledpathway__enabled=True
        ).first()

    if selected_pathway:
        subjects = get_pathway_enabled_subjects(school, selected_pathway)
    elif selected_grade.requires_pathway:
        enabled_pathways = Pathway.objects.filter(
            schoolenabledpathway__school=school,
            schoolenabledpathway__enabled=True
        ).prefetch_related('tracks').distinct()
        pathway_subject_ids = set()
        for pathway in enabled_pathways:
            pathway_subject_ids.update(get_pathway_enabled_subjects(school, pathway).values_list('id', flat=True))
        subjects = Subject.objects.filter(school=school, id__in=pathway_subject_ids)
    elif selected_grade.category:
        subjects = Subject.objects.filter(school=school, grade_categories=selected_grade.category).distinct()
    else:
        subjects = Subject.objects.filter(school=school).distinct()
    
    subjects = subjects.exclude(name__icontains="test")

    missing_subjects = []
    missing_class_teachers = []
    missing_branding = {}

    assignments = SubjectAssignment.objects.filter(school=school, stream__in=streams, subject__in=subjects)
    assigned_map = {(a.stream_id, a.subject_id) for a in assignments}

    for stream in streams:
        for subject in subjects:
            if (stream.id, subject.id) not in assigned_map:
                missing_subjects.append({
                    'stream_name': f"{stream.grade.name} {stream.name}",
                    'subject_name': subject.name
                })

        has_ct = TeacherProfile.objects.filter(school=school, is_class_teacher=True, assigned_stream=stream).exists()
        if not has_ct:
            missing_class_teachers.append({
                'stream_name': f"{stream.grade.name} {stream.name}"
            })

    branding = SchoolBranding.objects.filter(school=school).first()
    missing_branding_name = not branding or not branding.head_name
    missing_branding_sig = not branding or not branding.head_signature

    if missing_branding_name or missing_branding_sig:
        missing_branding = {
            'missing_name': missing_branding_name,
            'missing_signature': missing_branding_sig,
            'head_designation': branding.get_head_designation_display() if (branding and branding.head_designation) else "Headteacher"
        }

    has_missing = bool(missing_subjects or missing_class_teachers or missing_branding)

    return JsonResponse({
        'has_missing': has_missing,
        'missing_subjects': missing_subjects,
        'missing_class_teachers': missing_class_teachers,
        'missing_branding': missing_branding
    })

@login_required
def download_reports_xlsx(request):
    school = request.user.school
    selected_aid_strings = request.GET.getlist('assessment_id')
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    pathway_id = request.GET.get('pathway_id')
    system = request.GET.get('system', 'CBC')

    if not selected_aid_strings:
        messages.error(request, "Select at least one assessment.")
        return redirect('portal:generate_reports')

    # Get weights logic consistent with generate_reports_html
    weights, valid_aids = parse_assessment_weights(request, selected_aid_strings)
    total_weight = sum(weights.values())
    if total_weight > 100.0:
        messages.error(request, "Total selected assessment weights cannot exceed 100%. Please adjust the weights.")
        return redirect('portal:generate_reports')

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # Base query
    query = Student.objects.filter(school=school)
    if stream_id:
        query = query.filter(stream_id=stream_id)
    if grade_id:
        query = query.filter(grade_id=grade_id)
        selected_grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        selected_pathway = None
        if selected_grade.requires_pathway and pathway_id and pathway_id != 'all':
            selected_pathway = Pathway.objects.filter(
                id=pathway_id,
                schoolenabledpathway__school=school,
                schoolenabledpathway__enabled=True
            ).first()
        if selected_pathway:
            query = query.filter(pathway=selected_pathway)
            subjects = get_pathway_enabled_subjects(school, selected_pathway)
        elif selected_grade.requires_pathway:
            enabled_pathways = Pathway.objects.filter(
                schoolenabledpathway__school=school,
                schoolenabledpathway__enabled=True
            ).prefetch_related('tracks').distinct()
            pathway_subject_ids = set()
            for pathway in enabled_pathways:
                pathway_subject_ids.update(get_pathway_enabled_subjects(school, pathway).values_list('id', flat=True))
            subjects = Subject.objects.filter(school=school, id__in=pathway_subject_ids)
        else:
            subjects = Subject.objects.filter(school=school, grade_categories=selected_grade.category)
    elif stream_id:
        selected_stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        if selected_stream.grade and selected_stream.grade.category:
            subjects = Subject.objects.filter(school=school, grade_categories=selected_stream.grade.category)
        else:
            subjects = Subject.objects.filter(school=school)
    else:
        subjects = Subject.objects.filter(school=school)
    subjects = subjects.exclude(name__icontains="test")

    # Prepare data per stream
    stream_ids = query.values_list('stream_id', flat=True).distinct()
    streams = StreamDefinition.objects.filter(id__in=stream_ids).select_related('grade')

    for stream in streams:
        ws = wb.create_sheet(title=f"{stream.grade.name} {stream.name}"[:30])
        headers = ["Rank", "ADM No", "Student Name"] + [s.name for s in subjects] + ["Total Score", "Average (%)", "Mean Grade"]
        ws.append(headers)

        students = query.filter(stream=stream)

        # PRE-FETCH: Bulk fetch marks for all students in this stream
        stream_marks = Mark.objects.filter(
            student__in=students,
            assessment_id__in=valid_aids
        ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score')

        marks_lookup = {}
        for m in stream_marks:
            sid, sub_id, aid = m['student_id'], m['subject_id'], m['assessment_id']
            if sid not in marks_lookup: marks_lookup[sid] = {}
            if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
            marks_lookup[sid][sub_id][aid] = normalize_score(m['score'], m['max_score'])

        student_data = []

        for student in students:
            res = {
                'student': student,
                'subject_scores': [],
                'total_score': 0,
                'count': 0
            }

            student_marks = marks_lookup.get(student.id, {})
            for sub in subjects:
                weighted_score = Decimal('0')
                has_mark = False
                subject_marks = student_marks.get(sub.id, {})
                for aid, weight in weights.items():
                    m_score = subject_marks.get(aid)
                    if m_score is not None and m_score >= 0:
                        weighted_score += (m_score * Decimal(str(weight / 100.0)))
                        has_mark = True

                if has_mark:
                    score = round(weighted_score, 1)
                    res['subject_scores'].append(score)
                    res['total_score'] += weighted_score
                    res['count'] += 1
                else:
                    res['subject_scores'].append("")

            res['avg'] = res['total_score'] / res['count'] if res['count'] > 0 else 0
            student_data.append(res)

        # Sort by average for ranking
        student_data.sort(key=lambda x: x['avg'], reverse=True)

        for idx, item in enumerate(student_data, 1):
            s = item['student']
            row = [
                idx, 
                s.admission_number, 
                f"{s.first_name} {s.last_name}",
            ] + item['subject_scores'] + [
                round(item['total_score'], 1),
                round(item['avg'], 1),
                get_844_grade(item['avg']) if system == '844' else get_cbc_grade(item['avg'])[0]
            ]
            ws.append(row)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    filename = f"Performance_Matrix_{timezone.now().strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

def normalize_score(score, max_score):
    """Return score normalized to a 0-100 scale.

    If max_score is already 100 (or missing), return score as-is.
    A cancelled mark (score == -1) is returned unchanged.
    """
    if score is None:
        return None
    try:
        s = float(score)
    except (TypeError, ValueError):
        return score
    if s == -1:
        return -1  # cancelled / Y mark — leave unchanged
    try:
        ms = float(max_score) if max_score else 100.0
        if ms <= 0:
            ms = 100.0
        if ms == 100.0:
            return s   # already out of 100 — no-op
        return s / ms * 100.0
    except (TypeError, ValueError, ZeroDivisionError):
        return s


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

def get_cbc_grade(score):
    if score >= 90: return "EE1", "Exceeding Expectation"
    if score >= 75: return "EE2", "Exceeding Expectation"
    if score >= 58: return "ME1", "Meeting Expectation"
    if score >= 41: return "ME2", "Meeting Expectation"
    if score >= 31: return "AE1", "Approaching Expectation"
    if score >= 21: return "AE2", "Approaching Expectation"
    if score >= 11: return "BE1", "Below Expectation"
    return "BE2", "Below Expectation"

@login_required
def download_report_pdf(request):
    school = request.user.school
    selected_assessment_ids = request.GET.getlist('assessment_id')
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    student_id = request.GET.get('student_id')
    system = request.GET.get('system', '844') # '844' or 'CBC'

    if not selected_assessment_ids:
        return HttpResponse("At least one Assessment ID required")

    branding = SchoolBranding.objects.filter(school=school).first()

    students = Student.objects.filter(school=school)
    if student_id:
        students = students.filter(id=student_id)
    elif stream_id:
        students = students.filter(stream_id=stream_id)
    elif grade_id:
        students = students.filter(grade_id=grade_id)

    # Get weights as direct percentage contributions.
    weights, valid_assessment_ids = parse_assessment_weights(request, selected_assessment_ids)
    if not weights:
        return HttpResponse("No valid assessments selected")

    total_weight = sum(weights.values())
    if total_weight > 100.0:
        return HttpResponse("Total selected assessment weights cannot exceed 100%.", status=400)

    response = HttpResponse(content_type='application/pdf')
    # Optimized: Fetch assessment names in bulk
    all_selected_assessments = Assessment.objects.filter(id__in=selected_assessment_ids)
    assessment_names_list = [a.name for a in all_selected_assessments]
    assessment_names = "Combined_Exam" if len(assessment_names_list) > 1 else (assessment_names_list[0] if assessment_names_list else "Report")
    response['Content-Disposition'] = f'attachment; filename="Reports_{assessment_names}.pdf"'

    c = canvas.Canvas(response, pagesize=letter)
    width, height = letter

    # Custom Colors
    INDIGO = colors.HexColor('#4f46e5')
    SKY = colors.HexColor('#0ea5e9')
    EMERALD = colors.HexColor('#10b981')
    SLATE_900 = colors.HexColor('#0f172a')
    SLATE_500 = colors.HexColor('#64748b')
    SLATE_100 = colors.HexColor('#f1f5f9')
    SLATE_50 = colors.HexColor('#f8fafc')

    # PRE-FETCH: Get ALL marks for ALL selected students and assessments in one go
    all_marks = Mark.objects.filter(
        student__in=students,
        assessment_id__in=weights.keys()
    ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score')

    # Structure marks for O(1) lookup: marks_lookup[student_id][subject_id][assessment_id] = score
    marks_lookup = {}
    student_subject_ids = {}
    for m in all_marks:
        sid = m['student_id']
        sub_id = m['subject_id']
        aid = m['assessment_id']
        if sid not in marks_lookup: marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id][aid] = normalize_score(m['score'], m['max_score'])
        if sub_id:
            if sid not in student_subject_ids: student_subject_ids[sid] = set()
            student_subject_ids[sid].add(sub_id)

    # PRE-FETCH: Get ALL subject assignments for the streams of these students
    stream_ids = students.values_list('stream_id', flat=True).distinct()
    all_assignments = SubjectAssignment.objects.filter(
        stream_id__in=stream_ids
    ).select_related('subject', 'teacher')

    assignments_lookup = {}
    for sa in all_assignments:
        if sa.stream_id not in assignments_lookup: assignments_lookup[sa.stream_id] = []
        assignments_lookup[sa.stream_id].append(sa)

    # PRE-FETCH: Get subjects configured for each student's grade category
    students = list(students)
    grade_category_ids = {
        s.grade.category_id for s in students
        if hasattr(s, 'grade') and s.grade and getattr(s.grade, 'category_id', None)
    }
    grade_subjects = Subject.objects.filter(
        school=school,
        grade_categories__id__in=grade_category_ids
    ).distinct().prefetch_related('grade_categories') if grade_category_ids else []
    subjects_by_category = {}
    for sub in grade_subjects:
        for category in sub.grade_categories.all():
            if category.id in grade_category_ids:
                subjects_by_category.setdefault(category.id, []).append(sub)

    ranking_pathway_ids = set()
    try:
        ranking_pathway_ids = {
            pid for pid in ranking_students.values_list('pathway_id', flat=True)
            if pid
        }
    except Exception:
        logger.warning("Failed to fetch ranking pathway IDs", exc_info=True)
        ranking_pathway_ids = set()

    target_pathway_ids = {
        getattr(s, 'pathway_id', None) for s in target_students
        if getattr(s, 'pathway_id', None)
    }
    pathway_subjects_by_id = {
        pathway.id: list(get_pathway_enabled_subjects(school, pathway))
        for pathway in Pathway.objects.filter(id__in=(ranking_pathway_ids | target_pathway_ids)).prefetch_related('tracks')
    }
    pathway_subject_ids_by_id = {
        pathway_id: {subject.id for subject in subjects}
        for pathway_id, subjects in pathway_subjects_by_id.items()
    }
    all_subjects_by_id = {
        subject.id: subject
        for subject in Subject.objects.filter(school=school).exclude(name__icontains="test")
    }

    # PRE-FETCH: Get all class teachers for the school to avoid N+1 in student loop
    class_teachers = TeacherProfile.objects.filter(is_class_teacher=True, school=school).select_related('assigned_stream')
    class_teacher_map = {ct.assigned_stream_id: ct for ct in class_teachers}

    for student in students:
        # Drawing Header
        y = height - 0.5 * inch
        if branding and branding.logo:
            try:
                c.drawImage(branding.logo.path, 0.75 * inch, y - 0.7 * inch, width=0.9 * inch, preserveAspectRatio=True, mask='auto')
            except (IOError, OSError) as e:
                logger.warning("Failed to draw school logo in PDF: %s", e)

        display_name = (branding.report_card_name or school.name).upper() if branding else school.name.upper()
        c.setFont("Helvetica-Bold", 20)
        c.setFillColor(INDIGO)
        c.drawCentredString(width/2, y, display_name)
        y -= 0.25 * inch
        c.setFont("Helvetica", 10)
        c.setFillColor(SLATE_500)
        c.drawCentredString(width/2, y, school.address or "Official Student Progress Report")
        y -= 0.15 * inch
        if school.motto:
            c.setFont("Helvetica-Oblique", 9)
            c.setFillColor(SLATE_500)
            c.drawCentredString(width/2, y, f"Motto: {school.motto}")
            y -= 0.15 * inch
        else:
            y -= 0.15 * inch

        c.setStrokeColor(SKY)
        c.setLineWidth(2)
        c.line(0.75 * inch, y, width - 0.75 * inch, y)
        y -= 0.3 * inch

        c.setFont("Helvetica-Bold", 14)
        c.setFillColor(SLATE_900)
        title_text = f"REPORT FORM: {assessment_names.upper()}"
        if len(title_text) > 60: title_text = title_text[:57] + "..."
        c.drawCentredString(width/2, y, title_text)
        y -= 0.4 * inch

        # Student Info Box
        c.setStrokeColor(INDIGO)
        c.setLineWidth(1)
        c.setFillColor(SLATE_50)
        c.roundRect(0.75 * inch, y - 0.8 * inch, width - 1.5 * inch, 0.8 * inch, 10, fill=1)
        
        # Draw Student Photo if available
        if student.photo:
            try:
                # Circular clipping path for student photo
                c.saveState()
                path = c.beginPath()
                path.circle(width - 1.25 * inch, y - 0.4 * inch, 0.3 * inch)
                c.clipPath(path, stroke=0)
                c.drawImage(student.photo.path, width - 1.55 * inch, y - 0.7 * inch, width=0.6 * inch, height=0.6 * inch, mask='auto', preserveAspectRatio=True)
                c.restoreState()
            except (IOError, OSError) as e:
                c.restoreState()
                logger.warning("Failed to draw student photo for student %s: %s", student.pk, e)

        c.setFillColor(SLATE_900)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(1 * inch, y - 0.25 * inch, f"NAME: {student.first_name} {student.last_name}".upper())
        c.drawString(4.5 * inch, y - 0.25 * inch, f"ADM NO: {student.admission_number}")
        c.drawString(1 * inch, y - 0.5 * inch, f"GENDER: {student.get_gender_display() or 'N/A'}".upper())
        c.drawString(3 * inch, y - 0.5 * inch, f"GRADE: {student.grade.name}".upper())
        c.drawString(4.5 * inch, y - 0.5 * inch, f"STREAM: {student.stream.name}".upper())
        c.drawString(6 * inch, y - 0.5 * inch, f"YEAR: {timezone.now().year}")
        y -= 1.2 * inch

        # Marks Table Header
        headers = ["SUBJECT", "SCORE", "GRADE", "COMMENT", "TEACHER"]
        cols = [0.75, 2.5, 3.5, 4.5, 6.5] # In inches
        
        c.setFillColor(INDIGO)
        c.roundRect(0.75 * inch, y - 0.05 * inch, width - 1.5 * inch, 0.25 * inch, 5, fill=1, stroke=0)
        
        c.setFont("Helvetica-Bold", 10)
        c.setFillColor(colors.white)
        for i, header in enumerate(headers):
            c.drawString(cols[i] * inch, y, header)

        y -= 0.3 * inch
        c.setFillColor(SLATE_900)

        # Marks Rows
        # Build the report subject list from grade subjects, stream assignments, and any subjects with marks.
        grade_subjects_for_student = []
        if getattr(student, 'grade', None) and getattr(student.grade, 'category', None):
            grade_subjects_for_student = subjects_by_category.get(student.grade.category_id, [])

        stream_assignments = {ass.subject_id: ass for ass in assignments_lookup.get(student.stream_id, [])}
        marked_subject_ids = student_subject_ids.get(student.id, set())

        ordered_subject_ids = []
        for subject in grade_subjects_for_student:
            if subject.id not in ordered_subject_ids:
                ordered_subject_ids.append(subject.id)
        for subject_id in stream_assignments:
            if subject_id not in ordered_subject_ids:
                ordered_subject_ids.append(subject_id)
        for subject_id in marked_subject_ids:
            if subject_id not in ordered_subject_ids:
                ordered_subject_ids.append(subject_id)

        assigned_subjects = []
        for subject_id in ordered_subject_ids:
            assignment = stream_assignments.get(subject_id)
            if assignment:
                assigned_subjects.append(assignment)
            else:
                subject = Subject.objects.filter(id=subject_id, school=school).first()
                if subject:
                    class ExtraAssignment:
                        def __init__(self, subject):
                            self.subject = subject
                            self.teacher = None
                    assigned_subjects.append(ExtraAssignment(subject))
        c.setFont("Helvetica", 9)
        total_score_acc = 0
        subject_count = 0
        row_idx = 0

        student_marks = marks_lookup.get(student.id, {})

        for assignment in assigned_subjects:
            sub = assignment.subject
            # Alternating rows
            if row_idx % 2 == 1:
                c.setFillColor(SLATE_50)
                c.rect(0.75 * inch, y - 0.08 * inch, width - 1.5 * inch, 0.25 * inch, fill=1, stroke=0)
                c.setFillColor(SLATE_900)

            weighted_score = Decimal('0')
            has_marks = False
            for aid, weight in weights.items():
                mark_score = student_marks.get(sub.id, {}).get(aid)
                if mark_score is not None:
                    weighted_score += (Decimal(str(mark_score)) * Decimal(str(weight / 100.0)))
                    has_marks = True

            teacher = f"{assignment.teacher.last_name[0]}. {assignment.teacher.first_name}" if assignment.teacher else "-"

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
            c.setFont("Helvetica-Bold", 9)
            c.drawString(cols[3] * inch, y, comment_val)
            c.drawString(cols[4] * inch, y, teacher)
            c.setFont("Helvetica", 9)
            y -= 0.25 * inch
            row_idx += 1

            if y < 2.5 * inch: # Page break logic
                add_pdf_watermark_and_footer(c, school)
                c.showPage()
                y = height - 1 * inch
                c.setFont("Helvetica", 9)

        # Performance Summary Box
        y -= 0.2 * inch
        c.setFillColor(SLATE_100)
        c.roundRect(0.75 * inch, y - 0.4 * inch, width - 1.5 * inch, 0.5 * inch, 8, fill=1, stroke=0)
        
        avg = total_score_acc / subject_count if subject_count > 0 else 0
        c.setFillColor(SLATE_900)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(1 * inch, y, f"TOTAL: {round(total_score_acc, 1)}")
        c.drawString(3 * inch, y, f"AVERAGE: {avg:.2f}%")
        
        m_grade = get_844_grade(avg) if system == '844' else get_cbc_grade(avg)[0]
        c.setFillColor(EMERALD)
        c.drawString(5 * inch, y, f"MEAN GRADE: {m_grade}")
        
        y -= 0.6 * inch

        # --- PERFORMANCE GRAPH (TRENDS) ---
        historical_marks = Mark.objects.filter(student=student, school=school).exclude(score=-1).values('assessment__name', 'assessment__created_at').annotate(avg_score=Avg(models.F('score') * 100 / models.F('max_score'))).order_by('assessment__created_at')
        
        if historical_marks.exists():
            c.setFont("Helvetica-Bold", 7)
            c.setFillColor(SLATE_500)
            c.drawString(0.75 * inch, y + 0.1 * inch, "ACADEMIC PERFORMANCE TRENDS (%)")

            graph_values = [max(0, min(100, float(m['avg_score']))) for m in historical_marks]
            graph_labels = [m['assessment__name'][:10] for m in historical_marks]
            graph_width = width - 2.5 * inch
            graph_height = 0.7 * inch
            graph_x = 0.75 * inch
            graph_y = y - 0.8 * inch
            point_radius = 2

            c.setStrokeColor(SLATE_500)
            c.setLineWidth(0.5)
            c.line(graph_x, graph_y, graph_x, graph_y + graph_height)
            c.line(graph_x, graph_y, graph_x + graph_width, graph_y)

            if len(graph_values) > 1:
                x_step = graph_width / (len(graph_values) - 1)
            else:
                x_step = graph_width

            points = []
            for idx, value in enumerate(graph_values):
                px = graph_x + x_step * idx
                py = graph_y + (graph_height * (value / 100))
                points.append((px, py))

            c.setStrokeColor(SKY)
            c.setLineWidth(1.5)
            for start, end in zip(points, points[1:]):
                c.line(start[0], start[1], end[0], end[1])

            c.setFillColor(SKY)
            for px, py in points:
                c.circle(px, py, point_radius, stroke=0, fill=1)

            c.setFont("Helvetica", 6)
            for idx, label in enumerate(graph_labels):
                px = graph_x + x_step * idx
                c.drawCentredString(px, graph_y - 0.12 * inch, label)

            y -= 1.0 * inch

        # Dynamic Remarks based on performance
        ct_remarks = ""
        ht_remarks = ""
        
        if system == '844':
            if avg >= 80: 
                ct_remarks, ht_remarks = "Exceptional results. A brilliant performance.", "Excellent work. You have set a high standard."
            elif avg >= 70:
                ct_remarks, ht_remarks = "Very strong academic performance. Keep it up.", "Good work. Maintain this momentum."
            elif avg >= 60:
                ct_remarks, ht_remarks = "Good performance, though there is room for growth.", "Steady progress. Aim higher next term."
            elif avg >= 50:
                ct_remarks, ht_remarks = "Average performance. More effort is needed.", "Fair results. Consistent study is required."
            else:
                ct_remarks, ht_remarks = "Results are below expectations. Intensive revision is needed.", "Poor performance. Please seek academic guidance."
        else: # CBC
            if avg >= 80:
                ct_remarks, ht_remarks = "Exceeding expectations in all learning areas.", "Outstanding potential. Keep exploring your talents."
            elif avg >= 60:
                ct_remarks, ht_remarks = "Meeting expectations consistently. Well done.", "Good progress. Stay focused on your goals."
            elif avg >= 40:
                ct_remarks, ht_remarks = "Approaching expectations. More practice is advised.", "Fair results. Work harder to meet all targets."
            else:
                ct_remarks, ht_remarks = "Below expectations. Significant support is needed.", "Performance is worrying. Parental intervention required."

        # --- ENSURE ENOUGH SPACE FOR REMARKS ---
        if y < 3.5 * inch:
            add_pdf_watermark_and_footer(c, school)
            c.showPage()
            y = height - 1.5 * inch
            c.setFont("Helvetica", 9)

        # Remarks Sections
        class_teacher = class_teacher_map.get(student.stream_id)
        head_label = (branding.get_head_designation_display() if branding else "Headteacher").upper()
        h_name = branding.head_name if branding and branding.head_name else ""   # blank if not set

        for label_type in ["CLASS TEACHER", head_label]:
            label = f"{label_type}'S REMARKS"
            c.setFillColor(INDIGO)
            c.roundRect(0.75 * inch, y + 0.1 * inch, 2.2 * inch, 0.2 * inch, 4, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 8)
            c.drawString(0.85 * inch, y + 0.15 * inch, label)
            
            c.setFillColor(SLATE_900)
            c.setFont("Helvetica-Bold", 10)
            remark_text = ht_remarks if label_type == head_label else ct_remarks
            c.drawString(3 * inch, y + 0.15 * inch, remark_text)
            
            y -= 0.4 * inch
            
            # Name and Designation
            c.setFont("Helvetica-Bold", 8)
            c.setFillColor(SLATE_900)
            if "CLASS" in label_type:
                if class_teacher and class_teacher.first_name and class_teacher.last_name:
                    name_text = f"Teacher: {class_teacher.first_name} {class_teacher.last_name}"
                else:
                    name_text = "Teacher: ____________________"
                sig_img = class_teacher.signature if class_teacher else None
            else:
                h_designation = branding.get_head_designation_display() if branding else "Headteacher"
                if h_name:
                    name_text = f"{h_designation}: {h_name}"
                else:
                    name_text = f"{h_designation}: ____________________"
                sig_img = branding.head_signature if branding else None
            
            c.drawString(3 * inch, y + 0.2 * inch, name_text)
            
            # Draw actual signatures if available
            sig_drawn = False
            if sig_img:
                try:
                    if os.path.exists(sig_img.path):
                        c.drawImage(sig_img.path, 3 * inch, y - 0.25 * inch, height=0.45 * inch, preserveAspectRatio=True, mask='auto')
                        sig_drawn = True
                except (IOError, OSError) as e:
                    logger.warning("Failed to draw signature image in PDF: %s", e)
            
            if not sig_drawn:
                c.setFont("Helvetica-Oblique", 7)
                c.setFillColor(SLATE_500)
                c.drawString(3 * inch, y - 0.1 * inch, "Signature: ...........................................")
            
            y -= 0.6 * inch
            
            # Safety check after each block
            if y < 1.5 * inch:
                add_pdf_watermark_and_footer(c, school)
                c.showPage()
                y = height - 1.5 * inch
                c.setFont("Helvetica", 9)

        # Stamp Placement (Offset to avoid text)
        if branding and branding.school_stamp:
            try:
                c.drawImage(branding.school_stamp.path, width - 2.5 * inch, y + 0.4 * inch, width=1.4 * inch, height=1.4 * inch, mask='auto', preserveAspectRatio=True)
            except (IOError, OSError) as e:
                logger.warning("Failed to draw school stamp in PDF: %s", e)

        # Official Disclaimer Note
        c.setFont("Helvetica-BoldOblique", 7)
        c.setFillColor(SLATE_500)
        c.drawCentredString(width/2, 0.7 * inch, "This report has been issued without erasure, alteration and is only valid with official school stamp.")

        add_pdf_watermark_and_footer(c, school)
        c.showPage()
    c.save()
    return response
@login_required
def generate_reports_html(request):
    school = request.user.school
    selected_assessment_ids = request.GET.getlist('assessment_id')
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    student_id = request.GET.get('student_id')
    pathway_id = request.GET.get('pathway_id')
    system = request.GET.get('system', 'CBC')
    is_sample = request.GET.get('is_sample') == 'true'

    if not selected_assessment_ids:
        return HttpResponse("At least one Assessment ID required")

    branding = SchoolBranding.objects.filter(school=school).first()
    closing_date = request.GET.get('closing_date', '')
    opening_date = request.GET.get('opening_date', '')
    include_fee_balances = request.GET.get('include_fee_balances') == 'on'
    selected_fee_id = request.GET.get('outstanding_fee_id', 'all')
    
    # 1. Base Query for Students
    all_students = Student.objects.filter(school=school)
    if is_sample:
        # For sample, we only need one student. If none exist, we'll try to find any student in the school.
        target_students = all_students.filter(is_alumni=False)[:1]
        if not target_students.exists():
            target_students = all_students[:1]
        
        # If still no students, we'll use a mock list
        if not target_students.exists():
            class MockObj:
                def __init__(self, **kwargs):
                    self.__dict__.update(kwargs)
            
            # Try to get a real grade/stream if possible to avoid DB errors later
            real_stream = StreamDefinition.objects.filter(school=school).first()
            real_grade = GradeDefinition.objects.filter(school=school).first()
            
            target_students = [MockObj(
                id=0,
                first_name="Sample",
                last_name="Learner",
                admission_number="ABC-123",
                grade=real_grade or MockObj(name="Sample Grade"),
                stream=real_stream or MockObj(name="Sample Stream"),
                stream_id=real_stream.id if real_stream else 0,
                photo=None
            )]
    elif student_id:
        target_students = all_students.filter(id=student_id)
    elif stream_id:
        target_students = all_students.filter(stream_id=stream_id)
    elif grade_id:
        target_students = all_students.filter(grade_id=grade_id)
    else:
        target_students = all_students

    selected_grade = None
    selected_pathway = None
    if grade_id:
        selected_grade = GradeDefinition.objects.filter(id=grade_id, school=school).first()
    if selected_grade and selected_grade.requires_pathway and pathway_id and pathway_id != 'all':
        selected_pathway = Pathway.objects.filter(
            id=pathway_id,
            schoolenabledpathway__school=school,
            schoolenabledpathway__enabled=True
        ).first()
        if selected_pathway:
            try:
                target_students = target_students.filter(pathway=selected_pathway)
            except AttributeError:
                target_students = [
                    student for student in target_students
                    if getattr(student, 'pathway_id', None) == selected_pathway.id
                ]

    # Ensure we operate on a concrete list of student instances here
    # so later ORM filters don't embed a sliced QuerySet (which can
    # generate subqueries with LIMIT that older MariaDB versions reject).
    try:
        target_students = list(target_students)
    except TypeError:
        # target_students is already a concrete list
        pass

    # 2. Get weights as direct percentage contributions.
    weights, valid_assessment_ids = parse_assessment_weights(request, selected_assessment_ids)
    total_weight = sum(weights.values())
    if not weights:
        return HttpResponse("No valid assessment weights provided.", status=400)
    if total_weight > 100.0:
        return HttpResponse("Total selected assessment weights cannot exceed 100%.", status=400)

    # 3. Pre-fetch Data to avoid N+1 queries
    ranking_students = all_students.filter(grade_id=grade_id) if grade_id else all_students
    if selected_pathway:
        ranking_students = ranking_students.filter(pathway=selected_pathway)
    all_marks_raw = Mark.objects.filter(
        student__in=ranking_students,
        assessment_id__in=weights.keys()
    ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score')

    marks_lookup = {}
    student_subject_ids = {}
    for m in all_marks_raw:
        sid = m['student_id']
        sub_id = m['subject_id']
        aid = m['assessment_id']
        if sid not in marks_lookup: marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id][aid] = normalize_score(m['score'], m['max_score'])
        if sub_id:
            if sid not in student_subject_ids:
                student_subject_ids[sid] = set()
            student_subject_ids[sid].add(sub_id)

    stream_ids = ranking_students.values_list('stream_id', flat=True).distinct()
    all_assignments = SubjectAssignment.objects.filter(
        stream_id__in=stream_ids
    ).select_related('subject', 'teacher')
    
    assignments_lookup = {}
    for sa in all_assignments:
        if sa.stream_id not in assignments_lookup: assignments_lookup[sa.stream_id] = []
        assignments_lookup[sa.stream_id].append(sa)

    # 3b. Pre-fetch subjects configured for each student's grade category
    grade_category_ids = {
        s.grade.category_id for s in target_students
        if hasattr(s, 'grade') and s.grade and getattr(s.grade, 'category_id', None)
    }
    grade_subjects = Subject.objects.filter(
        school=school,
        grade_categories__id__in=grade_category_ids
    ).distinct().prefetch_related('grade_categories') if grade_category_ids else []
    subjects_by_category = {}
    for sub in grade_subjects:
        for category in sub.grade_categories.all():
            if category.id in grade_category_ids:
                subjects_by_category.setdefault(category.id, []).append(sub)

    ranking_pathway_ids = {
        pid for pid in ranking_students.values_list('pathway_id', flat=True)
        if pid
    }
    target_pathway_ids = {
        getattr(s, 'pathway_id', None) for s in target_students
        if getattr(s, 'pathway_id', None)
    }
    pathway_subjects_by_id = {
        pathway.id: list(get_pathway_enabled_subjects(school, pathway))
        for pathway in Pathway.objects.filter(id__in=(ranking_pathway_ids | target_pathway_ids)).prefetch_related('tracks')
    }
    pathway_subject_ids_by_id = {
        pathway_id: {subject.id for subject in subjects}
        for pathway_id, subjects in pathway_subjects_by_id.items()
    }
    all_subjects_by_id = {
        subject.id: subject
        for subject in Subject.objects.filter(school=school).exclude(name__icontains="test")
    }

    # 4. Previous assessment history for trend bars
    selected_assessment_ints = [int(aid) for aid in selected_assessment_ids if aid]
    history_assessments = list(Assessment.objects.filter(
        school=school
    ).exclude(id__in=selected_assessment_ints)
     .order_by('-created_at', '-id')[:5])
    history_assessments.reverse()

    history_marks_lookup = {}
    if history_assessments:
        history_marks = Mark.objects.filter(
            student__in=target_students,
            assessment__in=history_assessments
        ).values('student_id', 'assessment_id', 'score')
        for hm in history_marks:
            sid = hm['student_id']
            aid = hm['assessment_id']
            history_marks_lookup.setdefault(sid, {}).setdefault(aid, []).append(hm['score'])

    # 5. Pre-calculate Subject Rankings for the Grade/School
    # We need to know the rank of EVERY student in EVERY subject to display on the report.
    # subject_ranks[subject_id][student_id] = rank
    subject_ranks = {}
    subjects = list(all_subjects_by_id.values())
    for sub in subjects:
        student_scores = []
        for s in ranking_students:
            if getattr(getattr(s, 'grade', None), 'requires_pathway', False):
                pathway_subject_ids = pathway_subject_ids_by_id.get(s.pathway_id, set())
                if sub.id not in pathway_subject_ids:
                    continue
            weighted_score = Decimal('0')
            has_any = False
            for aid, w in weights.items():
                score = marks_lookup.get(s.id, {}).get(sub.id, {}).get(aid)
                if score is not None and score >= 0:
                    weighted_score += (Decimal(str(score)) * Decimal(str(w / 100.0)))
                    has_any = True
            if has_any:
                student_scores.append({'id': s.id, 'score': weighted_score})
        
        # Sort and assign ranks
        student_scores.sort(key=lambda x: x['score'], reverse=True)
        subject_ranks[sub.id] = {}
        total_sub = len(student_scores)
        for rank, item in enumerate(student_scores, 1):
            subject_ranks[sub.id][item['id']] = f"{rank}/{total_sub}"

    # 5. Pre-calculate Stream and Grade Rankings
    # stream_ranks[stream_id][student_id] = rank
    # grade_ranks[student_id] = rank
    grade_ranks_data = []
    stream_ranks_data = {}
    
    for s in ranking_students:
        total_score_acc = Decimal('0')
        has_any = False
        ranking_subject_ids = None
        if getattr(getattr(s, 'grade', None), 'requires_pathway', False):
            ranking_subject_ids = pathway_subject_ids_by_id.get(s.pathway_id, set())
        
        # Get all marks for this student across all subjects and assessments
        student_marks = marks_lookup.get(s.id, {})
        for sub_id, a_marks in student_marks.items():
            if ranking_subject_ids is not None and sub_id not in ranking_subject_ids:
                continue
            for aid, score in a_marks.items():
                if score >= 0:
                    w = weights.get(aid, 0)
                    total_score_acc += (Decimal(str(score)) * Decimal(str(w / 100.0)))
                    has_any = True

        if has_any:
            entry = {'id': s.id, 'stream_id': s.stream_id, 'score': total_score_acc}
            grade_ranks_data.append(entry)
            if s.stream_id not in stream_ranks_data:
                stream_ranks_data[s.stream_id] = []
            stream_ranks_data[s.stream_id].append(entry)

    # Sort Grade
    grade_ranks_data.sort(key=lambda x: x['score'], reverse=True)
    total_grade = len(grade_ranks_data)
    grade_ranks = {item['id']: f"{rank}/{total_grade}" for rank, item in enumerate(grade_ranks_data, 1)}

    # Sort Streams
    stream_final_ranks = {}
    for st_id, entries in stream_ranks_data.items():
        entries.sort(key=lambda x: x['score'], reverse=True)
        total_st = len(entries)
        stream_final_ranks[st_id] = {item['id']: f"{rank}/{total_st}" for rank, item in enumerate(entries, 1)}

    # 6. Build Final Reports
    reports_data = []
    selected_assessments = Assessment.objects.filter(id__in=selected_assessment_ids)
    assessment_names = "Combined Exam" if len(selected_assessment_ids) > 1 else (selected_assessments[0].name if selected_assessments else "Report")
    
    # Remark options (same as before)
    remarks_844 = {
        'A': ["Exceptional results. A brilliant performance.", "Top-tier performance. Outstanding dedication.", "Superb academic prowess shown.", "Highly impressive work across all subjects.", "A stellar performance. Keep the flame burning."],
        'B': ["Very strong academic performance. Keep it up.", "Good grasp of concepts. Significant progress noted.", "Commendable results. Aim for the top.", "Consistent effort leading to solid marks.", "Vibrant academic potential being realized."],
        'C': ["Good performance, though there is room for growth.", "A steady effort. Aim for more consistency.", "Fairly good results. Push harder in weak areas.", "Satisfactory performance with potential for more.", "Decent work. Focus on improvement next term."],
        'D': ["Average performance. More effort is needed.", "Fair results. Consistent study is required.", "Strive for better grades through hard work.", "Potential is there, but application is lacking.", "Marginal improvement noted. More study required."],
        'E': ["Results are below expectations. Intensive revision is needed.", "Poor performance. Please seek academic guidance.", "Urgent intervention required. Academic focus is low.", "Struggling in core areas. Extra tuition recommended.", "Weak foundation. More time should be spent on studies."]
    }
    remarks_cbc = {
        'EE': ["Exceeding expectations in all learning areas.", "Displaying exceptional competency levels.", "An outstanding learner with creative insights.", "Consistently demonstrates advanced skills.", "Brilliant application of learned concepts."],
        'ME': ["Meeting expectations consistently. Well done.", "A solid understanding of core competencies.", "Good progress in most learning areas.", "Demonstrating required skills effectively.", "On the right track. Maintain the focus."],
        'AE': ["Approaching expectations. More practice is advised.", "Needs more support in specific learning areas.", "Working towards meeting the targets.", "Developing skills at a steady pace.", "Requires consistent guidance to excel."],
        'BE': ["Below expectations. Significant support is needed.", "Intensive remedial work is required.", "Lacking in basic competency levels.", "Parental support needed for academic growth.", "Struggling to meet basic expectations."]
    }
    swahili_remarks = {
        'EE': "Ametimiza na kupita malengo ya somo hili vyema.", 'ME': "Anatimiza malengo ya somo hili vizuri.", 'AE': "Anakaribia kutimiza malengo. Bidii inahitajika.", 'BE': "Bado hajafikia malengo. Msaada zaidi unahitajika.",
        'A': "Matokeo bora sana. Endelea hivi hivi.", 'B': "Kazi nzuri. Una uwezo wa kufanya vyema zaidi.", 'C': "Jaribio zuri lakini unaweza kuboresha matokeo yako.", 'D': "Matokeo ya wastani. Tia bidii zaidi muhula ujao.", 'E': "Matokeo si ya kuridhisha. Rejelea kazi yako kwa makini."
    }

    # Pre-calculate class teacher map to avoid N+1
    class_teachers = TeacherProfile.objects.filter(is_class_teacher=True, school=school).select_related('assigned_stream')
    class_teacher_map = {ct.assigned_stream_id: ct for ct in class_teachers}

    fee_balance_lookup = {}
    selected_fee_label = ""
    if include_fee_balances:
        selected_fee_structure = None
        target_student_ids = [
            student.id for student in target_students
            if getattr(student, 'id', None)
        ]
        fee_filter = Q(school=school, student_id__in=target_student_ids)
        if selected_fee_id and selected_fee_id != 'all' and selected_fee_id.isdigit():
            selected_fee_structure = FeeStructure.objects.filter(id=selected_fee_id, school=school).select_related('category', 'grade').first()
            if selected_fee_structure:
                fee_filter &= Q(fee_structure=selected_fee_structure)

        selected_fee_label = str(selected_fee_structure) if selected_fee_structure else "All enabled fees"
        if target_student_ids:
            student_fees = StudentFee.objects.filter(fee_filter).select_related('fee_structure__category')
            for student_fee in student_fees:
                balance = student_fee.balance
                if balance > 0:
                    fee_balance_lookup[student_fee.student_id] = fee_balance_lookup.get(student_fee.student_id, Decimal('0')) + balance

    for student in target_students:
        student_pathway = getattr(student, 'pathway', None)
        report = {
            'student': student, 'marks': [], 'total_score': 0, 'subject_count': 0,
            'grade_rank': grade_ranks.get(student.id, "-"),
            'stream_rank': stream_final_ranks.get(student.stream_id, {}).get(student.id, "-"),
            'closing_date': closing_date,
            'opening_date': opening_date,
            'pathway': student_pathway,
            'include_fee_balances': include_fee_balances,
            'fee_balance': fee_balance_lookup.get(student.id, Decimal('0')),
            'fee_balance_label': selected_fee_label
        }

        # Marks Rows
        # Build the report subject list from grade subjects, stream assignments, and any subjects with marks.
        grade_subjects_for_student = []
        senior_pathway_subjects = []
        is_senior_pathway_grade = getattr(getattr(student, 'grade', None), 'requires_pathway', False)
        if is_senior_pathway_grade:
            senior_pathway_subjects = pathway_subjects_by_id.get(student.pathway_id, [])
        elif getattr(student, 'grade', None) and getattr(student.grade, 'category', None):
            grade_subjects_for_student = subjects_by_category.get(student.grade.category_id, [])

        stream_assignments = {ass.subject_id: ass for ass in assignments_lookup.get(student.stream_id, [])}
        marked_subject_ids = student_subject_ids.get(student.id, set())

        ordered_subject_ids = []
        for subject in senior_pathway_subjects or grade_subjects_for_student:
            if subject.id not in ordered_subject_ids:
                ordered_subject_ids.append(subject.id)
        if not is_senior_pathway_grade:
            for subject_id in stream_assignments:
                if subject_id not in ordered_subject_ids:
                    ordered_subject_ids.append(subject_id)
            for subject_id in marked_subject_ids:
                if subject_id not in ordered_subject_ids:
                    ordered_subject_ids.append(subject_id)

        assigned_subjects = []
        for subject_id in ordered_subject_ids:
            assignment = stream_assignments.get(subject_id)
            if assignment:
                assigned_subjects.append(assignment)
            else:
                subject = all_subjects_by_id.get(subject_id)
                if subject:
                    class ExtraAssignment:
                        def __init__(self, subject):
                            self.subject = subject
                            self.teacher = None
                    assigned_subjects.append(ExtraAssignment(subject))
        
        if is_sample and not assigned_subjects:
            # Fallback for sample: find any subjects in school or create mock ones
            sample_subjects = list(Subject.objects.filter(school=school)[:8])
            if not sample_subjects:
                class MockS:
                    def __init__(self, id, name):
                        self.id = id
                        self.name = name
                sample_subjects = [
                    MockS(1, "Mathematics"),
                    MockS(2, "English"),
                    MockS(3, "Kiswahili"),
                    MockS(4, "Science")
                ]
            
            sample_teacher = TeacherProfile.objects.filter(school=school).first()
            class MockAss:
                def __init__(self, s, t): self.subject = s; self.teacher = t
            assigned_subjects = [MockAss(s, sample_teacher) for s in sample_subjects]

        for ass in assigned_subjects:
            sub = ass.subject
            weighted_score = Decimal('0')
            has_marks = False
            is_cancelled = False
            
            for aid, weight in weights.items():
                score = marks_lookup.get(student.id, {}).get(sub.id, {}).get(aid)
                if score is not None:
                    if score == -1: is_cancelled = True
                    else:
                        weighted_score += (Decimal(str(score)) * Decimal(str(weight / 100.0)))
                        has_marks = True
            
            if is_sample and not has_marks and not is_cancelled:
                # Random sample scores for the preview (60-95 range for good looks)
                sample_val = random.randint(60, 95)
                weighted_score = Decimal(str(sample_val))
                has_marks = True
            
            rank_val = subject_ranks.get(sub.id, {}).get(student.id, "-")
            
            if is_cancelled:
                score_display, grade_val, comment_val = "Y", "Y", "Mark Cancelled"
            elif has_marks:
                score_val = round(weighted_score, 1)
                report['total_score'] += weighted_score
                report['subject_count'] += 1
                score_display = str(score_val)
                
                if system == 'CBC':
                    g_code, g_desc = get_cbc_grade(weighted_score)
                    grade_val = g_code
                    cbc_key = g_code[:2] if g_code else g_code
                    comment_choices = remarks_cbc.get(g_code) or remarks_cbc.get(cbc_key, [g_desc])
                    swahili_comment = swahili_remarks.get(g_code, swahili_remarks.get(cbc_key))
                    if "kiswahili" in sub.name.lower():
                        comment_val = swahili_comment if swahili_comment else random.choice(comment_choices)
                    else:
                        comment_val = random.choice(comment_choices)
                else:
                    grade_val = get_844_grade(weighted_score)
                    rem_key = grade_val[0] if grade_val != 'E' else 'E'
                    comment_val = swahili_remarks.get(grade_val, random.choice(remarks_844.get(rem_key, ["Satisfactory"]))) if "kiswahili" in sub.name.lower() else random.choice(remarks_844.get(rem_key, ["Satisfactory"]))
            else:
                score_display, grade_val, comment_val = "X", "X", "No Mark"

            report['marks'].append({
                'subject': sub, 'score': score_display, 'grade': grade_val,
                'comment': comment_val, 'teacher': ass.teacher, 'rank': rank_val
            })
            
        avg = report['total_score'] / report['subject_count'] if report['subject_count'] > 0 else 0
        report['avg'] = avg

        report['trend_stats'] = []
        if history_assessments:
            for assessment in history_assessments:
                past_scores = history_marks_lookup.get(student.id, {}).get(assessment.id, [])
                if past_scores:
                    valid_scores = [float(s) for s in past_scores if s is not None and s >= 0]
                    if valid_scores:
                        report['trend_stats'].append({
                            'label': assessment.name,
                            'value': round(sum(valid_scores) / len(valid_scores), 1)
                        })

        if report['avg'] > 0:
            report['trend_stats'].append({
                'label': 'Current',
                'value': round(float(report['avg']), 1)
            })

        if is_sample and not report['trend_stats'] and report['avg'] > 0:
            report['trend_stats'] = [
                {'label': 'P1', 'value': round(max(0, float(report['avg']) - random.uniform(10.0, 16.0)), 1)},
                {'label': 'P2', 'value': round(max(0, float(report['avg']) - random.uniform(6.0, 10.0)), 1)},
                {'label': 'P3', 'value': round(max(0, float(report['avg']) - random.uniform(3.0, 6.0)), 1)},
                {'label': 'Current', 'value': round(float(report['avg']), 1)}
            ]

        if system == '844':
            m_grade = get_844_grade(avg)
            report['mean_grade'] = m_grade
            rem_key = m_grade[0] if m_grade != 'E' else 'E'
            report['ct_remarks'] = random.choice(remarks_844.get(rem_key, ["Good effort."]))
            report['ht_remarks'] = random.choice(remarks_844.get(rem_key, ["Keep pushing."]))
        else:
            g_code, _ = get_cbc_grade(avg)
            cbc_key = g_code[:2] if g_code else g_code
            report['mean_grade'] = g_code
            report['ct_remarks'] = random.choice(remarks_cbc.get(g_code) or remarks_cbc.get(cbc_key, ["Meeting expectations."]))
            report['ht_remarks'] = random.choice(remarks_cbc.get(g_code) or remarks_cbc.get(cbc_key, ["Well done."]))
            
        report['class_teacher'] = class_teacher_map.get(student.stream_id)
        reports_data.append(report)

    return render(request, 'portal/reports/report_card_print.html', {
        'reports': reports_data, 'school': school, 'branding': branding,
        'assessment_names': assessment_names, 'system': system
    })

@login_required
def preview_report_pdf(request):
    """
    Redirects to the new high-fidelity HTML report view with sample parameters
    to provide a live preview that matches the JS generation flow.
    """
    school = request.user.school
    assessment = Assessment.objects.filter(school=school).order_by('-created_at').first()

    # Try to find a grade that actually has students first
    grade = None
    student_with_grade = Student.objects.filter(school=school, is_alumni=False).exclude(grade=None).first()
    if student_with_grade:
        grade = student_with_grade.grade

    if not grade:
        grade = GradeDefinition.objects.filter(school=school).first()

    if not assessment or not grade:
        return HttpResponse("Please ensure you have at least one assessment and one grade with students created to view preview.")

    # Build the URL for generate_reports_html with sample data
    preview_url = reverse('portal:generate_reports_html')
    is_sample = request.GET.get('is_sample', 'false')
    query_params = f"?assessment_id={assessment.id}&grade_id={grade.id}&system=CBC&is_sample={is_sample}"

    return redirect(preview_url + query_params)
from decimal import Decimal, InvalidOperation

@login_required
def broadsheet_view(request):
    try:
        school = request.user.school
        grade_id = request.GET.get('grade_id')
        stream_id = request.GET.get('stream_id')
        pathway_id = request.GET.get('pathway_id')
        assessment_id = request.GET.get('assessment_id')
        sort_by = request.GET.get('sort', 'name')
        is_json = request.GET.get('format') == 'json'

        grades = GradeDefinition.objects.filter(school=school)
        assessments = Assessment.objects.filter(school=school).distinct().order_by('-created_at')
        enabled_pathway_queryset = Pathway.objects.filter(
            schoolenabledpathway__school=school,
            schoolenabledpathway__enabled=True
        ).distinct().order_by('name')

        def serialize_unique_pathways(pathways):
            seen = set()
            data = []
            for pathway in pathways:
                key = (pathway.name or '').strip().lower() or str(pathway.id)
                if key in seen:
                    continue
                seen.add(key)
                data.append({'id': pathway.id, 'name': pathway.name})
            return data
        

        # Get streams and pathways for the selected grade to populate the dropdowns
        available_streams = []
        available_pathways = Pathway.objects.none()
        if grade_id:
            available_streams = StreamDefinition.objects.filter(grade_id=grade_id, school=school)
            # If this grade requires pathways (senior secondary) provide configured pathways for the school
            try:
                gobj = GradeDefinition.objects.get(id=grade_id, school=school)
                if gobj.requires_pathway:
                    available_pathways = enabled_pathway_queryset
            except GradeDefinition.DoesNotExist:
                available_pathways = Pathway.objects.none()

        if is_json and request.GET.get('type') == 'metadata':
            return JsonResponse({
                'grades': [{'id': g.id, 'name': g.name, 'requires_pathway': g.requires_pathway} for g in grades],
                'assessments': [{'id': a.id, 'name': a.name} for a in assessments],  # already distinct now
                'streams': [{'id': s.id, 'name': s.name} for s in available_streams],
                'pathways': serialize_unique_pathways(available_pathways)
            })

        data = []
        subjects = []
        selected_grade_name = ""
        selected_stream_name = "All Streams"
        selected_pathway_name = "All Pathways"
        selected_assessment_name = ""

        if grade_id and assessment_id:
            grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
            selected_grade_name = grade.name
            assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
            selected_assessment_name = assessment.name

            students = Student.objects.filter(grade=grade, school=school, is_alumni=False)
            if stream_id:
                stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
                students = students.filter(stream=stream)
                selected_stream_name = stream.name

            # If this grade requires pathways, handle pathway filtering or 'all' grouping
            grade_requires_pathway = grade.requires_pathway
            if grade_requires_pathway:
                enabled_pathways = list(enabled_pathway_queryset)

                if pathway_id and pathway_id != 'all':
                    try:
                        pathway = enabled_pathway_queryset.get(id=pathway_id)
                        students = students.filter(pathway=pathway)
                        selected_pathway_name = pathway.name
                    except Pathway.DoesNotExist:
                        pass

            # Determine subjects list: if grade requires pathway and a specific pathway selected, use pathway subjects
            if grade.requires_pathway and pathway_id and pathway_id != 'all':
                try:
                    pathway = Pathway.objects.get(id=pathway_id)
                    subjects = pathway.subjects.filter(school=school).exclude(name__icontains="test").distinct()
                except Pathway.DoesNotExist:
                    subjects = Subject.objects.filter(school=school).exclude(name__icontains="test").distinct()
            else:
                # Filter out subjects with "test" in their name
                subject_filter = Q(school=school)
                if grade.category:
                    subject_filter &= Q(grade_categories=grade.category)
                subjects = Subject.objects.filter(subject_filter).exclude(name__icontains="test").distinct()

            # PRE-FETCH: Bulk fetch all relevant marks for this assessment and these students
            all_marks = Mark.objects.filter(
                student__in=students,
                assessment=assessment,
                subject__in=subjects
            ).values('student_id', 'subject_id', 'score', 'max_score')

            # Structure marks for O(1) lookup: {student_id: {subject_id: normalized_score}}
            marks_lookup = {}
            for m in all_marks:
                sid, sub_id = m['student_id'], m['subject_id']
                if sid not in marks_lookup: marks_lookup[sid] = {}
                marks_lookup[sid][sub_id] = normalize_score(m['score'], m['max_score'])

            for student in students:
                row = {'student': student, 'marks': [], 'total': Decimal('0'), 'avg': Decimal('0')}
                count = 0
                student_marks = marks_lookup.get(student.id, {})
                for sub in subjects:
                    score = student_marks.get(sub.id, "-")
                    row['marks'].append(score)
                    if score != "-" and score is not None:
                        try:
                            val = Decimal(str(score))
                            if val >= 0:
                                row['total'] += val
                                count += 1
                        except (ValueError, TypeError, InvalidOperation):
                            pass
                row['avg'] = row['total'] / Decimal(str(count)) if count > 0 else Decimal('0')
                data.append(row)

            # Sorting logic
            if sort_by == 'ranked':
                data = sorted(data, key=lambda x: x['avg'], reverse=True)
            elif sort_by == 'admission':
                data = sorted(data, key=lambda x: x['student'].admission_number or '')
            else: # Default: name
                data = sorted(data, key=lambda x: (x['student'].first_name or '', x['student'].last_name or ''))

            # If grade requires pathway and pathway_id == 'all', build separate tables per pathway
            pathway_tables = None
            if grade.requires_pathway and pathway_id == 'all':
                pathway_tables = []
                seen_names = set()
                for p in enabled_pathway_queryset:
                    pathway_key = (p.name or '').strip().lower() or str(p.id)
                    if pathway_key in seen_names:
                        continue
                    seen_names.add(pathway_key)
                    p_students = Student.objects.filter(grade=grade, school=school, is_alumni=False, pathway=p)
                    # fetch marks for these students for this assessment and pathway subjects
                    p_subjects = p.subjects.filter(school=school).exclude(name__icontains="test").distinct()
                    p_marks = Mark.objects.filter(student__in=p_students, assessment=assessment, subject__in=p_subjects).values('student_id', 'subject_id', 'score', 'max_score')
                    p_marks_lookup = {}
                    for m in p_marks:
                        sid, sub_id = m['student_id'], m['subject_id']
                        if sid not in p_marks_lookup: p_marks_lookup[sid] = {}
                        p_marks_lookup[sid][sub_id] = normalize_score(m['score'], m['max_score'])

                    p_rows = []
                    for student in p_students:
                        prow = {'student': student, 'marks': [], 'total': Decimal('0'), 'avg': Decimal('0')}
                        count = 0
                        student_marks = p_marks_lookup.get(student.id, {})
                        for sub in p_subjects:
                            score = student_marks.get(sub.id, "-")
                            prow['marks'].append(score)
                            if score != "-" and score is not None:
                                try:
                                    val = Decimal(str(score))
                                    if val >= 0:
                                        prow['total'] += val
                                        count += 1
                                except (ValueError, TypeError, InvalidOperation):
                                    pass
                        prow['avg'] = prow['total'] / Decimal(str(count)) if count > 0 else Decimal('0')
                        p_rows.append(prow)
                    pathway_tables.append({'pathway': p.name, 'subjects': [s.name for s in p_subjects], 'rows': p_rows})

        if is_json:
            branding = SchoolBranding.objects.filter(school=school).first()
            logo_url = branding.logo.url if branding and branding.logo else None
            
            # Pre-fetch grade scales for performance levels to avoid per-student queries
            scales = list(GradeScale.objects.filter(school=school))
            def get_level(avg):
                if avg == 0 and not data: return "N/A"
                for scale in scales:
                    if scale.min_score <= avg <= scale.max_score:
                        return scale.grade_letter
                return "Unknown"

            json_data = {
                'school_name': branding.report_card_name if branding and branding.report_card_name else school.name,
                'logo_url': logo_url,
                'grade_name': selected_grade_name,
                'stream_name': selected_stream_name,
                'pathway_name': selected_pathway_name,
                'assessment_name': selected_assessment_name,
                'subjects': [sub.name for sub in subjects],
                'students': [],
                'pathway_tables': pathway_tables
            }
            for row in data:
                # Round average to whole number for display as requested
                rounded_avg = int(round(row['avg'], 0))
                
                # Determine grading system based on grade category
                # CBE system (Rubrics: EE, ME, AE, BE) for Kindergarten, Primary, JSS
                # 8-4-4 system (A, B, C, D, E) for Senior Secondary
                category_code = grade.category.code if grade.category else ""
                cbc_system = category_code in ['KINDERGARTEN', 'LOWER_PRIMARY', 'UPPER_PRIMARY', 'JSS', 'SS_CBC']
                if cbc_system:
                    grade_val = get_cbc_grade(rounded_avg)[0]
                else:
                    grade_val = get_844_grade(rounded_avg)

                display_marks = []
                for mark in row['marks']:
                    if mark == "-" or mark is None:
                        display_marks.append("-")
                        continue
                    try:
                        mark_val = Decimal(str(mark))
                        score_int = int(round(mark_val))
                        if cbc_system:
                            subject_grade = get_cbc_grade(score_int)[0]
                        else:
                            subject_grade = get_844_grade(score_int)
                        display_marks.append(f"{score_int} {subject_grade}")
                    except (InvalidOperation, ValueError, TypeError):
                        display_marks.append(str(mark))

                json_data['students'].append({
                    'name': f"{row['student'].first_name} {row['student'].last_name}",
                    'adm': row['student'].admission_number,
                    'gender': row['student'].get_gender_display() or row['student'].gender or "N/A",
                    'marks': display_marks,
                    'total': float(row['total']),
                    'avg': rounded_avg,
                    'grade': grade_val
                })

            # Serialize pathway_tables if present (for 'All Pathways' option)
            if pathway_tables:
                serialized_tables = []
                for tbl in pathway_tables:
                    tbl_students = []
                    tbl_subjects = tbl.get('subjects', [])
                    for prow in tbl.get('rows', []):
                        rounded_avg = int(round(prow['avg'], 0)) if prow.get('avg') is not None else 0
                        category_code = grade.category.code if grade.category else ""
                        cbc_system = category_code in ['KINDERGARTEN', 'LOWER_PRIMARY', 'UPPER_PRIMARY', 'JSS', 'SS_CBC']
                        if cbc_system:
                            grade_val = get_cbc_grade(rounded_avg)[0]
                        else:
                            grade_val = get_844_grade(rounded_avg)

                        display_marks = []
                        for mark in prow.get('marks', []):
                            if mark == "-" or mark is None:
                                display_marks.append("-")
                                continue
                            try:
                                mark_val = Decimal(str(mark))
                                score_int = int(round(mark_val))
                                if cbc_system:
                                    subject_grade = get_cbc_grade(score_int)[0]
                                else:
                                    subject_grade = get_844_grade(score_int)
                                display_marks.append(f"{score_int} {subject_grade}")
                            except (InvalidOperation, ValueError, TypeError):
                                display_marks.append(str(mark))

                        student = prow['student']
                        tbl_students.append({
                            'name': f"{student.first_name} {student.last_name}",
                            'adm': student.admission_number,
                            'gender': student.get_gender_display() or student.gender or "N/A",
                            'marks': display_marks,
                            'total': float(prow['total']),
                            'avg': rounded_avg,
                            'grade': grade_val
                        })

                    serialized_tables.append({
                        'pathway': tbl.get('pathway'),
                        'subjects': tbl_subjects,
                        'students': tbl_students
                    })
                json_data['pathway_tables'] = serialized_tables

            return JsonResponse(json_data)

        return render(request, 'portal/reports/broadsheet.html', {
            'grades': grades,
            'streams': available_streams,
            'assessments': assessments,
            'subjects': subjects,
            'data': data,
            'selected_grade': grade_id,
            'selected_stream': stream_id,
            'selected_assessment': assessment_id,
            'selected_grade_name': selected_grade_name,
            'selected_stream_name': selected_stream_name,
            'selected_assessment_name': selected_assessment_name,
            'school': school
        })
    except Exception as e:
        if request.GET.get('format') == 'json':
            return JsonResponse({'error': str(e)}, status=500)
        raise e


    # ----------------------------------------------------------------------
    # 13. Blogging System Views
    # ----------------------------------------------------------------------

class BlogHomeView(ListView):
    model = BlogPost
    template_name = 'portal/blog/home.html'
    context_object_name = 'posts'

    def get_queryset(self):
        return BlogPost.objects.filter(status=BlogPost.Status.PUBLISHED)\
            .select_related('category')\
            .order_by('-created_at')[:10]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Fetch 3 latest breaking news posts
        context['breaking_news'] = BlogPost.objects.filter(
            status=BlogPost.Status.PUBLISHED, 
            is_breaking=True
        ).select_related('category')[:3]

        # Categories with at least one published post
        context['categories'] = BlogCategory.objects.annotate(
            published_count=Count('posts', filter=Q(posts__status=BlogPost.Status.PUBLISHED))
        ).filter(published_count__gt=0)
        
        # Recent posts for sidebar
        context['recent_posts'] = BlogPost.objects.filter(
            status=BlogPost.Status.PUBLISHED
        ).select_related('category').order_by('-created_at')[:5]

        return context

class BlogCategoryListView(ListView):
    model = BlogPost
    template_name = 'portal/blog/category_list.html'
    context_object_name = 'posts'
    paginate_by = 12

    def get_queryset(self):
        self.category = get_object_or_404(BlogCategory, slug=self.kwargs['slug'])
        return BlogPost.objects.filter(
            category=self.category, 
            status=BlogPost.Status.PUBLISHED
        ).select_related('category').order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['category'] = self.category
        context['recent_posts'] = BlogPost.objects.filter(
            status=BlogPost.Status.PUBLISHED
        ).select_related('category').order_by('-created_at')[:5]
        return context

class BlogPostDetailView(DetailView):
    model = BlogPost
    template_name = 'portal/blog/post_detail.html'
    context_object_name = 'post'

    def get_queryset(self):
        # Strict enforcement: only show published posts to public
        return BlogPost.objects.filter(status=BlogPost.Status.PUBLISHED).select_related('category')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['recent_posts'] = BlogPost.objects.filter(
            status=BlogPost.Status.PUBLISHED
        ).exclude(id=self.object.id).select_related('category').order_by('-created_at')[:5]
        return context

# ----------------------------------------------------------------------
# 14. Dynamic Sitemap
# ----------------------------------------------------------------------
from django.contrib.sitemaps import Sitemap
from swap.models import SwapRequest

class BlogSitemap(Sitemap):
    changefreq = "daily"
    priority = 0.8

    def items(self):
        return BlogPost.objects.filter(status=BlogPost.Status.PUBLISHED)

    def lastmod(self, obj):
        return obj.updated_at

class CategorySitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.6

    def items(self):
        return BlogCategory.objects.annotate(
            published_count=Count('posts', filter=Q(posts__status=BlogPost.Status.PUBLISHED))
        ).filter(published_count__gt=0)

class PortalSitemap(Sitemap):
    priority = 0.5
    changefreq = 'monthly'

    def items(self):
     return [
        'portal:landing', 'portal:blog_home', 'portal:about',
        'portal:support', 'portal:contact', 'portal:terms', 'portal:privacy',   # add contact
        'portal:login', 'portal:pricing', 'portal:upgrade',
        'swap:swap_index'
    ]

    def location(self, item):
        return reverse(item)

class SwapSitemap(Sitemap):
    changefreq = "hourly"
    priority = 0.9

    def items(self):
        return SwapRequest.objects.all().order_by('-created_at')

    def location(self, obj):
        return f"/swap/?req={obj.id}"

    def lastmod(self, obj):
        return obj.created_at
@login_required
def upgrade_page(request):
    if request.user.role != User.Role.ADMIN:
        return HttpResponseForbidden("Only admins can access this page.")
    
    # Get last request for pre-filling
    last_request = UpgradeRequest.objects.filter(user=request.user).first()
    
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            full_name = data.get('full_name')
            personal_email = data.get('personal_email')
            personal_phone = data.get('personal_phone')
            
            # Save to DB
            UpgradeRequest.objects.create(
                school=request.user.school,
                user=request.user,
                full_name=full_name,
                personal_email=personal_email,
                personal_phone=personal_phone,
            )
            
            # Send Email
            subject = f"Upgrade Request: {full_name} ({request.user.school.name} - {request.user.school.code})"
            message = (
                f"New upgrade request received:\n\n"
                f"Full Name: {full_name}\n"
                f"School: {request.user.school.name} ({request.user.school.code})\n"
                f"Email: {personal_email}\n"
                f"Phone: {personal_phone}\n"
            )
            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                ['collinskibowen@gmail.com'],
                fail_silently=True,
            )
            
            return JsonResponse({'status': 'success', 'message': 'Request sent! We will contact you shortly.'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

    context = {
        'last_request': last_request,
        'school': request.user.school,
    }
    return render(request, 'portal/upgrade.html', context)

@login_required
def academic_term_settings(request):
    """
    RESTRICTED: Only administrators can manage academic terms.
    Allows creating terms and setting the active term for the school.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage academic terms.")
        return redirect('portal:dashboard')

    school = request.user.school
    terms = AcademicTerm.objects.filter(school=school).order_by('-year', 'name')

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'create':
            name = request.POST.get('name')
            year = request.POST.get('year', timezone.now().year)
            try:
                year = int(year)
            except (TypeError, ValueError):
                year = timezone.now().year
            start_date = request.POST.get('start_date')
            end_date = request.POST.get('end_date')
            is_active = request.POST.get('is_active') == 'on'
            # Prevent duplicate term for same school/year (case-insensitive name)
            if AcademicTerm.objects.filter(school=school, name__iexact=(name or '').strip(), year=year).exists():
                messages.error(request, f"Academic term '{(name or '').strip()} {year}' already exists for this school.")
            else:
                AcademicTerm.objects.create(
                    school=school,
                    name=name.strip() if name else name,
                    year=year,
                    start_date=start_date if start_date else None,
                    end_date=end_date if end_date else None,
                    is_active=is_active
                )
                messages.success(request, f"Academic term '{name} {year}' created.")
            
        elif action == 'set_active':
            term_id = request.POST.get('term_id')
            term = get_object_or_404(AcademicTerm, id=term_id, school=school)
            term.is_active = True
            term.save() # save() method handles deactivating others
            messages.success(request, f"'{term.name} {term.year}' is now the active term.")

        elif action == 'delete':
            term_id = request.POST.get('term_id')
            term = get_object_or_404(AcademicTerm, id=term_id, school=school)
            term_name = f"{term.name} {term.year}"
            term.delete()
            messages.success(request, f"Term '{term_name}' deleted.")

        return redirect('portal:academic_term_settings')

    return render(request, 'portal/academic_term_settings.html', {
        'terms': terms,
        'current_year': timezone.now().year
    })
