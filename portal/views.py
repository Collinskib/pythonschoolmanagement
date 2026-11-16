import os
import random
import string
import csv
import json
import io
import uuid
import base64
import requests
import colorsys
import xlrd
import re
import openpyxl
from collections import Counter, defaultdict
from difflib import get_close_matches
from io import BytesIO
from decimal import Decimal, InvalidOperation
from datetime import timedelta, datetime, date
from PIL import Image, ImageDraw, ImageFont
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass
from openpyxl.utils import get_column_letter

from types import SimpleNamespace

from django.http import JsonResponse, HttpResponse, HttpResponseForbidden, Http404
from django.db import IntegrityError, models, transaction
from django.db.models import Q, Avg, Sum, Count, F
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib import messages
from django.core.signing import BadSignature, Signer
from django.utils import timezone
from django.utils.dateparse import parse_date

# Senior optional-compulsory subjects that should not appear on report cards.
REPORT_EXCLUDED_SUBJECTS = {'ICT Skills', 'Physical Education', 'Pastoral Studies'}
_REPORT_EXCLUDED_NORMALIZED = {n.strip().casefold() for n in REPORT_EXCLUDED_SUBJECTS}


def _is_report_excluded(subject_name):
    """Case/whitespace-insensitive check for subjects hidden from report cards."""
    return (subject_name or '').strip().casefold() in _REPORT_EXCLUDED_NORMALIZED


def _dedupe_subject_list(subjects):
    """Keep only the first subject for each (normalized) name — duplicate Subject
    rows exist when the same subject lives in grade categories and pathways."""
    seen, out = set(), []
    for s in subjects:
        key = (s.name or '').strip().casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _subject_name_groups(school):
    """{normalized subject name: [all subject ids with that name]} — used to merge
    marks that were recorded under duplicate same-named subject rows."""
    groups = {}
    for row in Subject.objects.filter(school=school).values('id', 'name'):
        groups.setdefault((row['name'] or '').strip().casefold(), []).append(row['id'])
    return groups

from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required
from .middleware import log_activity, _client_ip
from .richtext import sanitize_html
from django.views.decorators.http import require_POST, require_http_methods
from functools import wraps, partial
from django.urls import reverse_lazy, reverse
from django.core.paginator import Paginator
from django.views.generic import ListView, DetailView
from django.core.mail import EmailMessage, send_mail
from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.tokens import default_token_generator
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.template.loader import render_to_string
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

def _compress_image_for_ocr(image_file):
    """Resize/compress an image so it fits under the OCR.space free 1MB limit."""
    image_file.seek(0)
    try:
        img = Image.open(image_file)
    except Exception:
        image_file.seek(0)
        return image_file.read()

    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    max_size = 1024 * 1024  # 1 MB
    quality = 85
    width, height = img.size

    for _ in range(12):
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=quality)
        if buffer.tell() <= max_size:
            buffer.seek(0)
            return buffer
        if quality > 35:
            quality -= 10
        else:
            width = int(width * 0.75)
            height = int(height * 0.75)
            img = img.resize((width, height), Image.Resampling.LANCZOS)

    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=30)
    buffer.seek(0)
    return buffer


def _call_ocr_space(image_bytes, filename="register.jpg"):
    """Send an image to OCR.space and return the extracted text."""
    api_key = os.environ.get("ocr_key", "").strip()
    if not api_key:
        raise ValueError("OCR API key is not configured in the environment.")

    url = "https://api.ocr.space/parse/image"
    payload = {"apikey": api_key, "language": "eng", "isOverlayRequired": False, "OCREngine": "3"}

    if isinstance(image_bytes, bytes):
        image_bytes = BytesIO(image_bytes)
    image_bytes.seek(0)

    response = requests.post(url, files={filename: image_bytes}, data=payload, timeout=60)
    response.raise_for_status()
    data = response.json()

    if data.get("IsErroredOnProcessing"):
        error = data.get("ErrorMessage") or ["OCR processing error"]
        raise ValueError(error[0] if isinstance(error, list) else str(error))

    texts = [r.get("ParsedText", "") for r in data.get("ParsedResults", [])]
    return "\n".join(texts)


def _parse_register_line(line, school):
    """Parse a single line of OCR text into student fields."""
    if not line or not line.strip():
        return None

    # Normalize table characters and noise
    clean = line.strip()
    clean = clean.replace('|', ' ')
    clean = clean.replace(':', ' ')
    clean = clean.replace(',', ' ')
    clean = clean.replace('||', ' ')
    clean = re.sub(
        r'\b(?:XX?X?|00?0?|MTH/S|MON|TUE|WED|THU|FRI|Y\sM|'
        r'WEEK|TERM|FROM|TO|NAME|ADMISSION\sNUMBER|DATE\sOF\sBIRTH|'
        r'AGE|M\sT\sW\sT\sF|MTWTF)\b',
        ' ', clean, flags=re.IGNORECASE
    )
    # Keep word chars and apostrophes only
    clean = re.sub(r"[^\w\s']", ' ', clean)
    clean = re.sub(r"\s+", ' ', clean).strip()
    if not clean:
        return None

    tokens = clean.split()
    if not tokens:
        return None

    # Find the longest contiguous sequence of name-like tokens (2+ words)
    best = []
    current = []
    for token in tokens:
        token = token.strip("'")
        if not token:
            continue
        if re.match(r"^[A-Za-z][A-Za-z'/-]*[A-Za-z]$|^[A-Za-z]$", token) and token.lower() not in ('m', 'male', 'f', 'female', 'boy', 'girl'):
            current.append(token)
        else:
            if len(current) > len(best):
                best = current
            current = []
    if len(current) > len(best):
        best = current

    if len(best) < 2:
        return None

    # Detect gender and admission number from original tokens
    gender = None
    admission = ""
    for token in tokens:
        low = token.lower()
        if low in ("m", "male", "boy"):
            gender = "M"
            continue
        if low in ("f", "female", "girl"):
            gender = "F"
            continue
        if re.search(r"\d", token):
            if not admission:
                # Ignore single-digit row numbers and common false numbers
                if len(token) > 1:
                    admission = token

    first_name = best[0]
    last_name = " ".join(best[1:])

    if not admission:
        prefix = f"REG-{school.id}"
        for _ in range(10):
            candidate = f"{prefix}-{uuid.uuid4().hex[:8].upper()}"
            if not Student.objects.filter(school=school, admission_number=candidate).exists():
                admission = candidate
                break
        if not admission:
            admission = f"{prefix}-{uuid.uuid4().hex[:12].upper()}"

    return {
        "first_name": first_name,
        "last_name": last_name,
        "gender": gender,
        "admission_number": admission,
    }


def _extract_candidates(text, school):
    """Parse OCR text into a list of student candidate dicts without saving."""
    candidates = []
    errors = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        parsed = _parse_register_line(line, school)
        if not parsed:
            errors.append(f"Could not parse: {raw_line[:80]}")
            continue

        parsed["raw_line"] = raw_line
        candidates.append(parsed)

    return candidates, errors


def _save_ocr_candidates(candidates, school, grade, stream, pathway):
    """Create Student records from a list of parsed candidates."""
    students = []
    errors = []
    seen_adm = set()

    for c in candidates:
        if not c.get("first_name") or not c.get("last_name") or not c.get("admission_number"):
            errors.append(f"Missing required fields for: {c.get('first_name', '')} {c.get('last_name', '')}")
            continue

        if c.get("gender") not in ("M", "F"):
            errors.append(f"Gender is required for: {c.get('first_name', '')} {c.get('last_name', '')}")
            continue

        if c["admission_number"] in seen_adm:
            errors.append(f"Duplicate in list: {c['admission_number']} ({c['first_name']} {c['last_name']})")
            continue

        try:
            with transaction.atomic():
                student = Student.objects.create(
                    first_name=c["first_name"],
                    last_name=c["last_name"],
                    gender=c.get("gender") or None,
                    admission_number=c["admission_number"],
                    grade=grade,
                    stream=stream,
                    pathway=pathway,
                    school=school,
                )
            seen_adm.add(c["admission_number"])
            students.append(student)
        except IntegrityError as exc:
            if "unique_adm_per_school" in str(exc):
                errors.append(f"Admission number already exists: {c['admission_number']}")
            else:
                raise

    return students, errors


def mwalimu_hub(request):
    """Serve the Mwalimu Hub marketplace from the bundled static files."""
    index_path = settings.BASE_DIR / 'mwalimu-hub' / 'index.html'
    with open(index_path, 'r', encoding='utf-8') as f:
        return HttpResponse(f.read(), content_type='text/html')

def mwalimu_hub_products(request):
    """Return the Mwalimu Hub product catalog as JSON."""
    products_path = settings.BASE_DIR / 'data' / 'products.json'
    if not products_path.exists():
        return JsonResponse([], safe=False)
    with open(products_path, 'r', encoding='utf-8') as f:
        return JsonResponse(json.load(f), safe=False)

def _finance_admin(user):
    """True for ADMIN or a support-staff member assigned the Bursar role."""
    if user.role == User.Role.ADMIN:
        return True
    from staffops.permissions import can_finance
    return can_finance(user)


def _library_admin(user):
    """True for ADMIN or a support-staff member assigned the Librarian role."""
    if user.role == User.Role.ADMIN:
        return True
    from staffops.permissions import can_library
    return can_library(user)


def _newsletter_editor(user):
    """True for ADMIN or a support-staff member assigned the Secretary role."""
    if user.role == User.Role.ADMIN:
        return True
    from staffops.permissions import can_newsletters
    return can_newsletters(user)


def admin_required(view_func):
    """Decorator to ensure user is authenticated and has ADMIN role."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role != User.Role.ADMIN:
            messages.error(request, "Access Denied: This page is for administrators only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

def teacher_required(view_func):
    """Decorator to ensure user is authenticated and has TEACHER role."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role != User.Role.TEACHER:
            messages.error(request, "Access Denied: This page is for teachers only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

def staff_required(view_func):
    """Decorator to ensure user is authenticated and has ADMIN or TEACHER role."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
            messages.error(request, "Access Denied: This page is for staff only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

def parent_required(view_func):
    """Decorator to ensure user is authenticated and has PARENT role."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('portal:login')
        if request.user.role != User.Role.PARENT:
            messages.error(request, "Access Denied: This page is for parents only.")
            return redirect('portal:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

try:
    from allauth.socialaccount.models import SocialAccount
except ImportError:
    SocialAccount = None

from .payments import pdf_gate_school, pdf_gate_students
from .models import (
    School, GradeDefinition, StreamDefinition, Student,
    TeacherProfile, User, Subject, Mark, Assessment, SchoolBranding,
    SubjectAssignment, GradeCategory, Pathway, Book, BookCategory, Borrowing,
    BorrowPolicy, Hold, Fine,
    FeeCategory, FeeStructure, StudentFee, Transaction, FeeReminder,
    LedgerEntry, Expense, TransportRoute, RouteRate,
    BlogCategory, BlogPost, Newsletter, UpgradeRequest, AcademicTerm, GradeScale, Track,
    SchoolEnabledPathway, AssessmentSubjectMaxScore, SupportStaffProfile, Announcement, StaffMessage,
    ParentAccessCode, ParentStudentLink, Room, Period,
    TimetableBatch, TimetableEntry, Day, LearningStage,
    DoubleLessonRoom, TeacherAvailability, SubjectConstraint, Referral,
    Availability, AvailabilityState,
    ElectiveGroup, ElectiveGroupSubject, ActivityLog, SchoolEvent, PasswordResetRequest,
    Department, ClearanceSession, DepartmentalClearance, RoleClearance, ClearanceAuditLog,
    Notification, AdminRole, RoleRibbonStyle, role_ribbon_styles,
    ADMIN_ROLE_RIBBON_DEFAULTS, ADMIN_ROLE_ORDER, OpsRole, OPS_SINGLE_ROLES,
)
from .forms import PasswordResetRequestForm
from .notifications import (
    notify as notify_users, notify_assessment_event, notify_timetable_published,
    notify_calendar_event, purge_old_notifications,
)


from reportlab.lib.pagesizes import letter, A4, landscape
from reportlab.pdfgen import canvas
from reportlab.lib.units import inch
from reportlab.lib import colors

def add_pdf_watermark_and_footer(c, school, student=None, verify_url=None):
    """
    Adds a 'TEST ONLY' watermark for free accounts and a marketing footer.
    For pro accounts, adds a subtle 'Powered by' footer.
    Pass `student` for learner-scoped documents: an individually paid
    learner's paperwork prints clean even when the school is not Pro.
    Pass `verify_url` to stamp the public-verification QR bottom-left.
    """
    if verify_url:
        from .verifyqr import draw_verify_qr
        draw_verify_qr(c, verify_url, 0.55 * inch, 0.32 * inch, 0.5 * inch)
    width, height = c._pagesize
    paid = school.is_paid
    if not paid and student is not None:
        from .payments import student_is_pro
        paid = student_is_pro(student)
    if not paid:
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


def _track_subject_combinations(school, track):
    """Subject combinations for a track, normalized to [{'code', 'subjects'}].

    If the school has enabled elective subjects for the track in the pathway
    selector, only combinations fully covered by those subjects are returned.
    """
    enabled_names = set(Subject.objects.filter(
        school=school,
        track=track,
        is_compulsory=False,
    ).values_list('name', flat=True))

    combos = []
    for idx, combo in enumerate(track.suggested_subjects or [], start=1):
        if isinstance(combo, dict):
            code = str(combo.get('code') or '').strip()
            subjects = combo.get('subjects') or []
        elif isinstance(combo, (list, tuple)):
            code = ''
            subjects = list(combo)
        else:
            continue

        subjects = [str(s).strip() for s in subjects if str(s).strip()]
        if not subjects:
            continue
        if not code:
            code = f"{track.code or 'TRACK'}-{idx}"
        if enabled_names and not all(s in enabled_names for s in subjects):
            continue
        combos.append({'code': code, 'subjects': subjects})

    return combos

# ----------------------------------------------------------------------
# 11. Library Management Views
# ----------------------------------------------------------------------

@login_required
def library_dashboard(request):
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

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
        'fines_count': Fine.objects.filter(school=school).exclude(status=Fine.Status.WAIVED).count(),
        'holds_count': Hold.objects.filter(school=school, status__in=[Hold.Status.PENDING, Hold.Status.READY]).count(),
    }
    return render(request, 'portal/library/dashboard.html', context)

@login_required
def book_list(request):
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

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
    if not _library_admin(request.user):
        return redirect('portal:library_dashboard')
        
    school = request.user.school
    categories = BookCategory.objects.filter(school=school)
    
    if request.method == 'POST':
        title = request.POST.get('title')
        author = request.POST.get('author')
        isbn = request.POST.get('isbn')
        category_id = request.POST.get('category')
        total_copies = _parse_int(request.POST.get('total_copies'), 1)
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
    if not _library_admin(request.user):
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
        new_total = _parse_int(request.POST.get('total_copies'), 1)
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
    if not _library_admin(request.user):
        return redirect('portal:library_dashboard')
        
    book = get_object_or_404(Book, pk=pk, school=request.user.school)
    title = book.title
    book.delete()
    messages.success(request, f"Book '{title}' deleted.")
    return redirect('portal:book_list')

@login_required
def manage_categories(request):
    if not _library_admin(request.user):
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
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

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
        place_hold = request.POST.get('place_hold') == '1'

        book = get_object_or_404(Book, id=book_id, school=school)

        if not borrower_id:
            messages.error(request, "Please select a borrower.")
            return redirect('portal:issue_book')

        student = None
        teacher = None
        if borrower_type == 'student':
            student = get_object_or_404(Student, id=borrower_id, school=school)
            policy = BorrowPolicy.for_student(school, student)
            active_q = Q(student=student)
        else:
            teacher = get_object_or_404(TeacherProfile, id=borrower_id, school=school)
            policy = BorrowPolicy.resolve(school, BorrowPolicy.BorrowerType.TEACHER)
            active_q = Q(teacher=teacher)

        # Policy: block when the borrower is already at their max-books limit
        active_loans = Borrowing.objects.filter(
            school=school,
            status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE],
        ).filter(active_q).count()
        if active_loans >= policy.max_books:
            if place_hold:
                hold, created = _place_hold(request, book, student=student, teacher=teacher, policy=policy)
                messages.warning(
                    request,
                    f"{(student or teacher)} is at the borrowing limit ({policy.max_books} out). "
                    + ("Hold placed on this book." if created else "They already have an open hold on it.")
                )
                return redirect('portal:library_holds')
            messages.error(
                request,
                f"{(student or teacher)} is at the borrowing limit "
                f"({policy.max_books} book{'s' if policy.max_books != 1 else ''} out). "
                f"Return a book first — or tick 'place a hold' below."
            )
            return redirect('portal:issue_book')

        if book.available_copies <= 0:
            messages.error(request, "No copies available of this book — a hold has been offered.")
            if place_hold:
                _place_hold(request, book, student=student, teacher=teacher, policy=policy)
            return redirect('portal:issue_book')

        # Check if borrower already has an active borrowing for this book
        if Borrowing.objects.filter(
            school=school, book=book,
            status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE],
        ).filter(active_q).exists():
            messages.error(request, "This borrower already has an active borrowing for this book.")
            return redirect('portal:issue_book')

        # Default the due date from the policy's loan days; a manual date wins.
        parsed_due = parse_date(due_date or '')
        if not parsed_due:
            parsed_due = timezone.now().date() + timedelta(days=policy.loan_days)

        borrowing = Borrowing(school=school, book=book, due_date=parsed_due,
                              student=student, teacher=teacher)

        with transaction.atomic():
            borrowing.save()
            # Fulfil a matching ready/pending hold for this borrower, if any.
            hold_q = Q(book=book, status__in=[Hold.Status.PENDING, Hold.Status.READY])
            hold_q &= Q(student=student) if student else Q(teacher=teacher)
            Hold.objects.filter(school=school).filter(hold_q).update(
                status=Hold.Status.FULFILLED
            )
            # Update book availability
            book.available_copies -= 1
            book.save()

        log_activity(
            request, f"Issued '{book.title}' to {student or teacher}",
            details=f"Due {parsed_due} · policy {policy}", category='OTHER',
        )
        messages.success(request, f"Book '{book.title}' issued successfully (due {parsed_due:%d %b %Y}).")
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
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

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
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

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
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

    borrowing = get_object_or_404(Borrowing, pk=pk, school=request.user.school)
    if borrowing.status == Borrowing.Status.ISSUED or borrowing.status == Borrowing.Status.OVERDUE:
        today = timezone.now().date()
        with transaction.atomic():
            borrowing.status = Borrowing.Status.RETURNED
            borrowing.return_date = today
            borrowing.save()

            # Calculate and post the overdue fine (student loans go to the
            # Finance ledger; staff fines stay listed for manual handling).
            fine_amount = borrowing.fine_amount(today)
            fine = None
            if fine_amount > 0:
                fine = Fine.objects.create(
                    school=borrowing.school, borrowing=borrowing, amount=fine_amount,
                )
                if borrowing.student_id:
                    entry = _post_fine_to_ledger(borrowing, fine, request.user)
                    fine.status = Fine.Status.POSTED
                    fine.ledger_entry = entry
                    fine.save(update_fields=['status', 'ledger_entry'])
                    _notify_overdue_fine(borrowing, fine)

            # Update book availability and promote the next hold in the queue.
            book = borrowing.book
            book.available_copies = min(
                book.available_copies + 1,
                book.total_copies if book.total_copies is not None else book.available_copies + 1)
            book.save()
            _promote_next_hold(book)

        if fine:
            messages.success(
                request,
                f"Book '{book.title}' returned. Overdue fine KES {fine.amount} "
                f"{'posted to the fee ledger' if fine.status == Fine.Status.POSTED else 'recorded'}."
            )
        else:
            messages.success(request, f"Book '{book.title}' returned successfully.")

    return redirect('portal:borrowing_list')

@login_required
def borrowing_letter(request, pk):
    """Printable overdue-book letter with school branding, for one borrowing."""
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

    school = request.user.school
    borrowing = get_object_or_404(
        Borrowing.objects.select_related(
            'book', 'student__grade', 'student__stream', 'teacher__user'
        ),
        pk=pk, school=school,
    )

    today = timezone.now().date()
    days_overdue = max((today - borrowing.due_date).days, 0) if borrowing.due_date else 0

    if borrowing.student:
        st = borrowing.student
        borrower_name = f"{st.first_name} {st.last_name}"
        klass = f"{st.grade.name} {st.stream.name}" if st.stream else (st.grade.name if st.grade else '')
        borrower_detail = f"Student — Adm No: {st.admission_number}" + (f" · {klass}" if klass else '')
    else:
        t = borrowing.teacher
        borrower_name = f"{t.first_name} {t.last_name}"
        borrower_detail = "Teaching Staff"

    branding = SchoolBranding.objects.filter(school=school).first()

    # Option: include every outstanding book owed by this borrower.
    include_all = request.GET.get('all') == '1'
    outstanding = []
    if include_all:
        Borrowing.objects.filter(
            school=school, status=Borrowing.Status.ISSUED, due_date__lt=today,
        ).update(status=Borrowing.Status.OVERDUE)
        qs = (
            Borrowing.objects
            .filter(school=school, status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE])
            .select_related('book')
            .order_by('due_date')
        )
        if borrowing.student:
            qs = qs.filter(student=borrowing.student)
        elif borrowing.teacher:
            qs = qs.filter(teacher=borrowing.teacher)
        else:
            qs = qs.filter(pk=borrowing.pk)
        outstanding = list(qs)
        for b in outstanding:
            b.letter_days_overdue = max((today - b.due_date).days, 0) if b.due_date else 0

    return render(request, 'portal/library/borrowing_letter.html', {
        'borrowing': borrowing,
        'borrower_name': borrower_name,
        'borrower_detail': borrower_detail,
        'days_overdue': days_overdue,
        'include_all': include_all,
        'outstanding': outstanding,
        'today': today,
        'school': school,
        'branding': branding,
        'head_title': branding.get_head_designation_display() if branding else "Head of Institution",
        'librarian_name': request.user.get_full_name() or request.user.username,
        'librarian_signature': (
            request.user.teacher_profile.signature
            if getattr(request.user, 'teacher_profile', None)
            and request.user.teacher_profile.signature
            else None
        ),
    })


# Statuses offered on the manual letter's book rows.
LETTER_ROW_STATUSES = (
    ('OVERDUE', 'Overdue'),
    ('ISSUED', 'Issued'),
    ('LOST', 'Lost'),
)


class _ManualLetterRow:
    """Duck-typed stand-in for a Borrowing so the shared letter template can
    render books that were issued outside the system."""

    def __init__(self, title, author, isbn, issue_date, due_date, status_label, today):
        self.book = SimpleNamespace(title=title, author=author, isbn=isbn)
        self.issue_date = issue_date
        self.due_date = due_date
        self._status_label = status_label
        self.letter_days_overdue = max((today - due_date).days, 0) if due_date else 0

    def get_status_display(self):
        return self._status_label


@login_required
def library_letter(request):
    """Standalone overdue-book letter generator for manually issued books.

    The librarian picks any student / teacher (or types a free-form name),
    enters the outstanding books by hand — for books issued on paper rather
    than through circulation — optionally merges in the borrower's live
    system borrowings, and the standard letter layout is rendered for
    print / save-as-PDF.
    """
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can access the library.")
        return redirect('portal:dashboard')

    school = request.user.school
    today = timezone.now().date()
    status_labels = dict(LETTER_ROW_STATUSES)

    blank_rows = [{'title': '', 'author': '', 'isbn': '', 'issue_date': '',
                   'due_date': '', 'status': 'OVERDUE'} for _ in range(3)]

    def form_context(**overrides):
        ctx = {
            'students': Student.objects.filter(school=school).order_by('first_name', 'last_name'),
            'teachers': TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name'),
            'grades': GradeDefinition.objects.filter(school=school),
            'streams': StreamDefinition.objects.filter(school=school).select_related('grade'),
            'status_options': LETTER_ROW_STATUSES,
            'borrower_type': 'student',
            'form_rows': blank_rows,
            'default_ref': f"LIB/MAN-{today:%Y%m%d}",
        }
        ctx.update(overrides)
        return ctx

    if request.method != 'POST':
        return render(request, 'portal/library/library_letter.html', form_context())

    borrower_type = request.POST.get('borrower_type') or 'student'
    student = teacher = None
    borrower_name = ''
    borrower_detail = ''

    def posted_pk(name):
        try:
            return int(request.POST.get(name) or '')
        except (TypeError, ValueError):
            return None

    if borrower_type == 'student':
        student = Student.objects.filter(
            school=school, pk=posted_pk('student_id'),
        ).select_related('grade', 'stream').first()
        if student:
            borrower_name = f"{student.first_name} {student.last_name}"
            klass = (
                f"{student.grade.name} {student.stream.name}" if student.stream
                else (student.grade.name if student.grade else '')
            )
            borrower_detail = f"Student — Adm No: {student.admission_number}"
            if klass:
                borrower_detail += f" · {klass}"
    elif borrower_type == 'teacher':
        teacher = TeacherProfile.objects.filter(
            school=school, pk=posted_pk('teacher_id'),
        ).select_related('user').first()
        if teacher:
            borrower_name = f"{teacher.first_name} {teacher.last_name}"
            borrower_detail = "Teaching Staff"
    else:
        borrower_type = 'other'
        borrower_name = (request.POST.get('manual_name') or '').strip()
        borrower_detail = (request.POST.get('manual_detail') or '').strip()

    titles = request.POST.getlist('book_title')
    authors = request.POST.getlist('book_author')
    isbns = request.POST.getlist('book_isbn')
    issued = request.POST.getlist('book_issued')
    dues = request.POST.getlist('book_due')
    statuses = request.POST.getlist('book_status')

    def at(values, i):
        return values[i] if i < len(values) else ''

    form_rows = []
    rows = []
    for i, raw_title in enumerate(titles):
        title = (raw_title or '').strip()
        author = (at(authors, i) or '').strip()
        isbn = (at(isbns, i) or '').strip()
        issue_d = parse_date(at(issued, i) or '')
        due_d = parse_date(at(dues, i) or '')
        status = at(statuses, i)
        if status not in status_labels:
            status = 'OVERDUE'
        form_rows.append({
            'title': title, 'author': author, 'isbn': isbn,
            'issue_date': issue_d.isoformat() if issue_d else '',
            'due_date': due_d.isoformat() if due_d else '',
            'status': status,
        })
        if not title:
            continue
        rows.append(_ManualLetterRow(
            title, author, isbn, issue_d, due_d, status_labels[status], today,
        ))

    errors = []
    if not borrower_name:
        errors.append(
            "Pick a student or teacher — or switch to 'Other' and type a name.")
    if not rows:
        errors.append("Add at least one book title to the letter.")

    if errors:
        for err in errors:
            messages.error(request, err)
        return render(request, 'portal/library/library_letter.html', form_context(
            borrower_type=borrower_type,
            selected_student_id=request.POST.get('student_id') or '',
            selected_teacher_id=request.POST.get('teacher_id') or '',
            manual_name=request.POST.get('manual_name') or '',
            manual_detail=request.POST.get('manual_detail') or '',
            letter_ref=(request.POST.get('letter_ref') or '').strip(),
            add_system_books=request.POST.get('add_system_books') == '1',
            form_rows=form_rows or blank_rows,
        ))

    # Optionally merge the borrower's live system borrowings into the letter.
    if request.POST.get('add_system_books') == '1' and (student or teacher):
        Borrowing.objects.filter(
            school=school, status=Borrowing.Status.ISSUED, due_date__lt=today,
        ).update(status=Borrowing.Status.OVERDUE)
        qs = (
            Borrowing.objects
            .filter(school=school, status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE])
            .select_related('book').order_by('due_date')
        )
        qs = qs.filter(student=student) if student else qs.filter(teacher=teacher)
        for b in qs:
            b.letter_days_overdue = max((today - b.due_date).days, 0) if b.due_date else 0
            rows.append(b)

    branding = SchoolBranding.objects.filter(school=school).first()
    manual_ref = (request.POST.get('letter_ref') or '').strip() or f"LIB/MAN-{today:%Y%m%d}"

    return render(request, 'portal/library/borrowing_letter.html', {
        'manual': True,
        'include_all': True,
        'outstanding': rows,
        'manual_ref': manual_ref,
        'borrower_name': borrower_name,
        'borrower_detail': borrower_detail,
        'today': today,
        'school': school,
        'branding': branding,
        'head_title': branding.get_head_designation_display() if branding else "Head of Institution",
        'librarian_name': request.user.get_full_name() or request.user.username,
        'librarian_signature': (
            request.user.teacher_profile.signature
            if getattr(request.user, 'teacher_profile', None)
            and request.user.teacher_profile.signature
            else None
        ),
    })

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
    - Support Staff: Access denied.
    - Parents: Access denied.
    """
    # RESTRICTED: Support staff cannot access finance (Bursar role excepted)
    if request.user.role == User.Role.SUPPORT_STAFF and not _finance_admin(request.user):
        messages.error(request, "Access Denied: Support staff cannot access finance.")
        return redirect('portal:support_staff_home')
    
    # RESTRICTED: Parents cannot access finance
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access finance.")
        return redirect('portal:parent_dashboard')
    
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        if teacher and teacher.is_class_teacher:
            # If they are a class teacher, send them to their specific class view
            if teacher.assigned_stream_id:
                messages.info(request, f"Redirected to Finance for your class: {teacher.assigned_stream}")
                return redirect(f"{reverse('portal:stream_finance_view')}?stream={teacher.assigned_stream_id}")
            elif teacher.assigned_grade_id:
                # Grade-level class teacher (their grade has no streams)
                messages.info(request, f"Redirected to Finance for your class: {teacher.assigned_grade}")
                return redirect(f"{reverse('portal:stream_finance_view')}?grade={teacher.assigned_grade_id}")
        
        # Otherwise, they have no business here
        messages.error(request, "Access Denied: Only administrators or class teachers can access finance.")
        return redirect('portal:dashboard')
        
    school = request.user.school
    selected_term = request.GET.get('term', '').strip()
    active_tab = request.GET.get('tab', 'overview')
    if active_tab not in ('overview', 'analytics', 'insights', 'operations', 'settings'):
        active_tab = 'overview'

    fees = StudentFee.objects.filter(school=school).select_related(
        'student', 'student__grade', 'fee_structure__category', 'fee_structure__grade'
    )
    txns = Transaction.objects.filter(school=school).select_related(
        'student_fee__student', 'student_fee__fee_structure__category'
    )
    if selected_term:
        fees = fees.filter(fee_structure__term=selected_term)
        txns = txns.filter(student_fee__fee_structure__term=selected_term)

    terms = (FeeStructure.objects.filter(school=school)
             .values_list('term', flat=True).distinct().order_by('term'))

    # ---- headline stats ----
    # F1: one written formula — Outstanding is the sum of positive invoice
    # balances; overpayments are carried as Credits on their own line, never
    # netted silently. Billed - Collected = Outstanding - Credits.
    total_billed = fees.aggregate(s=Sum('amount_due'))['s'] or Decimal('0')
    total_collected = fees.aggregate(s=Sum('amount_paid'))['s'] or Decimal('0')
    balances = [
        (f['amount_due'] or Decimal('0')) - (f['amount_paid'] or Decimal('0'))
        for f in fees.values('amount_due', 'amount_paid')
    ]
    outstanding = sum(b for b in balances if b > 0)
    total_credits = -sum(b for b in balances if b < 0)
    unverified_total = txns.filter(verified=False).aggregate(s=Sum('amount'))['s'] or Decimal('0')
    # Reconciliation check: the two computations must always agree.
    reconciliation_gap = (total_billed - total_collected) - (outstanding - total_credits)
    collection_rate = round(total_collected / total_billed * 100, 1) if total_billed else 0

    # ---- invoice status overview ----
    status_map = {'UNPAID': {'count': 0, 'balance': 0},
                  'PARTIAL': {'count': 0, 'balance': 0},
                  'PAID': {'count': 0, 'balance': 0}}
    for row in fees.values('status').annotate(c=Count('id'), due=Sum('amount_due'), paid=Sum('amount_paid')):
        key = 'PAID' if row['status'] in ('PAID', 'OVERPAID') else row['status']
        if key in status_map:
            status_map[key]['count'] += row['c']
            status_map[key]['balance'] += (row['due'] - row['paid']) if key != 'PAID' else row['due']

    # ---- monthly collection trend ----
    # Aggregated in Python rather than TruncMonth, which needs MySQL tz tables.
    month_buckets = {}
    for d, amt in txns.values_list('date', 'amount'):
        key = (d.year, d.month)
        month_buckets[key] = month_buckets.get(key, 0) + float(amt)
    trend_labels, trend_values, monthly_totals = [], [], []
    for key in sorted(month_buckets):
        trend_labels.append(date(key[0], key[1], 1).strftime('%b %y'))
        trend_values.append(month_buckets[key])
        monthly_totals.append(month_buckets[key])

    # ---- fee category breakdown (billed) ----
    cat_rows = (fees.values('fee_structure__category__name')
                .annotate(total=Sum('amount_due')).order_by('-total'))
    cat_labels = [r['fee_structure__category__name'] or 'Other' for r in cat_rows]
    cat_values = [float(r['total']) for r in cat_rows]

    # ---- collection by payment method ----
    pm_rows = txns.values('method').annotate(total=Sum('amount'), count=Count('id'))
    method_meta = {
        'MPESA': {'label': 'M-PESA', 'color': 'green'},
        'CASH': {'label': 'CASH', 'color': 'blue'},
        'BANK': {'label': 'BANK TRANSFER', 'color': 'purple'},
        'CHEQUE': {'label': 'CHEQUE', 'color': 'amber'},
    }
    payment_methods = []
    for row in pm_rows:
        meta = method_meta.get(row['method'], {'label': row['method'], 'color': 'slate'})
        payment_methods.append({'label': meta['label'], 'color': meta['color'],
                                'total': row['total'], 'count': row['count']})
    payment_methods.sort(key=lambda x: x['total'], reverse=True)

    # ---- recent payments / top outstanding ----
    recent_payments = txns.order_by('-date')[:8]
    top_balances = list(
        fees.values('student__first_name', 'student__last_name', 'student__admission_number')
            .annotate(due=Sum('amount_due'), paid=Sum('amount_paid'))
            .annotate(bal=F('due') - F('paid'))
            .filter(bal__gt=0).order_by('-bal')[:8]
    )

    # ======================= ANALYTICS TAB =======================
    now = timezone.now()
    aging = [
        {'label': 'Current (0–30 days)', 'count': 0, 'amount': 0},
        {'label': '31–60 days', 'count': 0, 'amount': 0},
        {'label': '61–90 days', 'count': 0, 'amount': 0},
        {'label': '90+ days (Critical)', 'count': 0, 'amount': 0},
    ]
    open_invoices = 0
    for f in fees.filter(status__in=('UNPAID', 'PARTIAL')).values('created_at', 'amount_due', 'amount_paid'):
        bal = float(f['amount_due'] - f['amount_paid'])
        if bal <= 0:
            continue
        open_invoices += 1
        age = (now - f['created_at']).days if f['created_at'] else 0
        idx = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
        aging[idx]['count'] += 1
        aging[idx]['amount'] += bal

    # collection velocity: days from invoice creation to last payment (paid fees)
    pay_days = []
    for f in fees.filter(status__in=('PAID', 'OVERPAID')):
        last_tx = f.transactions.order_by('-date').first()
        if last_tx and f.created_at:
            pay_days.append(max((last_tx.date - f.created_at).days, 0))
    pay_days.sort()
    vel_avg = round(sum(pay_days) / len(pay_days), 1) if pay_days else 0
    vel_median = pay_days[len(pay_days) // 2] if pay_days else 0
    vel_buckets = [
        {'label': 'Within 7 days', 'count': sum(1 for d in pay_days if d <= 7)},
        {'label': 'Within 30 days', 'count': sum(1 for d in pay_days if d <= 30)},
        {'label': 'Within 60 days', 'count': sum(1 for d in pay_days if d <= 60)},
        {'label': 'Over 60 days', 'count': sum(1 for d in pay_days if d > 60)},
    ]
    n_paid = len(pay_days)
    for b in vel_buckets:
        b['pct'] = round(b['count'] / n_paid * 100) if n_paid else 0

    # grade-wise comparison
    grade_rows = list(
        fees.values('student__grade__name')
            .annotate(billed=Sum('amount_due'), collected=Sum('amount_paid'))
            .order_by('student__grade__name')
    )
    grade_labels = [r['student__grade__name'] or 'Unassigned' for r in grade_rows]
    grade_billed = [float(r['billed']) for r in grade_rows]
    grade_collected = [float(r['collected']) for r in grade_rows]

    # simple linear forecast from monthly totals
    forecast_next = 0
    trend_direction = 'Stable'
    avg_change = 0
    if len(monthly_totals) >= 2:
        changes = [b - a for a, b in zip(monthly_totals, monthly_totals[1:])]
        avg_change = sum(changes) / len(changes)
        forecast_next = max(monthly_totals[-1] + avg_change, 0)
        trend_direction = 'Increasing' if avg_change > 0 else 'Decreasing' if avg_change < 0 else 'Stable'
    elif monthly_totals:
        forecast_next = monthly_totals[-1]
    next_month_label = (now.replace(day=1) + timedelta(days=32)).strftime('%b %Y')

    # ======================= INSIGHTS TAB =======================
    segments = [
        {'key': 'excellent', 'label': 'Excellent (Always On-Time)', 'count': 0, 'color': '#10b981'},
        {'key': 'good', 'label': 'Good (Occasional Late)', 'count': 0, 'color': '#3b82f6'},
        {'key': 'moderate', 'label': 'Moderate (Frequent Late)', 'count': 0, 'color': '#f59e0b'},
        {'key': 'atrisk', 'label': 'At Risk (Chronic Defaulter)', 'count': 0, 'color': '#ef4444'},
    ]
    student_rows = list(
        fees.values('student_id')
            .annotate(due=Sum('amount_due'), paid=Sum('amount_paid'))
    )
    students_analyzed = len(student_rows)
    for r in student_rows:
        due, paid = float(r['due']), float(r['paid'])
        ratio = paid / due if due else 0
        if ratio >= 1:
            segments[0]['count'] += 1
        elif ratio >= 0.5:
            segments[1]['count'] += 1
        elif ratio > 0:
            segments[2]['count'] += 1
        else:
            segments[3]['count'] += 1
    for s in segments:
        s['pct'] = round(s['count'] / students_analyzed * 100, 1) if students_analyzed else 0

    # ======================= OPERATIONS TAB =======================
    reminders_qs = FeeReminder.objects.filter(school=school).select_related('student_fee__student')
    reminder_stats = {'scheduled': 0, 'sent': 0, 'delivered': 0, 'failed': 0}
    for row in reminders_qs.values('status').annotate(c=Count('id')):
        key = row['status'].lower()
        if key in reminder_stats:
            reminder_stats[key] = row['c']
    attempted = reminder_stats['sent'] + reminder_stats['delivered'] + reminder_stats['failed']
    delivery_rate = round(reminder_stats['delivered'] / attempted * 100) if attempted else 0
    recent_reminders = reminders_qs.order_by('-created_at')[:8]

    context = {
        'active_tab': active_tab,
        'selected_term': selected_term,
        'terms': terms,
        'total_billed': total_billed,
        'total_collected': total_collected,
        'outstanding': outstanding,
        'total_credits': total_credits,
        'unverified_total': unverified_total,
        'reconciliation_gap': reconciliation_gap,
        'collection_rate': collection_rate,
        'status_map': status_map,
        'trend_labels': json.dumps(trend_labels),
        'trend_values': json.dumps(trend_values),
        'cat_labels': json.dumps(cat_labels),
        'cat_values': json.dumps(cat_values),
        'payment_methods': payment_methods,
        'recent_payments': recent_payments,
        'top_balances': top_balances,
        'aging': aging,
        'aging_labels': json.dumps([a['label'] for a in aging]),
        'aging_values': json.dumps([a['amount'] for a in aging]),
        'open_invoices': open_invoices,
        'vel_avg': vel_avg,
        'vel_median': vel_median,
        'vel_buckets': vel_buckets,
        'n_paid': n_paid,
        'grade_labels': json.dumps(grade_labels),
        'grade_billed': json.dumps(grade_billed),
        'grade_collected': json.dumps(grade_collected),
        'forecast_next': forecast_next,
        'trend_direction': trend_direction,
        'avg_change': avg_change,
        'next_month_label': next_month_label,
        'segments': segments,
        'seg_labels': json.dumps([s['label'] for s in segments]),
        'seg_values': json.dumps([s['count'] for s in segments]),
        'seg_colors': json.dumps([s['color'] for s in segments]),
        'students_analyzed': students_analyzed,
        'reminder_stats': reminder_stats,
        'delivery_rate': delivery_rate,
        'recent_reminders': recent_reminders,
    }
    return render(request, 'portal/finance/dashboard.html', context)


@login_required
@require_POST
def finance_send_reminders(request):
    """Compose fee-balance reminders for every student with an outstanding balance."""
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can send reminders.")
        return redirect('portal:finance_dashboard')

    school = request.user.school
    selected_term = request.POST.get('term', '').strip()
    fees = StudentFee.objects.filter(school=school, status__in=('UNPAID', 'PARTIAL')) \
        .select_related('student', 'fee_structure')
    if selected_term:
        fees = fees.filter(fee_structure__term=selected_term)

    # one reminder per student using their largest outstanding fee
    per_student = {}
    for f in fees:
        bal = f.amount_due - f.amount_paid
        if bal > 0 and (f.student_id not in per_student or bal > per_student[f.student_id][1]):
            per_student[f.student_id] = (f, bal)

    created = 0
    for f, bal in list(per_student.values())[:100]:
        term_label = f.fee_structure.term or 'this term'
        message = (
            f"Dear Parent/Guardian, {f.student.first_name} {f.student.last_name} has an "
            f"outstanding fee balance of KES {bal:,.2f} for {term_label}. "
            f"Please pay to avoid inconvenience. {school.name}."
        )
        FeeReminder.objects.create(school=school, student_fee=f, message=message,
                                   status=FeeReminder.Status.SENT)
        created += 1

    if created:
        messages.success(request, f"{created} fee reminder{'s' if created != 1 else ''} generated and queued for delivery.")
    else:
        messages.info(request, "No outstanding balances found — nothing to remind.")
    return redirect(reverse('portal:finance_dashboard') + '?tab=operations')


@login_required
def finance_dashboard_export(request):
    """Download the fee dashboard as an Excel report."""
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')

    school = request.user.school
    selected_term = request.GET.get('term', '').strip()
    fees = StudentFee.objects.filter(school=school).select_related(
        'student', 'fee_structure__category')
    if selected_term:
        fees = fees.filter(fee_structure__term=selected_term)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Summary'
    total_billed = fees.aggregate(s=Sum('amount_due'))['s'] or 0
    total_collected = fees.aggregate(s=Sum('amount_paid'))['s'] or 0
    rows = [
        ['Fee Dashboard Export', f'Term: {selected_term or "All Terms"}'],
        [],
        ['Total Billed', float(total_billed)],
        ['Total Collected', float(total_collected)],
        ['Outstanding', float(total_billed - total_collected)],
        ['Collection Rate %', round(total_collected / total_billed * 100, 1) if total_billed else 0],
        [],
        ['Status', 'Invoices', 'Balance'],
    ]
    for row in fees.values('status').annotate(c=Count('id'), due=Sum('amount_due'), paid=Sum('amount_paid')):
        rows.append([row['status'], row['c'], float(row['due'] - row['paid'])])
    for r in rows:
        ws.append(r)

    ws2 = wb.create_sheet('Outstanding Balances')
    ws2.append(['Rank', 'Admission No', 'Student', 'Balance'])
    top = (fees.values('student__first_name', 'student__last_name', 'student__admission_number')
           .annotate(due=Sum('amount_due'), paid=Sum('amount_paid'))
           .annotate(bal=F('due') - F('paid')).filter(bal__gt=0).order_by('-bal'))
    for i, r in enumerate(top, 1):
        ws2.append([i, r['student__admission_number'],
                    f"{r['student__first_name']} {r['student__last_name']}", float(r['bal'])])

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="fee_dashboard.xlsx"'
    wb.save(response)
    return response

@login_required
def fee_categories(request):
    """
    RESTRICTED: Only administrators can create new fee categories.
    """
    if not _finance_admin(request.user):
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
    if not _finance_admin(request.user):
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
    if not _finance_admin(request.user):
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
    if not _finance_admin(request.user):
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
    if not _finance_admin(request.user):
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
                fee = StudentFee.objects.create(
                    school=school,
                    student=student,
                    fee_structure=structure,
                    amount_due=structure.amount,
                    due_date=structure.academic_term.end_date if structure.academic_term else None,
                )
                LedgerEntry.post(
                    school=school, student=student, kind=LedgerEntry.Kind.CHARGE,
                    amount=fee.amount_due, source=f"student_fee:{fee.pk}",
                    description=f"{structure.category.name} ({structure.term})",
                    term=structure.academic_term, recorded_by=request.user,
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
    selected_grade_id = request.GET.get('grade')
    
    # Permission Check
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        if not (teacher and teacher.is_class_teacher and teacher.assigned_grade_id):
            messages.error(request, "Access Denied: You are not a class teacher.")
            return redirect('portal:dashboard')
        
        # If they are a class teacher, enforce that they only see THEIR class
        if teacher.assigned_stream_id:
            if selected_stream_id != str(teacher.assigned_stream_id):
                messages.warning(request, "Access restricted to your assigned class.")
                return redirect(f"{reverse('portal:stream_finance_view')}?stream={teacher.assigned_stream_id}")
        elif selected_grade_id != str(teacher.assigned_grade_id) or selected_stream_id:
            # Grade-level class teacher (their grade has no streams)
            messages.warning(request, "Access restricted to your assigned class.")
            return redirect(f"{reverse('portal:stream_finance_view')}?grade={teacher.assigned_grade_id}")

    selected_stream = None
    selected_grade = None
    students_data = []
    
    if selected_stream_id:
        selected_stream = get_object_or_404(StreamDefinition, id=selected_stream_id, school=school)
        students = Student.objects.filter(school=school, stream=selected_stream)
    elif selected_grade_id:
        selected_grade = get_object_or_404(GradeDefinition, id=selected_grade_id, school=school)
        students = Student.objects.filter(school=school, grade=selected_grade)
    else:
        students = Student.objects.none()
    
    if selected_stream or selected_grade:
        # Optimized: Use annotate to fetch totals in one query
        students = students.order_by('first_name', 'last_name').annotate(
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
        'selected_grade': selected_grade,
        'students_data': students_data,
    })

@login_required
def download_stream_finance_xlsx(request, stream_id):
    if not _finance_admin(request.user):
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
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        # Check if teacher is the class teacher for THIS student's stream
        if not _is_class_teacher_of_student(teacher, student):
            messages.error(request, "Access Denied: You are not the class teacher for this student.")
            return redirect('portal:dashboard')

    fees = StudentFee.objects.filter(student=student).select_related('fee_structure__category')
    transactions = Transaction.objects.filter(student_fee__student=student).order_by('-date')
    
    # Fees that can still be assigned (those not already assigned)
    assigned_structure_ids = fees.values_list('fee_structure_id', flat=True)
    available_structures = FeeStructure.objects.filter(
        school=school
    ).exclude(id__in=assigned_structure_ids).select_related('category', 'grade').order_by('grade__name', 'category__name', 'term')
    
    # Determine if the current user has modification rights (Admin/Bursar or Class Teacher for this student)
    can_modify = _finance_admin(request.user)
    if not can_modify:
        teacher = getattr(request.user, 'teacher_profile', None)
        can_modify = _is_class_teacher_of_student(teacher, student)

    ledger_entries = (LedgerEntry.objects.filter(student=student)
                      .select_related('academic_term', 'recorded_by')
                      .order_by('-created_at'))
    ledger_balance = LedgerEntry.balance_for(student)

    return render(request, 'portal/finance/student_detail.html', {
        'student': student,
        'fees': fees,
        'transactions': transactions,
        'available_structures': available_structures,
        'payment_methods': Transaction.Method.choices,
        'is_admin': _finance_admin(request.user),
        'can_modify': can_modify,
        'ledger_entries': ledger_entries,
        'ledger_balance': ledger_balance,
    })

@login_required
def assign_fee_individual(request, student_id):
    """
    RESTRICTED: Admins or the student's Class Teacher can assign specific fees.
    """
    school = request.user.school
    student = get_object_or_404(Student, id=student_id, school=school)
    
    # Permission Check
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
            messages.error(request, "Access Denied: You cannot assign fees to this student.")
            return redirect('portal:dashboard')
            
    if request.method == 'POST':
        structure_id = request.POST.get('structure')
        structure = get_object_or_404(FeeStructure, id=structure_id, school=school)
        
        if not StudentFee.objects.filter(student=student, fee_structure=structure).exists():
            fee = StudentFee.objects.create(
                school=school,
                student=student,
                fee_structure=structure,
                amount_due=structure.amount,
                due_date=structure.academic_term.end_date if structure.academic_term else None,
            )
            LedgerEntry.post(
                school=school, student=student, kind=LedgerEntry.Kind.CHARGE,
                amount=fee.amount_due, source=f"student_fee:{fee.pk}",
                description=f"{structure.category.name} ({structure.term})",
                term=structure.academic_term, recorded_by=request.user,
            )
            messages.success(request, f"Assigned {structure.category.name} to {student.first_name}.")
        else:
            messages.warning(request, "This fee is already assigned to the student.")
        return redirect('portal:student_finance_detail', student_id=student.id)

    return redirect('portal:student_finance_detail', student_id=student.id)

@login_required
def finance_student_search(request):
    """Student picker for payments: browse by grade/stream or search by
    admission no., name or guardian phone."""
    if request.user.role == User.Role.PARENT or (
            request.user.role == User.Role.SUPPORT_STAFF
            and not _finance_admin(request.user)):
        return JsonResponse({'error': 'forbidden'}, status=403)
    school = request.user.school
    q = (request.GET.get('q') or '').strip()
    grade_id = request.GET.get('grade') or ''
    stream_id = request.GET.get('stream') or ''
    browsing = bool(request.GET.get('all')) or grade_id.isdigit() or stream_id.isdigit()
    results = []
    if len(q) >= 2 or browsing:
        students = Student.objects.filter(school=school, is_alumni=False)
        if grade_id.isdigit():
            students = students.filter(grade_id=int(grade_id))
        if stream_id.isdigit():
            students = students.filter(stream_id=int(stream_id))
        if len(q) >= 2:
            students = students.filter(
                Q(admission_number__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(parent_links__parent__payout_phone__icontains=q)
                | Q(parent_links__parent__username__icontains=q)
            ).distinct()
        students = list(students.select_related('grade', 'stream').order_by(
            'grade__sequence', 'grade__name', 'stream__name',
            'first_name', 'last_name')[:60])
        ids = [st.id for st in students]
        billed = {row['student']: row['s'] or Decimal('0') for row in
                  StudentFee.objects.filter(student_id__in=ids)
                  .values('student').annotate(s=Sum('amount_due'))}
        paid = {row['student']: row['s'] or Decimal('0') for row in
                StudentFee.objects.filter(student_id__in=ids)
                .values('student').annotate(s=Sum('amount_paid'))}
        for st in students:
            net = billed.get(st.id, Decimal('0')) - paid.get(st.id, Decimal('0'))
            results.append({
                'id': st.id,
                'name': f"{st.first_name} {st.last_name}",
                'admission_number': st.admission_number,
                'class': f"{st.grade.name} {st.stream.name}" if st.stream else (st.grade.name if st.grade else ''),
                'balance': float(max(net, Decimal('0'))),
                'credit': float(max(-net, Decimal('0'))),
            })
    return JsonResponse({'results': results})


@login_required
def finance_student_fees(request, student_id):
    """JSON: open invoices for the payment split form."""
    school = request.user.school
    student = get_object_or_404(Student, pk=student_id, school=school)
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
            return JsonResponse({'error': 'forbidden'}, status=403)
    fees = []
    for f in (StudentFee.objects.filter(student=student)
              .select_related('fee_structure__category')
              .exclude(status=StudentFee.Status.PAID)):
        fees.append({
            'id': f.id,
            'label': f"{f.fee_structure.category.name} ({f.fee_structure.term})",
            'due': float(f.amount_due), 'paid': float(f.amount_paid),
            'balance': float(f.balance),
        })
    return JsonResponse({
        'student': f"{student.first_name} {student.last_name}",
        'admission_number': student.admission_number,
        'fees': fees,
        'credit': float(-LedgerEntry.balance_for(student)),
    })


@login_required
@transaction.atomic
def record_payment(request):
    """Record a payment: search-first picker, split across invoices, cap at
    invoice total (excess becomes a credit on the student ledger), auto-receipt.

    RESTRICTED: Admins or the student's Class Teacher.
    """
    school = request.user.school
    is_admin = _finance_admin(request.user)

    if request.method == 'GET':
        if request.user.role == User.Role.PARENT or (
                request.user.role == User.Role.SUPPORT_STAFF and not is_admin):
            messages.error(request, "Access Denied.")
            return redirect('portal:dashboard')
        if not is_admin and not getattr(request.user, 'teacher_profile', None):
            messages.error(request, "Access Denied: Only administrators or class teachers can record payments.")
            return redirect('portal:dashboard')
        return render(request, 'portal/finance/record_payment.html', {
            'payment_methods': Transaction.Method.choices,
            'grades': GradeDefinition.objects.filter(school=school).order_by('sequence', 'name'),
            'streams': StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'),
        })

    # POST — either a split (student_id + pay_<fee_id> amounts) or a single
    # student_fee_id + amount (legacy form on the student detail page).
    student = None
    legacy_fee_id = request.POST.get('student_fee_id')
    if legacy_fee_id:
        student_fee = get_object_or_404(StudentFee, id=legacy_fee_id, school=school)
        student = student_fee.student
        payment_rows = [(student_fee, request.POST.get('amount'))]
    else:
        student = get_object_or_404(Student, id=request.POST.get('student_id'), school=school)
        payment_rows = []
        for key, value in request.POST.items():
            if key.startswith('pay_') and (value or '').strip():
                fee = get_object_or_404(StudentFee, id=int(key[4:]), school=school, student=student)
                payment_rows.append((fee, value))

    if not student:
        messages.error(request, "Choose a student first.")
        return redirect('portal:record_payment')

    if not is_admin:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
            messages.error(request, "Access Denied: You cannot record payments for this student.")
            return redirect('portal:dashboard')

    method = request.POST.get('method', Transaction.Method.CASH)
    if method not in dict(Transaction.Method.choices):
        method = Transaction.Method.CASH
    reference = (request.POST.get('reference') or '').strip()
    # M-Pesa / bank deposits start unverified until matched (blueprint lifecycle).
    verified = request.POST.get('verified', '1') == '1'
    group = uuid.uuid4().hex

    recorded = []
    total_credit = Decimal('0')
    for fee, raw in payment_rows:
        try:
            amount = Decimal(raw)
        except (TypeError, ValueError, InvalidOperation):
            continue
        if amount <= 0:  # minimum-payment validation
            messages.error(request, "Payment amounts must be greater than zero.")
            return redirect(request.POST.get('next') or reverse('portal:record_payment'))

        # Cap the applied amount at the invoice total; the overflow is carried
        # forward as a credit on the student's ledger.
        balance = max(fee.amount_due - fee.amount_paid, Decimal('0'))
        applied = min(amount, balance)
        excess = amount - applied

        txn = Transaction.objects.create(
            school=school, student_fee=fee, amount=applied, method=method,
            reference=reference, verified=verified, recorded_by=request.user,
            verified_by=request.user if verified else None,
            verified_at=timezone.now() if verified else None,
            credited_amount=excess, payment_group=group,
        )
        if verified:
            LedgerEntry.post(
                school=school, student=student, kind=LedgerEntry.Kind.PAYMENT,
                amount=applied, source=f"transaction:{txn.pk}",
                description=f"Payment — {fee.fee_structure.category.name} ({fee.fee_structure.term})",
                term=fee.fee_structure.academic_term, recorded_by=request.user,
            )
        recorded.append(txn)

        if excess > 0 and verified:
            total_credit += excess
            LedgerEntry.post(
                school=school, student=student, kind=LedgerEntry.Kind.CREDIT,
                amount=excess, source=f"transaction:{txn.pk}",
                description=f"Overpayment carried forward from {fee.fee_structure.category.name}",
                term=fee.fee_structure.academic_term, recorded_by=request.user,
            )

    if not recorded:
        messages.error(request, "Enter at least one payment amount.")
        return redirect(request.POST.get('next') or reverse('portal:record_payment'))

    total = sum(t.amount for t in recorded)
    extra = f" KES {total_credit} carried forward as credit." if total_credit else ""
    messages.success(request, f"Payment of KSH {total} recorded for {student.first_name}.{extra}")
    log_activity(
        request, f"Payment recorded: KES {total} for {student}",
        details=f"{len(recorded)} transaction(s) · {method} · ref {reference or '—'}",
        category='CREATE',
    )
    return redirect('portal:payment_receipt_group', group=group)


@login_required
def payment_receipt_group(request, group):
    """Printable receipt for every transaction recorded in one payment action."""
    school = request.user.school
    txns = (Transaction.objects.filter(school=school, payment_group=group)
            .select_related('student_fee__student', 'student_fee__fee_structure__category',
                            'recorded_by'))
    if not txns.exists():
        messages.error(request, "Receipt not found.")
        return redirect('portal:finance_dashboard')
    first = txns.first()
    if not _finance_admin(request.user):
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, first.student_fee.student):
            messages.error(request, "Access Denied.")
            return redirect('portal:dashboard')
    total = sum(t.amount for t in txns)
    return render(request, 'portal/finance/receipt.html', {
        'txns': txns,
        'student': first.student_fee.student,
        'total': total,
        'credit_total': sum(t.credited_amount for t in txns),
        'group': group,
        'branding': SchoolBranding.objects.filter(school=school).first(),
        'recorded_by': first.recorded_by,
    })


@login_required
@require_POST
def verify_transaction(request, pk):
    """Match an unverified deposit — posts the payment to the student ledger."""
    school = request.user.school
    txn = get_object_or_404(Transaction, pk=pk, school=school)
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can verify deposits.")
        return redirect('portal:dashboard')
    if txn.verified:
        messages.info(request, "This payment is already verified.")
        return redirect('portal:finance_dashboard')
    with transaction.atomic():
        txn.verified = True
        txn.verified_by = request.user
        txn.verified_at = timezone.now()
        txn.save(update_fields=['verified', 'verified_by', 'verified_at'])
        fee = StudentFee.objects.select_for_update().get(pk=txn.student_fee_id)
        fee.amount_paid += txn.amount
        fee.update_status()
        LedgerEntry.post(
            school=school, student=fee.student, kind=LedgerEntry.Kind.PAYMENT,
            amount=txn.amount, source=f"transaction:{txn.pk}",
            description=f"Verified payment — {fee.fee_structure.category.name} ({fee.fee_structure.term})",
            term=fee.fee_structure.academic_term, recorded_by=request.user,
        )
        # Carried-forward credit was held back while the deposit was pending —
        # post it now that the money is confirmed.
        if txn.credited_amount and txn.credited_amount > 0:
            LedgerEntry.post(
                school=school, student=fee.student, kind=LedgerEntry.Kind.CREDIT,
                amount=txn.credited_amount, source=f"transaction:{txn.pk}",
                description=f"Overpayment carried forward from {fee.fee_structure.category.name}",
                term=fee.fee_structure.academic_term, recorded_by=request.user,
            )
    log_activity(request, f"Deposit verified: {txn.reference or txn.pk} (KES {txn.amount})", category='UPDATE')
    messages.success(request, "Deposit verified and posted as income.")
    return redirect('portal:finance_dashboard')


@login_required
@require_POST
def reject_transaction(request, pk):
    """Discard an unverified deposit — never touched the invoice or ledger,
    so a plain delete is a clean reversal."""
    school = request.user.school
    txn = get_object_or_404(Transaction, pk=pk, school=school)
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can reject deposits.")
        return redirect('portal:dashboard')
    if txn.verified:
        messages.error(request, "Verified payments cannot be rejected — reverse them with a refund entry.")
        return redirect('portal:finance_dashboard')
    label = f"{txn.reference or txn.pk} (KES {txn.amount})"
    txn.delete()
    log_activity(request, f"Unverified deposit rejected: {label}", category='DELETE')
    messages.info(request, f"Unverified deposit {label} discarded.")
    return redirect('portal:finance_dashboard')


@login_required
def expenses_income(request):
    """Expenses & Income tab: auto-posted verified payments vs recorded expenses."""
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can view expenses and income.")
        return redirect('portal:dashboard')
    school = request.user.school

    if request.method == 'POST':
        try:
            Expense.objects.create(
                school=school,
                category=(request.POST.get('category') or 'General').strip()[:100],
                amount=Decimal(request.POST.get('amount', '0') or '0'),
                date=parse_date(request.POST.get('date') or '') or timezone.now().date(),
                vendor=(request.POST.get('vendor') or '').strip()[:150],
                note=(request.POST.get('note') or '').strip(),
                recorded_by=request.user,
            )
            log_activity(request, "Expense recorded", category='CREATE')
            messages.success(request, "Expense recorded.")
        except (ValueError, TypeError, InvalidOperation) as exc:
            messages.error(request, f"Could not save expense: {exc}")
        return redirect('portal:expenses_income')

    expenses = Expense.objects.filter(school=school)
    income_txns = (Transaction.objects.filter(school=school, verified=True)
                   .select_related('student_fee__student', 'student_fee__fee_structure__category')
                   .order_by('-date'))
    total_income = income_txns.aggregate(s=Sum('amount'))['s'] or Decimal('0')
    total_expenses = expenses.aggregate(s=Sum('amount'))['s'] or Decimal('0')
    expense_cats = (expenses.values('category').annotate(total=Sum('amount'))
                    .order_by('-total'))

    return render(request, 'portal/finance/expenses.html', {
        'expenses': expenses[:100],
        'income_txns': income_txns[:100],
        'total_income': total_income,
        'total_expenses': total_expenses,
        'net': total_income - total_expenses,
        'expense_cats': expense_cats,
    })


@login_required
@require_POST
def delete_expense(request, pk):
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')
    expense = get_object_or_404(Expense, pk=pk, school=request.user.school)
    expense.delete()
    log_activity(request, f"Expense deleted: {expense}", category='DELETE')
    messages.success(request, "Expense deleted.")
    return redirect('portal:expenses_income')


@login_required
def transport_routes(request):
    """Transport routes & rates manager — test routes are excluded from
    invoicing/sync, routes can be archived (blueprint F4/F5)."""
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied: Only administrators can manage routes.")
        return redirect('portal:dashboard')
    school = request.user.school

    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        if action == 'add':
            name = (request.POST.get('name') or '').strip()
            if name:
                route, _ = TransportRoute.objects.get_or_create(school=school, name=name)
                route.is_test = request.POST.get('is_test') == '1'
                route.save(update_fields=['is_test'])
                try:
                    one_way = Decimal(request.POST.get('one_way', '0') or '0')
                    two_way = Decimal(request.POST.get('two_way', '0') or '0')
                except InvalidOperation:
                    messages.error(request, "Route rates must be numbers.")
                    return redirect('portal:transport_routes')
                RouteRate.objects.update_or_create(
                    school=school, route=route,
                    term=(request.POST.get('term') or '').strip(),
                    defaults={'one_way': one_way, 'two_way': two_way},
                )
                log_activity(request, f"Transport route saved: {name}", category='CREATE')
                messages.success(request, f"Route '{name}' saved.")
            else:
                messages.error(request, "Route name is required.")
        return redirect('portal:transport_routes')

    routes = (TransportRoute.objects.filter(school=school)
              .prefetch_related('rates').order_by('name'))
    riders = {r['transport_route_id']: r['c'] for r in
              Student.objects.filter(school=school, transport_route__isnull=False)
              .values('transport_route_id').annotate(c=Count('id'))}
    for route in routes:
        route.rider_count = riders.get(route.id, 0)
    return render(request, 'portal/finance/routes.html', {
        'routes': routes,
        'terms': FeeStructure.objects.filter(school=school).values_list('term', flat=True).distinct(),
    })


@login_required
@require_POST
def archive_route(request, pk):
    if not _finance_admin(request.user):
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')
    route = get_object_or_404(TransportRoute, pk=pk, school=request.user.school)
    route.is_archived = not route.is_archived
    route.save(update_fields=['is_archived'])
    log_activity(
        request,
        f"Route {'archived' if route.is_archived else 'restored'}: {route.name}",
        category='UPDATE',
    )
    messages.success(request, f"Route {'archived' if route.is_archived else 'restored'}.")
    return redirect('portal:transport_routes')

@login_required
@transaction.atomic
def promote_students_view(request):
    """
    Promotion wizard.

    GET renders a mapping form: every class (grade + stream) holding active
    students gets a dropdown so the admin chooses which grade/stream its
    students are promoted into, "keep here", or "graduate to alumni".

    POST builds the plan from the submitted ``dest_<grade>_<stream>`` fields.
    When a chosen target stream still has students who are not moving out,
    the admin resolves each conflict: merge the groups, cancel that move, or
    promote the existing occupants first (step=confirm). A POST without any
    dest_* fields falls back to the legacy behaviour — every group gets its
    default next-grade destination.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can promote students.")
        return redirect('portal:dashboard')

    school = request.user.school
    grades = list(GradeDefinition.objects.filter(school=school).order_by('sequence'))
    if not grades:
        messages.warning(request, "Please define your school grades first.")
        return redirect('portal:structure')

    # A pending revert means a previous promotion run is still undoable —
    # promoting again overwrites its previous_* trail permanently.
    if Student.objects.filter(school=school, promoted_at__isnull=False).exists():
        messages.warning(
            request,
            "A previous promotion has not been reverted — running again "
            "overwrites the restore trail. Revert first if that run was a mistake.")

    all_streams = list(
        StreamDefinition.objects.filter(school=school)
        .select_related('grade')
        .order_by('grade__sequence', 'name')
    )
    streams_by_id = {s.id: s for s in all_streams}
    grades_by_id = {g.id: g for g in grades}
    grade_rank = {g.id: i for i, g in enumerate(grades)}
    current_year = timezone.now().year

    active_students = list(
        Student.objects.filter(school=school, is_alumni=False)
        .select_related('grade', 'stream')
    )
    students_by_group = defaultdict(list)
    for st in active_students:
        students_by_group[(st.grade_id or 0, st.stream_id or 0)].append(st)

    def group_label(key):
        grade = grades_by_id.get(key[0])
        stream = streams_by_id.get(key[1])
        grade_name = grade.name if grade else "No Grade"
        return f"{grade_name} — {stream.name}" if stream else grade_name

    def default_destination(grade, stream):
        """Legacy auto-promote rule -> ('stream', obj) | ('alumni'|'stay', None)."""
        idx = grade_rank.get(grade.id) if grade else None
        if idx is not None and idx + 1 < len(grades):
            next_grade = grades[idx + 1]
            target = None
            if stream:
                target = next(
                    (s for s in all_streams
                     if s.grade_id == next_grade.id and s.name.lower() == stream.name.lower()),
                    None,
                )
            if not target:
                target = next((s for s in all_streams if s.grade_id == next_grade.id), None)
            if target:
                return ('stream', target)
        return ('alumni', None)

    def apply_move(student, kind, target_stream):
        student.previous_grade = student.grade
        student.previous_stream = student.stream
        student.previous_is_alumni = student.is_alumni
        student.promoted_at = timezone.now()
        if kind == 'alumni':
            student.is_alumni = True
            student.graduation_year = current_year
            student.grade = None
            student.stream = None
        else:
            student.grade = target_stream.grade
            student.stream = target_stream
        student.save()

    def resolve_dest(value, group_key):
        """Submitted dest_* value -> ('stay'|'alumni'|'stream', stream|None); None if invalid."""
        if value == 'alumni':
            return ('alumni', None)
        if value.startswith('stream_'):
            try:
                target = streams_by_id[int(value[7:])]
            except (KeyError, ValueError):
                return None
            # Mapping a group onto the stream it already occupies means "stay".
            if target.id == group_key[1]:
                return ('stay', None)
            return ('stream', target)
        return ('stay', None)

    def render_wizard(extra=None):
        grade_options = [
            {'grade': g, 'streams': [s for s in all_streams if s.grade_id == g.id]}
            for g in grades
        ]
        group_rows = []
        unassigned_count = 0

        def sort_key(item):
            (gid, sid), _members = item
            stream = streams_by_id.get(sid)
            return (grade_rank.get(gid, 999), stream.name if stream else '', sid)

        for (gid, sid), members in sorted(students_by_group.items(), key=sort_key):
            if gid == 0 or gid not in grades_by_id:
                unassigned_count += len(members)
                continue
            kind, target = default_destination(grades_by_id[gid], streams_by_id.get(sid))
            group_rows.append({
                'key': f"{gid}_{sid}",
                'label': group_label((gid, sid)),
                'count': len(members),
                'default_kind': kind,
                'default_stream_id': target.id if target else None,
            })

        context = {
            'group_rows': group_rows,
            'grade_options': grade_options,
            'unassigned_count': unassigned_count,
            'conflicts': None,
        }
        if extra:
            context.update(extra)
        return render(request, 'portal/students/promote.html', context)

    if request.method == 'POST':
        raw_map = {k[5:]: v for k, v in request.POST.items() if k.startswith('dest_')}
        group_dest = {}
        invalid = False

        if not raw_map:
            # Legacy/auto mode: apply the default rule to every graded group.
            for key in students_by_group:
                if key[0] == 0 or key[0] not in grades_by_id:
                    continue
                group_dest[key] = default_destination(grades_by_id[key[0]], streams_by_id.get(key[1]))
        else:
            for suffix, value in raw_map.items():
                try:
                    gid, sid = (int(x) for x in suffix.split('_'))
                except ValueError:
                    continue
                if gid == 0 or (gid, sid) not in students_by_group:
                    continue
                dest = resolve_dest(value, (gid, sid))
                if dest is None:
                    invalid = True
                    break
                group_dest[(gid, sid)] = dest

        if invalid:
            messages.error(request, "One of the selected destinations is invalid. Please choose again.")
            return render_wizard()

        def stays_put(student):
            return group_dest.get(
                (student.grade_id or 0, student.stream_id or 0), ('stay', None)
            )[0] == 'stay'

        def occupants_of(stream_id):
            return [st for st in active_students if st.stream_id == stream_id and stays_put(st)]

        incoming = defaultdict(list)  # target stream id -> [source group keys]
        for key, (kind, target) in group_dest.items():
            if kind == 'stream':
                incoming[target.id].append(key)

        conflicts = []
        for tid, source_keys in incoming.items():
            occupants = occupants_of(tid)
            if occupants:
                conflicts.append({
                    'stream': streams_by_id[tid],
                    'occupant_count': len(occupants),
                    'sources': [
                        {'label': group_label(k), 'count': len(students_by_group[k])}
                        for k in source_keys
                    ],
                })

        if conflicts and request.POST.get('step') != 'confirm':
            mapping_fields = [
                (f"dest_{key[0]}_{key[1]}", f"stream_{dest[1].id}" if dest[0] == 'stream' else dest[0])
                for key, dest in group_dest.items()
            ]
            plan_rows = [
                {
                    'label': group_label(key),
                    'count': len(students_by_group[key]),
                    'destination': (
                        "🎓 Alumni" if dest[0] == 'alumni' else
                        group_label((dest[1].grade_id, dest[1].id)) if dest[0] == 'stream' else
                        "— stays —"
                    ),
                }
                for key, dest in sorted(
                    group_dest.items(),
                    key=lambda kv: (grade_rank.get(kv[0][0], 999), kv[0][1]),
                )
            ]
            return render_wizard({
                'conflicts': conflicts,
                'mapping_fields': mapping_fields,
                'plan_rows': plan_rows,
            })

        # --- Execute ------------------------------------------------------------
        resolutions = {}
        for k, v in request.POST.items():
            if k.startswith('res_'):
                try:
                    resolutions[int(k[4:])] = v
                except ValueError:
                    pass

        promoted_count = 0
        graduated_count = 0
        skipped_count = 0

        # Resolve occupied targets first so incoming groups land in vacated classes.
        for conflict in conflicts:
            tid = conflict['stream'].id
            decision = resolutions.get(tid, 'skip')
            if decision == 'skip':
                for key in incoming[tid]:
                    if group_dest.get(key, ('stay', None))[0] == 'stream':
                        skipped_count += len(students_by_group[key])
                    group_dest[key] = ('stay', None)
            elif decision == 'evict':
                for st in occupants_of(tid):
                    kind, target = default_destination(st.grade, st.stream)
                    if kind == 'stay':
                        continue
                    apply_move(st, kind, target)
                    if kind == 'alumni':
                        graduated_count += 1
                    else:
                        promoted_count += 1
            # 'merge' (or anything else): nothing to do, incoming join below.

        for key, (kind, target) in group_dest.items():
            if kind == 'stay':
                continue
            for st in students_by_group[key]:
                apply_move(st, kind, target)
                if kind == 'alumni':
                    graduated_count += 1
                else:
                    promoted_count += 1

        msg = f"Successfully promoted {promoted_count} students."
        if graduated_count > 0:
            msg += f" {graduated_count} students graduated to Alumni registry."
        if skipped_count > 0:
            msg += f" {skipped_count} students stayed put (move cancelled)."
        messages.success(request, msg + " Sawa.")
        return redirect('portal:student_list')

    return render_wizard()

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
        # Find ANY student the wizard moved — including ones who had no
        # grade/stream before (previous_* stay NULL for them).
        students = Student.objects.filter(school=school, promoted_at__isnull=False)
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
            student.promoted_at = None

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

    query = (request.GET.get('q') or '').strip()
    if query:
        alumni = alumni.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(admission_number__icontains=query)
        )

    # Get unique graduation years for filtering
    graduation_years = Student.objects.filter(school=school, is_alumni=True).values_list('graduation_year', flat=True).distinct().order_by('-graduation_year')

    return render(request, 'portal/students/alumni_list.html', {
        'alumni': alumni,
        'graduation_years': graduation_years,
        'selected_year': year_filter,
        'query': query,
    })

# ----------------------------------------------------------------------
# 13. Public Pages
# ----------------------------------------------------------------------

def landing_page(request):
    ref = request.GET.get('ref')
    if ref:
        request.session['referral_code'] = ref.upper().strip()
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

def _category_or_legacy_subjects(category, subjects):
    """Category-linked subjects UNION legacy subjects with no category links.

    Schools that joined before the grade_categories M2M existed have subjects
    linked to no category at all — they applied everywhere, so keep them in.
    """
    return subjects.filter(
        Q(grade_categories=category) | Q(grade_categories__isnull=True)
    )


LOWER_LEVEL_CATEGORY_CODES = ['KINDERGARTEN', 'LOWER_PRIMARY', 'UPPER_PRIMARY']


def _lower_level_only_subjects(school, category):
    """Subjects linked to a pre-secondary category but NOT to `category`.

    Subjects are shared across categories by name — one "English" row can carry
    both UPPER_PRIMARY and JSS links — so a plain ``exclude(grade_categories__code__in=...)``
    would wrongly drop shared subjects that legitimately belong to `category`.
    Only drop subjects that have a lower-level link and no link to `category`.
    """
    return Subject.objects.filter(
        school=school,
        grade_categories__code__in=LOWER_LEVEL_CATEGORY_CODES,
    ).exclude(grade_categories=category)


def _get_grade_valid_subject_ids(grade):
    """Return the IDs of subjects that are valid for this grade/stream page."""
    school = grade.school
    subjects = Subject.objects.filter(school=school, is_active=True).exclude(name__icontains='test')

    if grade.available_subjects.exists():
        qs = grade.available_subjects.filter(school=school, is_active=True)
    elif grade.requires_pathway:
        enabled_pathway_ids = SchoolEnabledPathway.objects.filter(
            school=school, enabled=True
        ).values_list('pathway_id', flat=True)
        pathway_subject_ids = set()
        for track in Track.objects.filter(pathway_id__in=enabled_pathway_ids):
            pathway_subject_ids.update(
                int(s) for s in (track.available_subjects or []) if str(s).isdigit()
            )
            pathway_subject_ids.update(
                int(s) for s in (track.compulsory_subjects or []) if str(s).isdigit()
            )
        if pathway_subject_ids:
            qs = subjects.filter(id__in=pathway_subject_ids)
        elif grade.category:
            qs = _category_or_legacy_subjects(grade.category, subjects)
        else:
            qs = subjects.filter(learning_stage=grade.learning_stage)
    elif grade.category:
        qs = _category_or_legacy_subjects(grade.category, subjects)
    else:
        qs = subjects.filter(learning_stage=grade.learning_stage)

    used_available = grade.available_subjects.exists()
    if not used_available and grade.category:
        # Keep subjects linked to this category plus legacy subjects that have
        # no grade_categories links at all (schools that joined before the M2M).
        qs = qs.filter(Q(grade_categories=grade.category) | Q(grade_categories__isnull=True))

    if grade.category:
        if grade.category.code == 'SS_CBC':
            qs = qs.filter(system='CBC')
            if qs.filter(learning_stage='SENIOR_SCHOOL').exists():
                qs = qs.filter(learning_stage='SENIOR_SCHOOL')
        elif grade.category.code == 'SS_844':
            qs = qs.filter(system='844')
        elif grade.category.code == 'JSS':
            qs = qs.exclude(id__in=_lower_level_only_subjects(school, grade.category))

    ids = set(qs.distinct().values_list('id', flat=True))
    if not ids:
        # Legacy schools may have subjects with no usable category/stage metadata.
        # Falling back to all school subjects is far safer than an empty set —
        # the cleanup routine below deletes assignments deemed "stale" by this list.
        ids = set(subjects.values_list('id', flat=True))
    return ids


def _grade_subject_map_key(school):
    return f'gsmap:{school.pk}'


def invalidate_grade_subject_map(school):
    """Bust the cached grade→subject map after subject/grade/category edits."""
    cache.delete(_grade_subject_map_key(school))


def _grade_subject_map(school):
    """{grade_id: [valid subject ids]} — powers grade→subject dependent
    dropdowns (paper/question/link forms, library filters, progress insights).

    Stricter than _get_grade_valid_subject_ids (which feeds the assignment
    cleanup, so it keeps its safe legacy fallback): a subject stays only when
    it is positively tagged to this grade's category, or is untagged but
    carries the matching learning_stage. Tagged-for-other-levels and
    wrong-stage subjects are dropped — unless that would empty the list.

    Cached per school for fast repeat/mobile loads (update2 §1.2); edits in
    Subject Setup or grade structure call invalidate_grade_subject_map, and
    the entry also expires on its own after 5 minutes."""
    key = _grade_subject_map_key(school)
    cached = cache.get(key)
    if cached is not None:
        return cached
    subjects = list(Subject.objects.filter(
        school=school, is_active=True).prefetch_related('grade_categories'))
    stage_by = {s.id: s.learning_stage for s in subjects}
    cats_by = {
        s.id: {c.id for c in s.grade_categories.all()} for s in subjects
    }
    out = {}
    for g in GradeDefinition.objects.filter(school=school):
        ids = _get_grade_valid_subject_ids(g)
        stage = _effective_learning_stage(g)
        cat_id = g.category_id
        narrowed = {
            sid for sid in ids
            if (cat_id in cats_by.get(sid, ()))
            or (not cats_by.get(sid) and stage_by.get(sid) == stage)
        }
        out[g.id] = sorted(narrowed if narrowed else ids)
    cache.set(key, out, 300)
    return out


def _cleanup_stale_subject_assignments(school, dry_run=False):
    """Remove subject-teacher assignments whose subject no longer belongs to the grade."""
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    valid_by_grade = {g.id: _get_grade_valid_subject_ids(g) for g in grades}
    stale_ids = []
    for a in SubjectAssignment.objects.filter(school=school).select_related('grade'):
        if a.subject_id not in valid_by_grade.get(a.grade_id, set()):
            stale_ids.append(a.id)
    if dry_run:
        return len(stale_ids)
    if stale_ids:
        SubjectAssignment.objects.filter(id__in=stale_ids).delete()
    return len(stale_ids)


@login_required
def subject_teachers_setup(request):
    school = request.user.school
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can assign subject teachers.")
        return redirect('portal:dashboard')

    # Clean up assignments for subjects that no longer belong to a grade
    _cleanup_stale_subject_assignments(school)

    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    subjects = Subject.objects.filter(school=school, is_active=True).exclude(name__icontains="test")
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    assignments = SubjectAssignment.objects.filter(school=school).select_related('teacher', 'subject', 'grade', 'stream')\
        .exclude(subject__name__icontains="test")
    
    # Group data by grade and stream for better organization
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    
    # Create a structured data format for the template
    grouped_data = {}
    for grade in grades:
        grade_streams = list(streams.filter(grade=grade))
        # Get subjects available for this specific grade
        # Priority: grade.available_subjects > pathway subjects (senior) > grade.category.subjects > subjects matching learning stage
        # For JSS, merge the explicit available_subjects (which may carry teacher assignments)
        # with any extra subjects defined in the grade category, showing the full set.
        if grade.category and grade.category.code == 'JSS':
            available_ids = list(grade.available_subjects.filter(school=school, is_active=True).values_list('id', flat=True))
            category_ids = list(_category_or_legacy_subjects(grade.category, subjects)
                                .exclude(id__in=available_ids).values_list('id', flat=True))
            combined_ids = available_ids + category_ids
            grade_subjects = subjects.filter(id__in=combined_ids)
        elif grade.available_subjects.exists():
            grade_subjects = grade.available_subjects.filter(school=school, is_active=True)
        elif grade.requires_pathway:
            # For senior secondary, restrict to subjects configured in enabled pathways/tracks
            enabled_pathway_ids = SchoolEnabledPathway.objects.filter(
                school=school, enabled=True
            ).values_list('pathway_id', flat=True)

            pathway_subject_ids = set()
            for track in Track.objects.filter(pathway_id__in=enabled_pathway_ids):
                pathway_subject_ids.update(
                    int(s) for s in (track.available_subjects or []) if str(s).isdigit()
                )
                pathway_subject_ids.update(
                    int(s) for s in (track.compulsory_subjects or []) if str(s).isdigit()
                )

            if pathway_subject_ids:
                grade_subjects = subjects.filter(id__in=pathway_subject_ids)
            elif grade.category:
                grade_subjects = _category_or_legacy_subjects(grade.category, subjects)
            else:
                grade_subjects = subjects.filter(learning_stage=grade.learning_stage)
        elif grade.category:
            grade_subjects = _category_or_legacy_subjects(grade.category, subjects)
        else:
            # Fallback to subjects matching learning stage
            grade_subjects = subjects.filter(learning_stage=grade.learning_stage)

        # Enforce that each subject actually belongs to this grade's level and curriculum.
        # When no explicit available_subjects are set, restrict to the grade's category.
        # Explicit grade.available_subjects are trusted; system-level filtering below still applies.
        used_available_subjects = grade.available_subjects.exists()
        if not used_available_subjects and grade.category:
            # Keep subjects linked to this category plus legacy subjects with no
            # grade_categories links (schools that joined before the M2M existed).
            grade_subjects = grade_subjects.filter(
                Q(grade_categories=grade.category) | Q(grade_categories__isnull=True)
            )

        if grade.category:
            if grade.category.code == 'SS_CBC':
                # Senior CBC (Grade 10-11) should only show CBE senior-level subjects
                grade_subjects = grade_subjects.filter(system='CBC')
                if grade_subjects.filter(learning_stage='SENIOR_SCHOOL').exists():
                    grade_subjects = grade_subjects.filter(learning_stage='SENIOR_SCHOOL')
            elif grade.category.code == 'SS_844':
                # Senior 8-4-4 (Form 3-4) should only show 8-4-4 subjects
                grade_subjects = grade_subjects.filter(system='844')
            elif grade.category.code == 'JSS':
                # JSS should not include kindergarten or primary subjects.
                # When subjects are not explicitly selected, also enforce CBC-only.
                grade_subjects = grade_subjects.exclude(
                    id__in=_lower_level_only_subjects(school, grade.category)
                )
                if not used_available_subjects:
                    grade_subjects = grade_subjects.filter(system='CBC')

        grade_subjects = grade_subjects.distinct()

        if not grade_subjects.exists():
            # Rescue legacy schools: if nothing matched, their subjects predate
            # the grade_categories M2M — show the uncategorized ones rather than
            # an empty grid. (A fully-categorized school keeps the empty state.)
            grade_subjects = subjects.filter(grade_categories__isnull=True)

        # Deduplicate by exact subject name (case-insensitive) within this grade.
        # Subjects like "Geography (Arts)" and "Geography (Social Science)" are kept
        # separate because their names differ. Core vs Essential Mathematics are also kept.
        seen_subjects = {}
        for subj in grade_subjects:
            key = subj.name.strip().lower()
            if key not in seen_subjects:
                seen_subjects[key] = subj
        grade_subjects = list(seen_subjects.values())

        grouped_data[grade] = {
            'streams': [],
            'subjects': grade_subjects,
            'stream_count': len(grade_streams),
        }

        # Grades without streams get a single grade-level column (stream=None)
        columns = grade_streams or [None]
        for stream in columns:
            # Get subjects assigned to this stream and collapse same-named subjects
            # to a single canonical assignment per stream.
            stream_assignment_by_name = {}
            stream_assignments = assignments.filter(stream=stream) if stream else assignments.filter(grade=grade, stream__isnull=True)
            for assignment in stream_assignments:
                name_key = assignment.subject.name.strip().lower()
                if name_key not in stream_assignment_by_name:
                    canonical = seen_subjects.get(name_key)
                    if canonical:
                        stream_assignment_by_name[canonical.id] = assignment

            grouped_data[grade]['streams'].append({
                'stream': stream,
                'key': str(stream.id) if stream else f'g{grade.id}',
                'assignments': stream_assignment_by_name
            })

    # Build a mapping from (grade_id, name) to canonical subject id for the JS
    subject_name_canonical_by_grade = {}
    for grade, grade_data in grouped_data.items():
        for subj in grade_data['subjects']:
            subject_name_canonical_by_grade[(grade.id, subj.name.strip().lower())] = subj.id

    for assignment in assignments:
        canonical_id = subject_name_canonical_by_grade.get(
            (assignment.grade_id, assignment.subject.name.strip().lower()),
            assignment.subject_id
        )
        assignment.canonical_subject_id = canonical_id

    # Summary counts for learning areas shown on the page
    total_learning_areas = 0
    assigned_learning_areas = 0
    for grade, grade_data in grouped_data.items():
        stream_count = len(grade_data['streams'])
        subject_ids = set(s.id for s in grade_data['subjects'])
        total_learning_areas += stream_count * len(subject_ids)
        for stream_data in grade_data['streams']:
            assigned_learning_areas += len([aid for aid in stream_data['assignments'] if aid in subject_ids])
    unassigned_learning_areas = total_learning_areas - assigned_learning_areas

    # Impact info for the quick-delete warning: how many teacher assignments
    # and student marks would be removed along with each subject, plus whether
    # the subject is a standard curriculum subject (unchecked on delete) or a
    # school-created custom one (permanently deleted).
    subjects_by_id = {
        s.id: s for gd in grouped_data.values() for s in gd['subjects']
    }
    all_subject_ids = set(subjects_by_id)
    assign_counts = dict(
        SubjectAssignment.objects.filter(subject_id__in=all_subject_ids)
        .values_list('subject_id').annotate(c=Count('id'))
    )
    mark_counts = dict(
        Mark.objects.filter(subject_id__in=all_subject_ids)
        .values_list('subject_id').annotate(c=Count('id'))
    )
    subject_impact = {
        sid: {
            'assignments': assign_counts.get(sid, 0),
            'marks': mark_counts.get(sid, 0),
            'standard': subjects_by_id[sid].name.strip().lower() in PREDEFINED_SUBJECT_NAMES,
        }
        for sid in all_subject_ids
    }

    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        subject_id = request.POST.get('subject_id')
        stream_id = request.POST.get('stream_id')
        lessons_per_week = _parse_int(request.POST.get('lessons_per_week'), 1) or 1
        double_lessons_per_week = _parse_int(request.POST.get('double_lessons_per_week'), 0)
        
        if double_lessons_per_week > lessons_per_week // 2:
            messages.error(request, "Double lessons per week cannot exceed half of total lessons per week.")
            return redirect('portal:subject_teachers_setup')
        
        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        stream = None
        if stream_id:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            grade = stream.grade
        else:
            grade = get_object_or_404(GradeDefinition, id=request.POST.get('grade_id') or 0, school=school)

        if subject.id not in _get_grade_valid_subject_ids(grade):
            messages.error(request, f"{subject.name} is not a valid subject for {grade.name}.")
            return redirect('portal:subject_teachers_setup')

        # Create or update the assignment, replacing any existing teacher for this subject/stream
        _, created = SubjectAssignment.objects.update_or_create(
            subject=subject,
            grade=grade,
            stream=stream,
            school=school,
            defaults={
                'teacher': teacher,
                'lessons_per_week': lessons_per_week,
                'double_lessons_per_week': double_lessons_per_week,
            }
        )
        target = f"{grade.name} {stream.name}" if stream else grade.name
        if created:
            messages.success(request, f"Assigned {teacher.first_name} to {subject.name} in {target}")
        else:
            messages.success(request, f"Updated {subject.name} in {target}: teacher is now {teacher.first_name}")
        return redirect('portal:subject_teachers_setup')
        
    return render(request, 'portal/reports/subject_teachers.html', {
        'teachers': teachers,
        'subjects': subjects,
        'streams': streams,
        'assignments': assignments,
        'grouped_data': grouped_data,
        'grades': grades,
        'total_learning_areas': total_learning_areas,
        'assigned_learning_areas': assigned_learning_areas,
        'unassigned_learning_areas': unassigned_learning_areas,
        'subject_impact': json.dumps(subject_impact),
    })

@login_required
@require_POST
def delete_subject_teacher(request, assignment_id):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can remove subject teacher assignments.")
        return redirect('portal:dashboard')
    assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=request.user.school)
    log_activity(request, f"Removed subject assignment: {assignment.subject.name} -> {assignment.teacher}", category='DELETE')
    assignment.delete()
    messages.success(request, "Subject assignment removed.")
    return redirect('portal:subject_teachers_setup')

@login_required
def save_subject_assignment_async(request):
    """
    AJAX endpoint for saving subject teacher assignments asynchronously.
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access Denied'}, status=403)

    try:
        import json
        data = json.loads(request.body)
        teacher_id = data.get('teacher_id')
        subject_id = data.get('subject_id')
        stream_id = data.get('stream_id')
        lessons_per_week = int(data.get('lessons_per_week', 1))
        double_lessons_per_week = int(data.get('double_lessons_per_week', 0))

        if double_lessons_per_week > lessons_per_week // 2:
            return JsonResponse({
                'success': False,
                'error': 'Double lessons per week cannot exceed half of total lessons per week.'
            }, status=400)
        
        school = request.user.school
        
        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        stream = None
        if stream_id:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            grade = stream.grade
        else:
            grade = get_object_or_404(GradeDefinition, id=data.get('grade_id') or 0, school=school)

        valid_subject_ids = _get_grade_valid_subject_ids(grade)
        if subject.id not in valid_subject_ids:
            return JsonResponse({
                'success': False,
                'error': f'{subject.name} is not a valid subject for {grade.name}.'
            }, status=400)

        # Default to the stream's own room if one isn't already set
        room = _default_room(school, stream=stream, grade=grade)

        # Create or update the assignment, replacing any existing teacher for this subject/stream
        assignment, created = SubjectAssignment.objects.update_or_create(
            subject=subject,
            grade=grade,
            stream=stream,
            school=school,
            defaults={
                'teacher': teacher,
                'lessons_per_week': lessons_per_week,
                'double_lessons_per_week': double_lessons_per_week,
            }
        )

        if created or not assignment.room:
            assignment.room = room
            assignment.save()

        target = f"{grade.name} {stream.name}" if stream else grade.name
        message = f"Assigned {teacher.first_name} to {subject.name} in {target}"
        if not created:
            message = f"Updated assignment: {teacher.first_name} now teaches {subject.name} in {target}"
        
        return JsonResponse({
            'success': True,
            'message': message,
            'assignment_id': assignment.id,
            'created': created
        })
        
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

@login_required
def delete_subject_assignment_async(request, assignment_id):
    """
    AJAX endpoint for deleting subject teacher assignments asynchronously.
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access Denied'}, status=403)

    try:
        assignment = get_object_or_404(SubjectAssignment, id=assignment_id, school=request.user.school)
        log_activity(request, f"Removed subject assignment: {assignment.subject.name} -> {assignment.teacher}", category='DELETE')
        assignment.delete()
        
        return JsonResponse({
            'success': True,
            'message': "Subject assignment removed successfully"
        })
        
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

# --- TIMETABLE CONFIGURATION VIEWS ---

@login_required
def bulk_upload_subject_teachers(request):
    """Bulk upload subject-teacher assignments from a JSON payload with fuzzy matching and confirmation."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    school = request.user.school
    summary = None
    errors = []
    preview_rows = []
    json_payload = ''

    if request.method == 'POST':
        # Client-side matching has produced a confirmed, pre-matched payload
        matched_payload = request.POST.get('matched_assignments', '')
        if request.POST.get('confirmed') and matched_payload:
            try:
                assignments = json.loads(matched_payload)
                if not isinstance(assignments, list):
                    assignments = [assignments]
                created_count = 0
                updated_count = 0
                errors_count = 0
                for item in assignments:
                    try:
                        teacher = TeacherProfile.objects.filter(id=int(item.get('teacher_id') or 0), school=school).first()
                        subject = Subject.objects.filter(id=int(item.get('subject_id') or 0), school=school).first()
                        grade = GradeDefinition.objects.filter(id=int(item.get('grade_id') or 0), school=school).first()
                        stream_id_raw = item.get('stream_id')
                        stream = StreamDefinition.objects.filter(id=int(stream_id_raw or 0), grade=grade, school=school).first() if stream_id_raw else None
                        if not (teacher and subject and grade) or (stream_id_raw and not stream):
                            errors_count += 1
                            continue
                        if subject.id not in _get_grade_valid_subject_ids(grade):
                            errors_count += 1
                            continue
                        try:
                            lessons = int(item.get('lessons_per_week', 1) or 1)
                        except (ValueError, TypeError):
                            lessons = 1
                        try:
                            double = int(item.get('double_lessons_per_week', 0) or 0)
                        except (ValueError, TypeError):
                            double = 0
                        if double > lessons // 2:
                            double = lessons // 2
                        room = _default_room(school, stream=stream, grade=grade)
                        assignment, created = SubjectAssignment.objects.update_or_create(
                            subject=subject,
                            grade=grade,
                            stream=stream,
                            school=school,
                            defaults={
                                'teacher': teacher,
                                'lessons_per_week': lessons,
                                'double_lessons_per_week': double,
                            }
                        )
                        if room:
                            assignment.room = room
                            assignment.save(update_fields=['room'])
                        if created:
                            created_count += 1
                        else:
                            updated_count += 1
                    except Exception:
                        errors_count += 1
                summary = {
                    'created': created_count,
                    'updated': updated_count,
                    'total': created_count + updated_count,
                    'errors_count': errors_count,
                }
            except (json.JSONDecodeError, ValueError) as e:
                errors.append(f'Invalid matched assignments. {e}')

        if not request.POST.get('confirmed'):
            json_payload = request.POST.get('json_payload', '')
            try:
                data = _extract_json(json_payload)
            except (json.JSONDecodeError, ValueError) as e:
                errors.append(f'Invalid JSON. {e}')
                data = []

        if not request.POST.get('confirmed') and not errors:
            assignments = data if isinstance(data, list) else data.get('assignments', [])
            school_grade_names = list(GradeDefinition.objects.filter(school=school).values_list('name', flat=True))

            # Normalize the payload: support the AI flat format
            # (teacher_name, subject_name, grade_name, stream_name), the per-teacher
            # format (first_name/second_name, grade/stream, subjects), and also
            # combined class/grade+stream strings like "Grade 9 West".
            normalized = []
            for item in assignments:
                teacher_name = str(item.get('teacher_name') or f"{item.get('first_name', '')} {item.get('second_name', '')}".strip())
                raw_grade = item.get('grade_name') or item.get('grade') or ''
                raw_stream = item.get('stream_name') or item.get('stream') or ''
                class_value = item.get('class') or item.get('class_name') or ''

                # Smart combined grade/stream parsing
                if class_value:
                    raw_grade, raw_stream = _split_combined_grade_stream(school_grade_names, class_value)

                if raw_stream:
                    maybe_grade, maybe_stream = _split_combined_grade_stream(school_grade_names, raw_stream)
                    if maybe_grade and not raw_grade:
                        raw_grade = maybe_grade
                    if maybe_stream:
                        raw_stream = maybe_stream

                if raw_grade:
                    maybe_grade, maybe_stream = _split_combined_grade_stream(school_grade_names, raw_grade)
                    raw_grade = maybe_grade
                    if maybe_stream and not raw_stream:
                        raw_stream = maybe_stream

                grade_name = raw_grade
                stream_name = raw_stream
                lessons = item.get('lessons_per_week', 1)
                double = item.get('double_lessons_per_week', 0)
                subjects = item.get('subjects')
                if isinstance(subjects, list):
                    for sub in subjects:
                        if isinstance(sub, dict):
                            normalized.append({
                                'teacher_name': teacher_name,
                                'subject_name': sub.get('subject_name') or sub.get('name'),
                                'grade_name': grade_name,
                                'stream_name': stream_name,
                                'lessons_per_week': sub.get('lessons_per_week', lessons),
                                'double_lessons_per_week': sub.get('double_lessons_per_week', double),
                            })
                        else:
                            normalized.append({
                                'teacher_name': teacher_name,
                                'subject_name': sub,
                                'grade_name': grade_name,
                                'stream_name': stream_name,
                                'lessons_per_week': lessons,
                                'double_lessons_per_week': double,
                            })
                else:
                    if not item.get('teacher_name'):
                        item['teacher_name'] = teacher_name
                    if not item.get('grade_name'):
                        item['grade_name'] = grade_name
                    if not item.get('stream_name'):
                        item['stream_name'] = stream_name
                    normalized.append(item)
            assignments = normalized

            if request.POST.get('confirmed'):
                created_count = 0
                updated_count = 0
                for item in assignments:
                    try:
                        grade, _ = _fuzzy_grade(school, item)
                        valid_subject_ids = _get_grade_valid_subject_ids(grade) if grade else None
                        teacher, _ = _fuzzy_teacher(school, item)
                        subject, _ = _fuzzy_subject(school, item, valid_subject_ids)
                        stream, _ = _fuzzy_stream(school, item, grade)
                        if not (teacher and subject and grade):
                            continue
                        if (item.get('stream_name') or item.get('stream_id')) and not stream:
                            continue

                        # Default to sensible values instead of refusing the whole row
                        try:
                            lessons = int(item.get('lessons_per_week', 1) or 1)
                        except (ValueError, TypeError):
                            lessons = 1

                        try:
                            double = int(item.get('double_lessons_per_week', 0) or 0)
                        except (ValueError, TypeError):
                            double = 0

                        if double > lessons // 2:
                            double = lessons // 2

                        room = _default_room(school, stream=stream, grade=grade)
                        assignment, created = SubjectAssignment.objects.update_or_create(
                            subject=subject,
                            grade=grade,
                            stream=stream,
                            school=school,
                            defaults={
                                'teacher': teacher,
                                'lessons_per_week': lessons,
                                'double_lessons_per_week': double,
                            }
                        )
                        if room:
                            assignment.room = room
                            assignment.save(update_fields=['room'])
                        if created:
                            created_count += 1
                        else:
                            updated_count += 1
                    except Exception:
                        continue
                summary = {
                    'created': created_count,
                    'updated': updated_count,
                    'total': created_count + updated_count,
                    'errors_count': 0,
                }
            else:
                for idx, item in enumerate(assignments, start=1):
                    row_errors = []
                    teacher = None
                    teacher_display = None
                    subject = None
                    subject_display = None
                    grade = None
                    grade_display = None
                    stream = None
                    stream_display = None
                    lessons = 1
                    double = 0

                    # Match grade first so we can restrict subject matching to that grade's valid subjects
                    try:
                        grade, grade_display = _fuzzy_grade(school, item)
                    except Exception as e:
                        row_errors.append(f'grade error: {e}')

                    try:
                        stream, stream_display = _fuzzy_stream(school, item, grade)
                    except Exception as e:
                        row_errors.append(f'stream error: {e}')

                    try:
                        teacher, teacher_display = _fuzzy_teacher(school, item)
                    except Exception as e:
                        row_errors.append(f'teacher error: {e}')

                    valid_subject_ids = _get_grade_valid_subject_ids(grade) if grade else None
                    try:
                        subject, subject_display = _fuzzy_subject(school, item, valid_subject_ids)
                    except Exception as e:
                        row_errors.append(f'subject error: {e}')

                    if not teacher:
                        row_errors.append(f'teacher not found: {item.get("teacher_name") or item.get("teacher_id")}')
                    if not subject:
                        row_errors.append(f'subject not found: {item.get("subject_name") or item.get("subject_id")}')
                    if not grade:
                        row_errors.append(f'grade not found: {item.get("grade_name")}')
                    stream_requested = bool(item.get('stream_name') or item.get('stream_id'))
                    if stream_requested and not stream:
                        row_errors.append(f'stream not found: {item.get("stream_name") or item.get("stream_id")}')

                    try:
                        lessons = int(item.get('lessons_per_week', 1) or 1)
                    except (ValueError, TypeError):
                        row_errors.append('lessons_per_week must be a number; defaulted to 1')

                    try:
                        double = int(item.get('double_lessons_per_week', 0) or 0)
                    except (ValueError, TypeError):
                        row_errors.append('double_lessons_per_week must be a number; defaulted to 0')

                    if double > lessons // 2:
                        row_errors.append('double lessons cannot exceed half of total lessons')

                    preview_rows.append({
                        'row': idx,
                        'teacher_in': item.get('teacher_name') or item.get('teacher_id') or '',
                        'teacher_match': teacher_display or '—',
                        'teacher_ok': bool(teacher),
                        'subject_in': item.get('subject_name') or item.get('subject_id') or '',
                        'subject_match': subject_display or '—',
                        'subject_ok': bool(subject),
                        'grade_in': item.get('grade_name') or item.get('grade_id') or '',
                        'grade_match': grade_display or '—',
                        'grade_ok': bool(grade),
                        'stream_in': item.get('stream_name') or item.get('stream_id') or '',
                        'stream_match': stream_display or ('Whole grade' if grade else '—'),
                        'stream_ok': bool(stream) or not stream_requested,
                        'lessons_per_week': lessons,
                        'double_lessons_per_week': double,
                        'errors': row_errors,
                        'valid': not row_errors,
                    })

    teachers_qs = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    teachers_data = json.dumps([{'id': t.id, 'name': f'{t.first_name} {t.last_name}'.strip()} for t in teachers_qs])
    subjects_data = json.dumps([{'id': s.id, 'name': s.name} for s in Subject.objects.filter(school=school).exclude(name__icontains='test')])
    grades_data = json.dumps([{'id': g.id, 'name': g.name} for g in GradeDefinition.objects.filter(school=school).order_by('name')])
    streams_data = json.dumps([{'id': s.id, 'name': s.name, 'grade_id': s.grade_id} for s in StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__name', 'name')])
    grade_valid_data = json.dumps({g.id: list(_get_grade_valid_subject_ids(g)) for g in GradeDefinition.objects.filter(school=school)})

    return render(request, 'portal/reports/subject_teachers_bulk.html', {
        'summary': summary,
        'errors': errors,
        'preview_rows': preview_rows,
        'json_payload': json_payload,
        'teachers_data': teachers_data,
        'subjects_data': subjects_data,
        'grades_data': grades_data,
        'streams_data': streams_data,
        'grade_valid_data': grade_valid_data,
    })


def _default_room(school, stream=None, grade=None):
    grade = grade or (stream.grade if stream else None)
    room = None
    if stream:
        room = Room.objects.filter(school=school, name=f'{grade.name} {stream.name}').first()
    if not room and grade:
        room = Room.objects.filter(school=school, name=grade.name).first()
    if not room:
        room = Room.objects.filter(school=school).first()
    return room


def _split_combined_grade_stream(grade_names, value):
    """Split strings like 'Grade 9 West' or 'Form 3 South' into (grade, stream)."""
    if not value or not isinstance(value, str):
        return '', ''
    value = value.strip()
    for g in sorted(grade_names, key=len, reverse=True):
        if value.lower().startswith(g.lower()):
            remainder = value[len(g):].strip()
            return g, remainder
    return '', value


def _extract_json(text):
    """Extract and parse a JSON array/object from text that may have surrounding prose."""
    text = text.strip()
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass

    start = -1
    for i, ch in enumerate(text):
        if ch in ('[', '{'):
            start = i
            break
    if start == -1:
        raise json.JSONDecodeError('No JSON object or array found in the pasted text.', text, 0)

    open_ch = text[start]
    close_ch = ']' if open_ch == '[' else '}'
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == '\\' and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i+1])

    raise json.JSONDecodeError('Unterminated JSON structure in the pasted text.', text, start)


def _fuzzy_teacher(school, item):
    if item.get('teacher_id'):
        obj = TeacherProfile.objects.filter(id=int(item['teacher_id']), school=school).first()
        return (obj, f'{obj.first_name} {obj.last_name}' if obj else None)
    name = str(item.get('teacher_name', '')).strip().lower()
    if not name:
        return (None, None)
    qs = TeacherProfile.objects.filter(school=school)
    display_map = {f'{t.first_name} {t.last_name}'.lower(): t for t in qs}
    matches = get_close_matches(name, display_map.keys(), n=1, cutoff=0.5)
    if matches:
        obj = display_map[matches[0]]
        return (obj, f'{obj.first_name} {obj.last_name}')
    return (None, None)


def _fuzzy_subject(school, item, valid_subject_ids=None):
    if item.get('subject_id'):
        obj = Subject.objects.filter(id=int(item['subject_id']), school=school).first()
        if obj and valid_subject_ids is not None and obj.id not in valid_subject_ids:
            return (None, None)
        return (obj, obj.name if obj else None)
    name = str(item.get('subject_name', '')).strip().lower()
    if not name:
        return (None, None)
    qs = Subject.objects.filter(school=school)
    if valid_subject_ids is not None:
        qs = qs.filter(id__in=valid_subject_ids)
    display_map = {s.name.lower(): s for s in qs}
    matches = get_close_matches(name, display_map.keys(), n=1, cutoff=0.5)
    if matches:
        obj = display_map[matches[0]]
        return (obj, obj.name)
    return (None, None)


def _fuzzy_grade(school, item):
    if item.get('grade_id'):
        obj = GradeDefinition.objects.filter(id=int(item['grade_id']), school=school).first()
        return (obj, obj.name if obj else None)
    name = str(item.get('grade_name', '')).strip().lower()
    if not name:
        return (None, None)
    qs = GradeDefinition.objects.filter(school=school)
    display_map = {g.name.lower(): g for g in qs}
    matches = get_close_matches(name, display_map.keys(), n=1, cutoff=0.5)
    if matches:
        obj = display_map[matches[0]]
        return (obj, obj.name)
    return (None, None)


def _fuzzy_stream(school, item, grade_obj):
    if item.get('stream_id'):
        obj = StreamDefinition.objects.filter(id=int(item['stream_id']), school=school).first()
        return (obj, obj.name if obj else None)
    if not grade_obj:
        return (None, None)
    name = str(item.get('stream_name', '')).strip().lower()
    if not name:
        return (None, None)
    qs = StreamDefinition.objects.filter(school=school, grade=grade_obj)
    display_map = {s.name.lower(): s for s in qs}
    matches = get_close_matches(name, display_map.keys(), n=1, cutoff=0.5)
    if matches:
        obj = display_map[matches[0]]
        return (obj, obj.name)
    return (None, None)


@admin_required
def time_allocations(request):
    """Admin screen to edit lesson (time) allocations per subject/stream."""
    school = request.user.school

    if request.method == 'POST':
        has_error = False
        for key in request.POST:
            if key.startswith('lessons_'):
                try:
                    assignment_id = int(key.split('_')[1])
                    lessons = _parse_int(request.POST.get(key), 1) or 1
                    double = _parse_int(request.POST.get(f'double_{assignment_id}'), 0)
                except (ValueError, IndexError):
                    continue

                if double > lessons // 2:
                    messages.error(
                        request,
                        'Double lessons per week cannot exceed half of total lessons per week.'
                    )
                    has_error = True
                    break

                SubjectAssignment.objects.filter(id=assignment_id, school=school).update(
                    lessons_per_week=lessons,
                    double_lessons_per_week=double
                )

        if not has_error:
            messages.success(request, 'Time allocations updated successfully.')
        return redirect('portal:time_allocations')

    from collections import defaultdict

    assignments = list(SubjectAssignment.objects.filter(school=school).select_related(
        'teacher', 'subject', 'grade'
    ).order_by('grade__sequence', 'stream__name', 'subject__name'))

    assignments_by_column = defaultdict(list)
    for a in assignments:
        assignments_by_column[(a.grade_id, a.stream_id)].append(a)

    grade_defs = list(GradeDefinition.objects.filter(school=school).select_related('category').order_by('sequence'))
    streams_by_grade = defaultdict(list)
    for s in StreamDefinition.objects.filter(school=school).select_related('grade').order_by('name'):
        streams_by_grade[s.grade_id].append(s)

    subjects_by_category = defaultdict(list)
    for subject in Subject.objects.filter(school=school).prefetch_related('grade_categories').order_by('name'):
        for category in subject.grade_categories.all():
            subjects_by_category[category.id].append(subject)

    senior_enabled_subject_ids = set()
    enabled_pathway_ids = SchoolEnabledPathway.objects.filter(school=school, enabled=True).values_list('pathway', flat=True)
    for track in Track.objects.filter(pathway_id__in=enabled_pathway_ids):
        senior_enabled_subject_ids.update(track.available_subjects or [])
        senior_enabled_subject_ids.update(track.compulsory_subjects or [])

    grades = []
    for grade in grade_defs:
        grades.append({'name': grade.name, 'streams': [], 'total_lessons': 0, 'total_doubles': 0})
        # Grades without streams get a single grade-level column (stream=None)
        columns = streams_by_grade.get(grade.id) or [None]
        for stream in columns:
            column_key = (grade.id, stream.id if stream else None)
            relevant_subjects = list(subjects_by_category.get(grade.category_id, []))
            stream_assignments = {a.subject.id: a for a in assignments_by_column.get(column_key, [])}
            for a in assignments_by_column.get(column_key, []):
                if a.subject_id not in {s.id for s in relevant_subjects}:
                    relevant_subjects.append(a.subject)

            if grade.requires_pathway and senior_enabled_subject_ids:
                relevant_subjects = [
                    s for s in relevant_subjects
                    if s.id in senior_enabled_subject_ids or s.id in stream_assignments
                ]

            subjects_list = []
            for subject in relevant_subjects:
                a = stream_assignments.get(subject.id)
                double_instances = []
                if a and a.double_lessons_per_week >= 1:
                    existing = {dr.instance: dr for dr in DoubleLessonRoom.objects.filter(subject_assignment=a)}
                    for i in range(1, a.double_lessons_per_week + 1):
                        dr = existing.get(i)
                        if not dr:
                            dr = DoubleLessonRoom.objects.create(
                                school=school,
                                subject_assignment=a,
                                instance=i
                            )
                        if not dr.room_id:
                            default = _default_room(school, stream=stream, grade=grade)
                            if default:
                                dr.room = default
                                dr.save()
                        double_instances.append({'instance': i, 'room_id': dr.room_id, 'double_id': dr.id})
                subjects_list.append({
                    'subject': subject,
                    'assignment': a,
                    'double_instances': double_instances
                })
            total_lessons = sum(item['assignment'].lessons_per_week for item in subjects_list if item['assignment'])
            total_doubles = sum(item['assignment'].double_lessons_per_week for item in subjects_list if item['assignment'])
            grades[-1]['total_lessons'] += total_lessons
            grades[-1]['total_doubles'] += total_doubles
            grades[-1]['streams'].append({
                'name': stream.name if stream else 'Whole Grade',
                'id': stream.id if stream else None,
                'subjects': subjects_list,
                'total_lessons': total_lessons,
                'total_doubles': total_doubles,
            })

    rooms = list(Room.objects.filter(school=school))

    return render(request, 'portal/timetable/time_allocations.html', {
        'assignments': assignments,
        'grades': grades,
        'rooms': rooms,
        'school': school,
    })


@admin_required
@require_POST
def save_assignment_room(request):
    school = request.user.school
    try:
        double_id = _parse_int(request.POST.get('double_id'), 0)
        room_id = request.POST.get('room_id', '').strip()
        dr = DoubleLessonRoom.objects.select_related('subject_assignment').get(
            id=double_id, subject_assignment__school=school
        )
        if room_id:
            room = Room.objects.get(id=int(room_id), school=school)
            dr.room = room
        else:
            dr.room = None
        dr.save()
        return JsonResponse({'success': True})
    except (ValueError, DoubleLessonRoom.DoesNotExist):
        return JsonResponse({'success': False, 'error': f'Entry not found for id {request.POST.get("double_id")}'}, status=404)
    except Room.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Room not found'}, status=404)
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=500)


@admin_required
@require_POST
def save_time_allocation(request):
    """Save a single subject's lesson and double-lesson allocation via AJAX."""
    school = request.user.school
    try:
        assignment_id = _parse_int(request.POST.get('assignment_id'), 0)
        lessons = _parse_int(request.POST.get('lessons'), 1) or 1
        double = _parse_int(request.POST.get('double'), 0)
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'error': 'Invalid input.'}, status=400)

    if double > lessons // 2:
        return JsonResponse({
            'success': False,
            'error': 'Double lessons per week cannot exceed half of total lessons per week.'
        }, status=400)

    updated = SubjectAssignment.objects.filter(id=assignment_id, school=school).update(
        lessons_per_week=lessons,
        double_lessons_per_week=double
    )

    if not updated:
        return JsonResponse({'success': False, 'error': 'Assignment not found.'}, status=404)

    return JsonResponse({'success': True})


def _effective_learning_stage(grade):
    """Recompute the learning stage from the grade name/category."""
    name = (grade.name or '').strip().lower()
    stage = None
    pp_match = re.match(r'^(pp|pre-primary)\s*(1|2)$', name, re.IGNORECASE)
    grade_match = re.match(r'^grade\s*(\d+)', name, re.IGNORECASE)
    form_match = re.match(r'^form\s*(\d+)', name, re.IGNORECASE)

    if pp_match:
        stage = LearningStage.KINDERGARTEN
    elif grade_match:
        number = int(grade_match.group(1))
        if 1 <= number <= 6:
            stage = LearningStage.PRIMARY
        elif 7 <= number <= 9:
            stage = LearningStage.JUNIOR_SCHOOL
        elif 10 <= number <= 12:
            stage = LearningStage.SENIOR_SCHOOL
    elif form_match:
        number = int(form_match.group(1))
        if 1 <= number <= 4:
            stage = LearningStage.SENIOR_SCHOOL

    if stage is None and grade.category:
        if grade.category.code == 'KINDERGARTEN':
            stage = LearningStage.KINDERGARTEN
        elif grade.category.code in ['LOWER_PRIMARY', 'UPPER_PRIMARY']:
            stage = LearningStage.PRIMARY
        elif grade.category.code == 'JSS':
            stage = LearningStage.JUNIOR_SCHOOL
        elif grade.category.code in ['SS_CBC', 'SS_844']:
            stage = LearningStage.SENIOR_SCHOOL

    if stage is None:
        stage = LearningStage.PRIMARY
    return stage


def _subject_color(i):
    """Return a distinct, vivid colour for index i."""
    hue = (i * 137.508) % 360
    r, g, b = colorsys.hsv_to_rgb(hue / 360, 0.75, 0.85)
    return '#{:02x}{:02x}{:02x}'.format(int(r * 255), int(g * 255), int(b * 255))


@admin_required
def timetable_settings(request):
    """Admin screen to manage Rooms, Periods and Teacher Availability for the current school."""
    school = request.user.school

    # Auto-generate rooms if none exist yet and the school has grades or streams
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    grades = GradeDefinition.objects.filter(school=school)
    if not Room.objects.filter(school=school).exists() and (streams.exists() or grades.exists()):
        if streams.exists():
            for stream in streams:
                Room.objects.get_or_create(
                    school=school,
                    name=f"{stream.grade.name} {stream.name}",
                    defaults={'capacity': 40, 'is_lab': False}
                )
        else:
            for grade in grades:
                Room.objects.get_or_create(
                    school=school,
                    name=grade.name,
                    defaults={'capacity': 40, 'is_lab': False}
                )

    rooms = Room.objects.filter(school=school).order_by('name')
    periods = Period.objects.filter(school=school).order_by('learning_stage', 'period_group', 'sequence', 'start_time')

    periods_by_stage = {}
    for stage, _ in LearningStage.choices:
        periods_by_stage[stage] = periods.filter(learning_stage=stage)

    teachers_by_stage = {}
    categorized_seen = set()
    uncategorized = []
    uncategorized_seen = set()
    for assignment in SubjectAssignment.objects.filter(school=school).select_related('teacher', 'grade'):
        teacher = assignment.teacher
        if not teacher.assigned_level:
            if teacher.id not in uncategorized_seen:
                uncategorized_seen.add(teacher.id)
                uncategorized.append({
                    'id': teacher.id,
                    'name': f'{teacher.first_name} {teacher.last_name}',
                })
            continue
        stage = teacher.assigned_level
        teachers_by_stage.setdefault(stage, [])
        if teacher.id not in categorized_seen:
            categorized_seen.add(teacher.id)
            teachers_by_stage[stage].append({
                'id': teacher.id,
                'name': f'{teacher.first_name} {teacher.last_name}',
            })
    for stage in teachers_by_stage:
        teachers_by_stage[stage].sort(key=lambda t: t['name'])
    uncategorized.sort(key=lambda t: t['name'])

    availability_by_stage = {}
    for av in TeacherAvailability.objects.filter(school=school).select_related('teacher', 'period'):
        availability_by_stage.setdefault(av.period.learning_stage, []).append(av)
    for stage in availability_by_stage:
        availability_by_stage[stage].sort(key=lambda a: (a.teacher.first_name, a.teacher.last_name, a.day, a.period.start_time))

    needs_level_teacher = None
    if request.GET.get('needs_level'):
        needs_level_teacher = TeacherProfile.objects.filter(school=school, id=request.GET.get('needs_level')).first()

    streams = StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name')
    streams_by_stage = {}
    for s in streams:
        stage = _effective_learning_stage(s.grade)
        streams_by_stage.setdefault(stage, []).append({'id': s.id, 'name': f'{s.grade.name} - {s.name}'})
    for stage in streams_by_stage:
        streams_by_stage[stage].sort(key=lambda x: x['name'])

    seen_subjects = {}
    for assignment in SubjectAssignment.objects.filter(school=school).select_related('stream', 'subject'):
        stream_subjects = seen_subjects.setdefault(assignment.stream_id, {})
        if assignment.subject_id not in stream_subjects:
            stream_subjects[assignment.subject_id] = {'id': assignment.subject_id, 'name': assignment.subject.name}
    subjects_by_stream = {k: sorted(list(v.values()), key=lambda s: s['name']) for k, v in seen_subjects.items()}

    subject_constraints_by_stage = {}
    for c in SubjectConstraint.objects.filter(school=school).select_related('stream__grade', 'subject', 'period'):
        stage = _effective_learning_stage(c.stream.grade)
        subject_constraints_by_stage.setdefault(stage, []).append(c)
    for stage in subject_constraints_by_stage:
        subject_constraints_by_stage[stage].sort(key=lambda c: (c.subject.name, c.period.start_time))

    return render(request, 'portal/timetable_settings.html', {
        'rooms': rooms,
        'periods': periods,
        'periods_by_stage': periods_by_stage,
        'teachers_by_stage': teachers_by_stage,
        'availability_by_stage': availability_by_stage,
        'uncategorized_teachers': uncategorized,
        'needs_level_teacher': needs_level_teacher,
        'learning_stages': LearningStage.choices,
        'days': Day.choices,
        'school': school,
        'streams_by_stage': streams_by_stage,
        'subjects_by_stream_json': json.dumps(subjects_by_stream),
        'subject_constraints_by_stage': subject_constraints_by_stage,
        'subject_assignments_count': SubjectAssignment.objects.filter(school=school).count(),
        'teacher_availability_count': TeacherAvailability.objects.filter(school=school).count(),
        'subject_constraints_count': SubjectConstraint.objects.filter(school=school).count(),
    })


@admin_required
@require_POST
def add_teacher_availability(request):
    """Add a teacher unavailability constraint for a period."""
    school = request.user.school
    teacher_id = request.POST.get('teacher_id', '').strip()
    day = request.POST.get('day', '').strip()
    period_id = request.POST.get('period_id', '').strip()
    if not (teacher_id and day and period_id):
        messages.error(request, "Select a teacher, day, and period.")
        return redirect('portal:timetable_settings')

    teacher = TeacherProfile.objects.filter(school=school, id=int(teacher_id)).first()
    if not teacher or not teacher.assigned_level:
        messages.error(request, "Set this teacher's school level before adding constraints.")
        return redirect(f"{reverse('portal:timetable_settings')}?needs_level={teacher_id}")

    try:
        TeacherAvailability.objects.create(
            school=school,
            teacher_id=int(teacher_id),
            day=day,
            period_id=int(period_id),
        )
        messages.success(request, "Teacher constraint added.")
    except IntegrityError:
        messages.error(request, "This teacher constraint already exists.")
    except Exception as exc:
        messages.error(request, f"Could not add teacher constraint: {exc}")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def delete_teacher_availability(request, pk):
    """Delete a teacher unavailability constraint."""
    school = request.user.school
    try:
        av = TeacherAvailability.objects.get(pk=pk, school=school)
        av.delete()
        messages.success(request, "Teacher constraint removed.")
    except TeacherAvailability.DoesNotExist:
        messages.error(request, "Constraint not found.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def add_subject_constraint(request):
    """Add a subject-time constraint (avoid) for a stream."""
    school = request.user.school
    stream_id = request.POST.get('stream_id', '').strip()
    subject_id = request.POST.get('subject_id', '').strip()
    period_id = request.POST.get('period_id', '').strip()

    if not (stream_id and subject_id and period_id):
        messages.error(request, "Select a stream, subject, and period.")
        return redirect('portal:timetable_settings')

    try:
        SubjectConstraint.objects.create(
            school=school,
            stream_id=int(stream_id),
            subject_id=int(subject_id),
            period_id=int(period_id),
        )
        messages.success(request, "Subject constraint added.")
    except IntegrityError:
        messages.error(request, "This subject constraint already exists.")
    except Exception as exc:
        messages.error(request, f"Could not add subject constraint: {exc}")
    return redirect(f"{reverse('portal:timetable_settings')}#subject-constraints")


@admin_required
@require_POST
def delete_subject_constraint(request, pk):
    """Delete a subject-time constraint."""
    school = request.user.school
    try:
        c = SubjectConstraint.objects.get(pk=pk, school=school)
        c.delete()
        messages.success(request, "Subject constraint removed.")
    except SubjectConstraint.DoesNotExist:
        messages.error(request, "Constraint not found.")
    return redirect(f"{reverse('portal:timetable_settings')}#subject-constraints")


@admin_required
@require_POST
def add_room(request):
    school = request.user.school
    name = request.POST.get('name', '').strip()
    capacity = _parse_int(request.POST.get('capacity'), 40) or 40
    is_lab = request.POST.get('is_lab') == 'on'

    if name:
        Room.objects.create(school=school, name=name, capacity=capacity, is_lab=is_lab)
        messages.success(request, f"Room '{name}' added successfully.")
    else:
        messages.error(request, "Room name is required.")

    return redirect('portal:timetable_settings')


@admin_required
def edit_room(request, pk):
    school = request.user.school
    room = get_object_or_404(Room, pk=pk, school=school)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        capacity = _parse_int(request.POST.get('capacity'), 40) or 40
        is_lab = request.POST.get('is_lab') == 'on'

        if name:
            room.name = name
            room.capacity = capacity
            room.is_lab = is_lab
            room.save()
            messages.success(request, f"Room '{room.name}' updated successfully.")
            return redirect(f"{reverse('portal:timetable_settings')}?tab=2")
        else:
            messages.error(request, "Room name is required.")

    return render(request, 'portal/edit_room.html', {'room': room})


@admin_required
@require_POST
def delete_room(request, pk):
    school = request.user.school
    room = get_object_or_404(Room, pk=pk, school=school)
    name = room.name
    room.delete()
    messages.success(request, f"Room '{name}' deleted successfully.")
    return redirect(f"{reverse('portal:timetable_settings')}?tab=2")


@admin_required
@require_POST
def bulk_delete_rooms(request):
    school = request.user.school
    room_ids = request.POST.getlist('room_ids')
    if room_ids:
        deleted, _ = Room.objects.filter(school=school, id__in=room_ids).delete()
        messages.success(request, f"Deleted {deleted} room{'s' if deleted != 1 else ''}.")
    else:
        messages.info(request, "No rooms selected.")
    return redirect(f"{reverse('portal:timetable_settings')}?tab=2")


@admin_required
@require_POST
def generate_rooms(request):
    """Auto-create rooms from streams, or grades if no streams exist."""
    school = request.user.school
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    created = 0
    skipped = 0
    if streams.exists():
        for stream in streams:
            name = f"{stream.grade.name} {stream.name}"
            if Room.objects.filter(school=school, name=name).exists():
                skipped += 1
            else:
                Room.objects.create(school=school, name=name, capacity=40, is_lab=False)
                created += 1
    else:
        grades = GradeDefinition.objects.filter(school=school)
        for grade in grades:
            name = grade.name
            if Room.objects.filter(school=school, name=name).exists():
                skipped += 1
            else:
                Room.objects.create(school=school, name=name, capacity=40, is_lab=False)
                created += 1
    if created:
        messages.success(request, f"Generated {created} room(s) from {'streams' if streams.exists() else 'grades'}.")
    else:
        messages.info(request, "All available rooms already exist.")
    return redirect(f"{reverse('portal:timetable_settings')}?tab=2")


@admin_required
@require_POST
def add_period(request):
    school = request.user.school
    name = request.POST.get('name', '').strip()
    start_time_str = request.POST.get('start_time', '').strip()
    end_time_str = request.POST.get('end_time', '').strip()
    duration = request.POST.get('duration', '').strip()
    is_break = request.POST.get('is_break') == 'on'
    kind = request.POST.get('kind', '').strip() or (
        Period.Kind.BREAK if is_break else Period.Kind.LESSON)
    if kind not in dict(Period.Kind.choices):
        kind = Period.Kind.LESSON
    sequence = _parse_int(request.POST.get('sequence'), 0)
    period_no = request.POST.get('period_no', '').strip()
    double_pair = request.POST.get('double_pair', '').strip()
    learning_stage = request.POST.get('learning_stage', LearningStage.PRIMARY).strip()
    period_group = request.POST.get('period_group', '').strip() or 'default'
    if learning_stage not in dict(LearningStage.choices):
        learning_stage = LearningStage.PRIMARY

    if start_time_str and duration:
        try:
            start_dt = datetime.strptime(start_time_str, '%H:%M')
            end_dt = start_dt + timedelta(minutes=int(duration))
            end_time_str = end_dt.strftime('%H:%M')
        except (ValueError, TypeError):
            pass

    if not (name and start_time_str and end_time_str):
        messages.error(request, "Period name, start time and end time (or duration) are required.")
        return redirect('portal:timetable_settings')

    try:
        start_time = datetime.strptime(start_time_str, '%H:%M').time()
        end_time = datetime.strptime(end_time_str, '%H:%M').time()
        Period.objects.create(
            school=school, name=name, start_time=start_time, end_time=end_time,
            kind=kind, sequence=sequence, learning_stage=learning_stage,
            period_group=period_group,
            period_no=int(period_no) if period_no.isdigit() and kind == Period.Kind.LESSON else None,
            double_pair=int(double_pair) if double_pair.isdigit() else None,
        )
        messages.success(request, f"Period '{name}' added successfully.")
    except ValueError:
        messages.error(request, "Invalid time format. Use HH:MM (24-hour).")

    return redirect('portal:timetable_settings')


@admin_required
def edit_period(request, pk):
    school = request.user.school
    period = get_object_or_404(Period, pk=pk, school=school)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        start_time_str = request.POST.get('start_time', '').strip()
        end_time_str = request.POST.get('end_time', '').strip()
        duration = request.POST.get('duration', '').strip()
        is_break = request.POST.get('is_break') == 'on'
        kind = request.POST.get('kind', '').strip() or (
            Period.Kind.BREAK if is_break else Period.Kind.LESSON)
        if kind not in dict(Period.Kind.choices):
            kind = Period.Kind.LESSON
        sequence = _parse_int(request.POST.get('sequence'), 0)
        period_no = request.POST.get('period_no', '').strip()
        double_pair = request.POST.get('double_pair', '').strip()
        learning_stage = request.POST.get('learning_stage', period.learning_stage).strip()
        if learning_stage not in dict(LearningStage.choices):
            learning_stage = period.learning_stage

        if start_time_str and duration:
            try:
                start_dt = datetime.strptime(start_time_str, '%H:%M')
                end_dt = start_dt + timedelta(minutes=int(duration))
                end_time_str = end_dt.strftime('%H:%M')
            except (ValueError, TypeError):
                pass

        if not (name and start_time_str and end_time_str):
            messages.error(request, "Period name, start time and end time (or duration) are required.")
        else:
            try:
                new_start_time = datetime.strptime(start_time_str, '%H:%M').time()
                new_end_time = datetime.strptime(end_time_str, '%H:%M').time()
                old_end_time = period.end_time

                period.name = name
                period.start_time = new_start_time
                period.end_time = new_end_time
                period.kind = kind
                period.sequence = sequence
                period.learning_stage = learning_stage
                period.period_no = int(period_no) if period_no.isdigit() and kind == Period.Kind.LESSON else None
                period.double_pair = int(double_pair) if double_pair.isdigit() else None
                period.save()

                date = datetime.today()
                old_end_dt = datetime.combine(date, old_end_time)
                new_end_dt = datetime.combine(date, new_end_time)
                delta = new_end_dt - old_end_dt

                if delta.total_seconds() != 0:
                    for p in Period.objects.filter(
                        school=school,
                        learning_stage=period.learning_stage,
                        period_group=period.period_group,
                        sequence__gt=period.sequence
                    ).order_by('sequence'):
                        p.start_time = (datetime.combine(date, p.start_time) + delta).time()
                        p.end_time = (datetime.combine(date, p.end_time) + delta).time()
                        p.save()

                messages.success(request, f"Period '{period.name}' updated successfully. Later periods were shifted by {int(delta.total_seconds() // 60)} minutes.")
                return redirect('portal:timetable_settings')
            except ValueError:
                messages.error(request, "Invalid time format. Use HH:MM (24-hour).")

    return render(request, 'portal/edit_period.html', {
        'period': period,
        'learning_stages': LearningStage.choices,
        'period_kinds': Period.Kind.choices,
    })


@admin_required
@require_POST
def rename_period(request, pk):
    """Quickly rename a period from the timetable settings list."""
    school = request.user.school
    period = get_object_or_404(Period, pk=pk, school=school)
    name = request.POST.get('name', '').strip()
    error = None

    if not name:
        error = "Period name cannot be empty."
    else:
        period.name = name
        try:
            period.save()
        except Exception as exc:
            error = f"Could not rename period: {exc}"

    if request.headers.get('HX-Request') == 'true':
        return render(request, 'portal/partials/period_rename_form.html', {
            'period': period,
            'error': error,
            'saved': not error,
        })

    if error:
        messages.error(request, error)
    else:
        messages.success(request, f"Period renamed to '{period.name}'.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def save_period_names(request):
    """Bulk save period names edited from the timetable settings page."""
    school = request.user.school
    errors = []

    for key, value in request.POST.items():
        if not key.startswith('name_'):
            continue
        try:
            pk = int(key.split('_')[1])
        except (ValueError, IndexError):
            continue
        period = Period.objects.filter(pk=pk, school=school).first()
        if not period:
            continue
        name = value.strip()
        if not name:
            errors.append(f"{period.name} cannot be empty")
            continue
        period.name = name
        try:
            period.save()
        except Exception as exc:
            errors.append(str(exc))

    if request.headers.get('HX-Request') == 'true':
        return render(request, 'portal/partials/period_names_status.html', {
            'status': 'saved' if not errors else 'error',
            'errors': errors,
        })

    if errors:
        messages.error(request, "Some period names could not be saved.")
    else:
        messages.success(request, "Period names saved successfully.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def delete_period(request, pk):
    school = request.user.school
    period = get_object_or_404(Period, pk=pk, school=school)
    name = period.name
    period.delete()
    messages.success(request, f"Period '{name}' deleted successfully.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def seed_default_periods_view(request):
    """View wrapper around the management command's seed function."""
    from portal.management.commands.seed_default_periods import seed_default_periods_for_school
    school = request.user.school
    stage = request.POST.get('learning_stage', '').strip()
    if stage and stage not in dict(LearningStage.choices):
        stage = None
    created = seed_default_periods_for_school(school, stage=stage)
    stage_label = dict(LearningStage.choices).get(stage, 'all levels')
    if created:
        messages.success(request, f"Created {created} default periods for {stage_label}.")
    else:
        messages.info(request, f"Default periods for {stage_label} are already configured.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def quick_generate_periods(request):
    school = request.user.school
    stage = request.POST.get('learning_stage', '').strip()
    if not stage or stage not in dict(LearningStage.choices):
        messages.error(request, "Select a valid learning stage.")
        return redirect('portal:timetable_settings')

    period_group = request.POST.get('period_group', '').strip() or 'default'
    if Period.objects.filter(school=school, learning_stage=stage, period_group=period_group).exists():
        messages.info(request, f"A set named '{period_group}' already exists for this level. Delete it first or choose another name.")
        return redirect('portal:timetable_settings')

    start_time_str = request.POST.get('start_time', '08:00').strip()
    lesson_duration = _parse_int(request.POST.get('lesson_duration'), 40) or 40
    lesson_count = _parse_int(request.POST.get('lesson_count'), 8) or 8

    try:
        current = datetime.combine(datetime.today(), datetime.strptime(start_time_str, '%H:%M').time())
    except ValueError:
        messages.error(request, "Invalid start time. Use HH:MM (24-hour).")
        return redirect('portal:timetable_settings')

    schedule = []
    for i in range(lesson_count):
        end = current + timedelta(minutes=lesson_duration)
        schedule.append({
            'name': f'Period {i + 1}',
            'start_time': current.time(),
            'end_time': end.time(),
            'is_break': False,
            'sequence': i
        })
        current = end

    for item in schedule:
        Period.objects.create(
            school=school,
            learning_stage=stage,
            period_group=period_group,
            name=item['name'],
            start_time=item['start_time'],
            end_time=item['end_time'],
            is_break=item['is_break'],
            sequence=item['sequence']
        )

    stage_label = dict(LearningStage.choices).get(stage, stage)
    messages.success(request, f"Generated {len(schedule)} periods for {stage_label} ({period_group}).")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def reorder_period(request):
    school = request.user.school
    period_id = _parse_int(request.POST.get('period_id'), 0)
    after_id = _parse_int(request.POST.get('after_id'), 0)
    period = get_object_or_404(Period, pk=period_id, school=school)

    after_period = None
    if after_id:
        after_period = get_object_or_404(Period, pk=after_id, school=school)
        if after_period.learning_stage != period.learning_stage or after_period.period_group != period.period_group:
            messages.error(request, "Cannot move a period outside its set.")
            return redirect('portal:timetable_settings')

    qs = Period.objects.filter(
        school=school,
        learning_stage=period.learning_stage,
        period_group=period.period_group
    ).order_by('sequence')
    periods = list(qs)
    if period not in periods:
        messages.error(request, "Period not found in its set.")
        return redirect('portal:timetable_settings')

    periods.remove(period)
    if after_period:
        idx = next((i for i, p in enumerate(periods) if p.pk == after_period.pk), -1)
        if idx >= 0:
            periods.insert(idx + 1, period)
        else:
            periods.append(period)
    else:
        periods.insert(0, period)

    date = datetime.today()
    for idx, p in enumerate(periods):
        duration = datetime.combine(date, p.end_time) - datetime.combine(date, p.start_time)
        if idx == 0:
            p.start_time = (datetime.combine(date, periods[0].start_time)).time()
        else:
            p.start_time = periods[idx - 1].end_time
        p.end_time = (datetime.combine(date, p.start_time) + duration).time()
        p.sequence = idx
        p.save()

    messages.success(request, f"Moved '{period.name}' and recalculated the day.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def delete_periods_for_level(request):
    school = request.user.school
    stage = request.POST.get('learning_stage', '').strip()
    if not stage or stage not in dict(LearningStage.choices):
        messages.error(request, "Select a valid learning stage.")
        return redirect('portal:timetable_settings')

    count = Period.objects.filter(school=school, learning_stage=stage).count()
    Period.objects.filter(school=school, learning_stage=stage).delete()
    messages.success(request, f"Deleted {count} period(s) for {dict(LearningStage.choices).get(stage)}.")
    return redirect('portal:timetable_settings')


@admin_required
@require_POST
def delete_period_group(request):
    school = request.user.school
    stage = request.POST.get('learning_stage', '').strip()
    period_group = request.POST.get('period_group', '').strip()
    if not stage or stage not in dict(LearningStage.choices):
        messages.error(request, "Select a valid learning stage.")
        return redirect('portal:timetable_settings')

    count = Period.objects.filter(school=school, learning_stage=stage, period_group=period_group).count()
    Period.objects.filter(school=school, learning_stage=stage, period_group=period_group).delete()
    messages.success(request, f"Deleted {count} period(s) from the '{period_group}' set.")
    return redirect('portal:timetable_settings')


# --- TIMETABLE GENERATION & REVIEW VIEWS ---

@admin_required
def timetable_generate(request):
    """Admin view to pick an AcademicTerm, streams and period sets for client-side generation."""
    school = request.user.school
    terms = AcademicTerm.objects.filter(school=school).order_by('-year', 'name')
    streams = list(StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'))
    batches = TimetableBatch.objects.filter(school=school).select_related('academic_term').order_by('-generated_at')
    current_term = AcademicTerm.objects.filter(school=school, is_active=True).first()

    # Grades with no streams are timetabled as a single whole-grade class ('g<id>')
    grades_with_streams = {s.grade_id for s in streams}
    for g in GradeDefinition.objects.filter(school=school).exclude(id__in=grades_with_streams).order_by('sequence'):
        streams.append(SimpleNamespace(id=f'g{g.id}', name='Whole grade', grade=g, grade_id=g.id, is_grade_level=True))
    streams.sort(key=lambda s: (s.grade.sequence or 0, s.name))

    period_groups_by_stage = defaultdict(list)
    for stage, group in Period.objects.filter(school=school).values_list('learning_stage', 'period_group').distinct().order_by('learning_stage', 'period_group'):
        period_groups_by_stage[stage].append(group)

    blockers = []
    if not current_term:
        blockers.append({'text': 'No active academic term is set.', 'url_name': 'portal:academic_term_settings', 'query': ''})
    if not Room.objects.filter(school=school).exists():
        blockers.append({'text': 'No rooms configured.', 'url_name': 'portal:timetable_settings', 'query': '?tab=2'})
    if not Period.objects.filter(school=school).exists():
        blockers.append({'text': 'No daily periods configured.', 'url_name': 'portal:timetable_settings', 'query': '?tab=3'})
    if not SubjectAssignment.objects.filter(school=school, lessons_per_week__gt=0).exists():
        blockers.append({'text': 'No lesson time allocations have been set.', 'url_name': 'portal:time_allocations', 'query': ''})
    if not streams:
        blockers.append({'text': 'No classes (streams) or grades have been set up.', 'url_name': 'portal:structure', 'query': ''})

    teacher_workload = {}
    for a in SubjectAssignment.objects.filter(
        school=school, lessons_per_week__gt=0
    ).select_related('teacher'):
        tid = a.teacher_id
        name = f"{a.teacher.first_name or ''} {a.teacher.last_name or ''}".strip() if a.teacher else 'Unassigned'
        entry = teacher_workload.get(tid)
        if not entry:
            entry = {'id': tid, 'name': name, 'total_lessons': 0, 'singles': 0, 'doubles': 0, 'events': 0}
            teacher_workload[tid] = entry
        doubles = a.double_lessons_per_week or 0
        singles = a.lessons_per_week - doubles * 2
        entry['total_lessons'] += a.lessons_per_week
        entry['singles'] += singles
        entry['doubles'] += doubles
        entry['events'] += singles + doubles

    teacher_workload = sorted(teacher_workload.values(), key=lambda x: x['name'].lower())

    return render(request, 'portal/timetable_generate.html', {
        'terms': terms,
        'streams': streams,
        'batches': batches,
        'current_term': current_term,
        'period_groups_by_stage': period_groups_by_stage,
        'learning_stages': LearningStage.choices,
        'timetable_ready': not blockers,
        'readiness_blockers': blockers,
        'teacher_workload': teacher_workload,
    })


@admin_required
def timetable_data(request):
    """Return timetable generation data as JSON for client-side solver."""
    school = request.user.school
    term_id = request.GET.get('term_id') or request.POST.get('term_id')
    stream_ids = request.GET.getlist('stream_ids') or request.POST.getlist('stream_ids')
    term = get_object_or_404(AcademicTerm, id=term_id, school=school)

    if stream_ids:
        real_stream_ids = []
        pseudo_grade_ids = []
        for v in stream_ids:
            v = str(v)
            if v.startswith('g') and v[1:].isdigit():
                pseudo_grade_ids.append(int(v[1:]))
            elif v.lstrip('-').isdigit():
                real_stream_ids.append(int(v))
        streams = list(StreamDefinition.objects.filter(id__in=real_stream_ids, school=school).select_related('grade'))
        grade_qs = list(GradeDefinition.objects.filter(id__in=pseudo_grade_ids, school=school))
    else:
        streams = list(StreamDefinition.objects.filter(school=school).select_related('grade'))
        grades_with_streams = {s.grade_id for s in streams}
        grade_qs = list(GradeDefinition.objects.filter(school=school).exclude(id__in=grades_with_streams))

    # Unified class list: real streams plus a pseudo class per stream-less grade.
    # Pseudo classes use negative ids (-grade_id) so the worker can treat them like streams.
    classes = []
    for s in streams:
        classes.append(SimpleNamespace(id=s.id, name=s.name, grade=s.grade, grade_id=s.grade_id, stream=s))
    for g in grade_qs:
        classes.append(SimpleNamespace(id=-g.id, name='Whole grade', grade=g, grade_id=g.id, stream=None))

    stage_groups = {}
    for c in classes:
        stage = _effective_learning_stage(c.grade)
        stage_groups.setdefault(stage, []).append(c)

    data = {'term_id': term.id, 'stages': {}}
    for stage, stage_streams in stage_groups.items():
        period_group = (request.GET.get(f'period_group_{stage}') or request.POST.get(f'period_group_{stage}', '')).strip()
        periods_qs = Period.objects.filter(
            school=school, learning_stage=stage, is_break=False
        )
        if period_group:
            periods_qs = periods_qs.filter(period_group=period_group)
        periods = list(periods_qs.order_by('sequence', 'start_time').values('id', 'start_time', 'end_time', 'sequence'))
        rooms = list(Room.objects.filter(school=school).order_by('name').values('id', 'name', 'capacity', 'is_lab'))
        class_ids = [c.id for c in stage_streams]
        real_ids = [c.id for c in stage_streams if c.stream]
        pseudo_gids = [c.grade_id for c in stage_streams if not c.stream]
        assignments = list(SubjectAssignment.objects.filter(
            school=school,
        ).filter(
            Q(stream_id__in=real_ids) | Q(stream__isnull=True, grade_id__in=pseudo_gids)
        ).select_related('teacher', 'subject', 'stream__grade', 'room').values(
            'id', 'teacher__id', 'teacher__first_name', 'teacher__last_name',
            'subject__id', 'subject__name', 'subject__requires_lab',
            'stream__id', 'grade__id',
            'lessons_per_week', 'double_lessons_per_week',
            'room__id'
        ))
        # Grade-level assignments map to the pseudo class id (-grade_id)
        for a in assignments:
            if a['stream__id'] is None:
                a['stream__id'] = -a['grade__id']
        rooms_by_name = {r['name']: r['id'] for r in rooms}
        stream_defaults = {}
        for c in stage_streams:
            stream_defaults[c.id] = rooms_by_name.get(c.stream.name if c.stream else None) or rooms_by_name.get(c.grade.name)

        assignment_double_rooms = {}
        for dr in DoubleLessonRoom.objects.filter(
            subject_assignment_id__in=[a['id'] for a in assignments]
        ).values('subject_assignment_id', 'instance', 'room_id'):
            assignment_double_rooms.setdefault(dr['subject_assignment_id'], {})[dr['instance']] = dr['room_id']

        student_counts = Student.objects.filter(
            school=school, is_alumni=False, stream_id__in=real_ids
        ).values('stream_id').annotate(count=Count('id'))
        student_count_by_stream = {sc['stream_id']: sc['count'] for sc in student_counts}
        for gid in pseudo_gids:
            student_count_by_stream[-gid] = Student.objects.filter(
                school=school, is_alumni=False, grade_id=gid, stream__isnull=True
            ).count()

        for a in assignments:
            a['student_count'] = student_count_by_stream.get(a['stream__id'], 0)
            a['default_room_id'] = stream_defaults.get(a['stream__id'])
            a['double_rooms'] = assignment_double_rooms.get(a['id'], {})

        assignment_by_stream_subject = {
            (a['stream__id'], a['subject__id']): a['id'] for a in assignments
        }
        subject_constraints = []
        for c in SubjectConstraint.objects.filter(
            school=school, stream_id__in=real_ids, period__learning_stage=stage
        ).select_related('period'):
            assignment_id = assignment_by_stream_subject.get((c.stream_id, c.subject_id))
            if assignment_id:
                for day_value, _ in Day.choices:
                    subject_constraints.append({
                        'assignment_id': assignment_id,
                        'day': day_value,
                        'period_id': c.period_id,
                    })

        elective_groups = []
        if stage == LearningStage.SENIOR_SCHOOL and real_ids:
            eg_qs = ElectiveGroup.objects.filter(
                school=school, learning_stage=stage, is_active=True, streams__id__in=real_ids
            ).distinct().prefetch_related('subjects__subject', 'subjects__teacher', 'subjects__room', 'subjects__double_room', 'streams')
            for eg in eg_qs:
                elective_groups.append({
                    'id': eg.id,
                    'name': eg.name,
                    'stream_ids': [s.id for s in eg.streams.filter(id__in=real_ids)],
                    'sessions_per_week': eg.sessions_per_week,
                    'double_sessions_per_week': eg.double_sessions_per_week,
                    'subjects': [
                        {
                            'subject_id': s.subject.id,
                            'subject_name': s.subject.name,
                            'teacher_id': s.teacher.id,
                            'teacher_name': f"{s.teacher.first_name} {s.teacher.last_name}",
                            'room_id': s.room_id,
                            'double_room_id': s.double_room_id,
                            'requires_lab': s.subject.requires_lab,
                        } for s in eg.subjects.all()
                    ],
                })

        # Pre-flight capacity check: do not generate if there are more weekly lessons
        # than available stream/period slots.
        num_periods = len(periods)
        num_days = len(Day.choices)
        num_streams = len(class_ids)
        available_slots = num_periods * num_days * num_streams
        total_lessons = sum(a['lessons_per_week'] for a in assignments)
        for eg in elective_groups:
            stream_count = len(eg['stream_ids'])
            total_lessons += (eg['sessions_per_week'] or 0) * stream_count + (eg['double_sessions_per_week'] or 0) * 2 * stream_count
        if total_lessons > available_slots:
            teacher_loads = {}
            for a in assignments:
                tid = a['teacher__id']
                if not tid:
                    continue
                name = f"{a['teacher__first_name'] or ''} {a['teacher__last_name'] or ''}".strip() or 'Unknown'
                entry = teacher_loads.get(tid)
                if not entry:
                    entry = {'id': tid, 'name': name, 'lessons': 0}
                    teacher_loads[tid] = entry
                entry['lessons'] += a['lessons_per_week']
            top_teachers = sorted(teacher_loads.values(), key=lambda x: x['lessons'], reverse=True)[:3]
            return JsonResponse({
                'error': 'too_many_lessons',
                'stage': stage,
                'available_slots': available_slots,
                'total_lessons': total_lessons,
                'top_teachers': [{'name': t['name'], 'lessons': t['lessons']} for t in top_teachers],
            }, status=400)

        teacher_ids = {a['teacher__id'] for a in assignments}
        for eg in elective_groups:
            teacher_ids.update(s['teacher_id'] for s in eg['subjects'])
        availability_qs = TeacherAvailability.objects.filter(
            school=school, teacher_id__in=teacher_ids, period__learning_stage=stage
        )
        if period_group:
            availability_qs = availability_qs.filter(period__period_group=period_group)
        availability = list(availability_qs.values('teacher_id', 'day', 'period_id'))
        data['stages'][stage] = {
            'periods': periods,
            'rooms': rooms,
            'days': [d[0] for d in Day.choices],
            'assignments': assignments,
            'teacher_availability': availability,
            'subject_constraints': subject_constraints,
            'streams': [{'id': c.id, 'name': c.name, 'grade': c.grade.name} for c in stage_streams],
            'elective_groups': elective_groups,
        }
    return JsonResponse(data)


@admin_required
@require_POST
def save_generated_timetable(request):
    """Save a client-side generated timetable to the database."""
    school = request.user.school
    try:
        payload = json.loads(request.body)
        term = get_object_or_404(AcademicTerm, id=payload.get('term_id'), school=school)
        stage = payload.get('learning_stage')
        events = payload.get('events', [])

        TimetableBatch.objects.filter(
            school=school, academic_term=term, learning_stage=stage
        ).delete()
        batch = TimetableBatch.objects.create(
            school=school,
            academic_term=term,
            learning_stage=stage,
            status=TimetableBatch.Status.DRAFT,
            generated_at=timezone.now()
        )

        created = 0
        for ev in events:
            # Negative stream ids are pseudo classes: a grade-level class for a
            # grade that has no streams. The entry stores stream=None + grade.
            raw_stream_id = ev.get('stream_id')
            stream_id = raw_stream_id
            grade = None
            if isinstance(raw_stream_id, int) and raw_stream_id < 0:
                stream_id = None
                grade = GradeDefinition.objects.filter(id=-raw_stream_id, school=school).first()

            if ev.get('elective_group_id'):
                group = get_object_or_404(ElectiveGroup, id=ev['elective_group_id'], school=school)
                elective_group_subject = None
                if ev.get('subject_id'):
                    elective_group_subject = ElectiveGroupSubject.objects.filter(
                        group=group, subject_id=ev['subject_id'], school=school
                    ).first()
                first_entry = None
                room = Room.objects.filter(id=ev.get('room_id'), school=school).first() if ev.get('room_id') else None
                for i, pid in enumerate(ev['period_ids']):
                    period = get_object_or_404(Period, id=pid, school=school)
                    entry = TimetableEntry.objects.create(
                        school=school,
                        batch=batch,
                        day=ev['day'],
                        period=period,
                        stream_id=stream_id,
                        grade=grade,
                        assignment=None,
                        elective_group=group,
                        elective_group_subject=elective_group_subject,
                        room=room,
                        is_double=len(ev['period_ids']) > 1,
                        is_double_partner_of=first_entry if i > 0 else None,
                    )
                    if i == 0:
                        first_entry = entry
                    created += 1
                continue

            assignment = get_object_or_404(SubjectAssignment, id=ev['assignment_id'], school=school)
            room = get_object_or_404(Room, id=ev['room_id'], school=school) if ev.get('room_id') else None
            entry_grade = grade or assignment.grade
            first_entry = None
            for i, pid in enumerate(ev['period_ids']):
                period = get_object_or_404(Period, id=pid, school=school)
                entry = TimetableEntry.objects.create(
                    school=school,
                    batch=batch,
                    day=ev['day'],
                    period=period,
                    stream_id=stream_id,
                    grade=entry_grade,
                    assignment=assignment,
                    room=room,
                    is_double=len(ev['period_ids']) > 1,
                    is_double_partner_of=first_entry if i > 0 else None,
                )
                if i == 0:
                    first_entry = entry
                created += 1

        return JsonResponse({'success': True, 'created': created, 'batch_id': batch.id})
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=500)


def _timetable_pdf_paywall(request):
    """Return a paywall response if the school is not on an active paid plan."""
    if not request.user.school.is_paid:
        return render(request, 'portal/timetable/pay_required.html')
    return None


def _build_timetable_grid_context(school, batch, stream_id=None, teacher=None):
    """Build the period/day grid data for a given batch, stream or teacher."""
    # Use only streams that actually have entries in this batch, regardless of the stored grade.learning_stage.
    stream_ids = list(TimetableEntry.objects.filter(batch=batch).exclude(stream__isnull=True).values_list('stream_id', flat=True).distinct())
    streams = list(StreamDefinition.objects.filter(school=school, id__in=stream_ids).select_related('grade').order_by('grade__sequence', 'name'))
    # Grade-level entries (stream=None) surface as pseudo classes with id 'g<grade_id>'
    for gid in TimetableEntry.objects.filter(batch=batch, stream__isnull=True).exclude(grade__isnull=True).values_list('grade_id', flat=True).distinct():
        g = GradeDefinition.objects.filter(id=gid, school=school).first()
        if g:
            streams.append(SimpleNamespace(id=f'g{gid}', name='Whole grade', grade=g, grade_id=gid, is_grade_level=True))

    if stream_id:
        if str(stream_id).startswith('g'):
            stream = next((s for s in streams if s.id == stream_id), None)
            if stream is None:
                g = get_object_or_404(GradeDefinition, id=int(str(stream_id)[1:]), school=school)
                stream = SimpleNamespace(id=stream_id, name='Whole grade', grade=g, grade_id=g.id, is_grade_level=True)
        else:
            stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    else:
        stream = streams[0] if streams else None

    # Use the period group that this batch was actually generated with.
    period_groups = list(
        TimetableEntry.objects.filter(batch=batch)
        .select_related('period')
        .values_list('period__period_group', flat=True)
        .distinct()
    )
    period_group = period_groups[0] if period_groups else 'default'

    periods = list(Period.objects.filter(
        school=school, learning_stage=batch.learning_stage, period_group=period_group
    ).order_by('sequence', 'start_time'))
    days = [(value, value.upper()) for value, _ in Day.choices]

    period_next = {}
    for i, p in enumerate(periods):
        if i + 1 < len(periods):
            period_next[p.id] = periods[i + 1]

    entry_map = {}
    queryset = TimetableEntry.objects.filter(batch=batch)
    if teacher:
        queryset = queryset.filter(
            Q(assignment__teacher=teacher) | Q(elective_group__subjects__teacher=teacher)
        ).distinct()
        view_mode = 'teacher'
    else:
        if stream is not None and getattr(stream, 'is_grade_level', False):
            queryset = queryset.filter(stream__isnull=True, grade_id=stream.grade_id)
        else:
            queryset = queryset.filter(stream=stream)
        view_mode = 'stream'

    entries = queryset.select_related(
        'period', 'assignment__teacher', 'assignment__subject', 'room', 'stream__grade', 'grade', 'elective_group'
    ).prefetch_related(
        'elective_group__subjects__subject',
        'elective_group__subjects__teacher',
        'elective_group__subjects__room',
    )
    entry_map = {(e.day, e.period_id): e for e in entries}

    grid = []
    for period in periods:
        if period.is_break:
            grid.append({'period': period, 'is_break': True, 'cells': None})
            continue

        row_cells = []
        for day_value, day_label in days:
            entry = entry_map.get((day_value, period.id))
            if entry and entry.is_double_partner_of_id:
                row_cells.append({'skip': True})
            elif entry:
                rowspan = 1
                next_period = period_next.get(period.id)
                if next_period and not next_period.is_break:
                    partner = entry_map.get((day_value, next_period.id))
                    if partner and partner.is_double_partner_of_id == entry.id:
                        rowspan = 2
                row_cells.append({'entry': entry, 'rowspan': rowspan})
            else:
                row_cells.append({})
        grid.append({'period': period, 'is_break': False, 'cells': row_cells})

    transposed_grid = []
    for day_value, day_label in days:
        row_cells = []
        i = 0
        while i < len(periods):
            period = periods[i]
            if period.is_break:
                row_cells.append({'is_break': True, 'name': period.name})
                i += 1
                continue
            entry = entry_map.get((day_value, period.id))
            if entry and entry.is_double_partner_of_id:
                row_cells.append({'skip': True})
                i += 1
                continue
            if entry:
                colspan = 1
                next_period = period_next.get(period.id)
                if next_period and not next_period.is_break:
                    partner = entry_map.get((day_value, next_period.id))
                    if partner and partner.is_double_partner_of_id == entry.id:
                        colspan = 2
                row_cells.append({'entry': entry, 'colspan': colspan})
                i += colspan
            else:
                row_cells.append({})
                i += 1
        transposed_grid.append({'day_value': day_value, 'day_label': day_label, 'cells': row_cells})

    subject_counter = Counter(e.display_subject for e in entries)
    subject_counts = sorted(subject_counter.items(), key=lambda x: x[0])
    total_subjects = len(subject_counts)
    total_slots = sum(subject_counter.values())

    class_counter = Counter(
        (f"{e.grade.name} - {e.stream.name}" if e.stream else e.grade.name) if e.grade else 'Unassigned'
        for e in entries
    )
    class_counts = sorted(class_counter.items(), key=lambda x: x[0])
    total_classes = len(class_counts)

    # Distinct vivid colour for each subject appearing in this timetable
    subject_names = sorted({e.display_subject for e in entries})
    subject_colors = {name: _subject_color(i) for i, name in enumerate(subject_names)}
    for row in transposed_grid:
        for cell in row['cells']:
            if cell.get('entry'):
                cell['subject_color'] = subject_colors.get(cell['entry'].display_subject)
    for period_row in grid:
        for cell in period_row.get('cells') or []:
            if cell.get('entry'):
                cell['subject_color'] = subject_colors.get(cell['entry'].display_subject)

    return {
        'batch': batch,
        'stream': stream,
        'streams': streams,
        'teacher': teacher,
        'view_mode': view_mode,
        'periods': periods,
        'days': days,
        'grid': grid,
        'transposed_grid': transposed_grid,
        'subject_counts': subject_counts,
        'total_subjects': total_subjects,
        'total_slots': total_slots,
        'class_counts': class_counts,
        'total_classes': total_classes,
    }


def _timetable_conflicts(school, batch):
    """Conflict summary for the review screen: teacher double-bookings,
    unplaced lessons and subject-constraint violations (update2 §3)."""
    entries = list(
        TimetableEntry.objects.filter(batch=batch).select_related(
            'assignment__teacher', 'assignment__subject', 'period', 'stream'))

    # teachers in two places at once
    teacher_slots = Counter(
        (e.day, e.period_id, e.assignment.teacher_id)
        for e in entries if e.assignment_id and e.assignment.teacher_id)
    double_booked = sum(1 for v in teacher_slots.values() if v > 1)

    # lessons allocated but not placed on the grid
    placed = Counter(e.assignment_id for e in entries if e.assignment_id)
    unplaced = 0
    for a in SubjectAssignment.objects.filter(school=school).select_related('grade', 'stream__grade'):
        g = a.stream.grade if a.stream_id else a.grade
        if g and _effective_learning_stage(g) != batch.learning_stage:
            continue
        needed = a.lessons_per_week or 0
        unplaced += max(needed - placed.get(a.pk, 0), 0)

    # lessons sitting on a "avoid" constraint cell
    avoid = {
        (c.stream_id, c.subject_id, c.period_id)
        for c in SubjectConstraint.objects.filter(school=school)
    }
    violations = sum(
        1 for e in entries
        if e.assignment_id and e.stream_id
        and (e.stream_id, e.assignment.subject_id, e.period_id) in avoid)

    return {
        'double_booked': double_booked,
        'unplaced': unplaced,
        'violations': violations,
        'total': double_booked + unplaced + violations,
    }


@admin_required
def timetable_review_latest(request):
    """Menu entry: jump to the review screen for the most recent batch."""
    school = request.user.school
    batch = (TimetableBatch.objects.filter(school=school)
             .order_by('-generated_at', '-id').first())
    if not batch:
        messages.info(request, "No timetable has been generated yet.")
        return redirect('portal:timetable_generate')
    return redirect('portal:timetable_review', batch_id=batch.id)


@admin_required
def timetable_review(request, batch_id):
    """Admin review screen showing the draft/published timetable grid."""
    school = request.user.school
    batch = TimetableBatch.objects.filter(id=batch_id, school=school).first()
    if not batch:
        return render(request, 'portal/timetable_review.html', {
            'no_timetable': True,
            'message': 'This timetable batch does not exist.',
            'generate_url': reverse('portal:timetable_generate'),
        })
    context = _build_timetable_grid_context(school, batch, request.GET.get('stream_id'))
    context['conflicts'] = _timetable_conflicts(school, batch)
    # download menu pickers (per-grade / per-subject PDFs)
    context['pdf_grades'] = sorted(
        {s.grade for s in context.get('streams', []) if s.grade_id},
        key=lambda g: g.sequence)
    context['pdf_subjects'] = Subject.objects.filter(
        school=school, is_active=True).order_by('name')
    return render(request, 'portal/timetable_review.html', context)


def _get_class_teacher_name(school, stream):
    if not stream:
        return None
    if getattr(stream, 'is_grade_level', False):
        teacher = TeacherProfile.objects.filter(
            school=school, assigned_grade_id=stream.grade_id,
            assigned_stream__isnull=True, is_class_teacher=True
        ).first()
    else:
        teacher = TeacherProfile.objects.filter(
            school=school, assigned_stream=stream, is_class_teacher=True
        ).first()
    if not teacher:
        return None
    name = f"{teacher.first_name or ''} {teacher.last_name or ''}".strip()
    return name or None


def _is_class_teacher_of_student(teacher, student):
    """True if `teacher` is the class teacher responsible for `student`.

    Handles grades without streams, where the class teacher is assigned at
    grade level (assigned_grade set, assigned_stream NULL) — a plain
    `assigned_stream_id == student.stream_id` check would wrongly match
    every stream-less student in the school (None == None).
    """
    if not teacher or not teacher.is_class_teacher:
        return False
    if student.stream_id:
        return teacher.assigned_stream_id == student.stream_id
    return (
        teacher.assigned_stream_id is None
        and teacher.assigned_grade_id is not None
        and teacher.assigned_grade_id == student.grade_id
    )


@staff_required
def download_timetable_pdf(request, batch_id):
    """Download the current timetable view as a PDF."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    batch = _get_visible_timetable_batch(school, request.user, batch_id)
    stream_id = request.GET.get('stream_id')
    context = _build_timetable_grid_context(school, batch, stream_id)
    stream = context.get('stream')
    stream_name = f"{stream.grade.name} - {stream.name}" if stream else "All streams"
    mode = request.GET.get('mode', 'color').lower()

    response = HttpResponse(content_type='application/pdf')
    filename = f"Timetable_{batch.academic_term.name}_{batch.learning_stage}_{stream_name.replace(' ', '_')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    from reportlab.platypus import SimpleDocTemplate

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=0.15 * inch,
        leftMargin=0.15 * inch,
        topMargin=1.2 * inch,
        bottomMargin=1.05 * inch,
    )

    title = "Timetable"
    class_teacher_name = _get_class_teacher_name(school, stream)
    class_teacher_part = f" &#183; Class Teacher: {class_teacher_name}" if class_teacher_name else ""
    subtitle = f"{batch.academic_term.name} {batch.academic_term.year} &#183; {stream_name}{class_teacher_part}"
    branding = SchoolBranding.objects.filter(school=school).first()
    story = _build_timetable_pdf_table(doc, context, title, subtitle, mode=mode)
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@staff_required
def download_all_streams_timetable_pdf(request, batch_id):
    """Download all stream timetables for a batch as one multi-page PDF."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    batch = _get_visible_timetable_batch(school, request.user, batch_id)
    mode = request.GET.get('mode', 'color').lower()
    all_context = _build_timetable_grid_context(school, batch, None)
    streams = all_context['streams']

    from reportlab.platypus import SimpleDocTemplate, PageBreak
    response = HttpResponse(content_type='application/pdf')
    filename = f"All_Streams_Timetable_{batch.academic_term.name}_{batch.learning_stage}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=0.15 * inch,
        leftMargin=0.15 * inch,
        topMargin=1.2 * inch,
        bottomMargin=1.05 * inch,
    )

    story = []
    first = True
    branding = SchoolBranding.objects.filter(school=school).first()
    for s in streams:
        context = _build_timetable_grid_context(school, batch, s.id)
        stream_name = f"{s.grade.name} - {s.name}"
        class_teacher_name = _get_class_teacher_name(school, s)
        class_teacher_part = f" &#183; Class Teacher: {class_teacher_name}" if class_teacher_name else ""
        if not first:
            story.append(PageBreak())
        first = False
        title = "Timetable"
        subtitle = f"{batch.academic_term.name} {batch.academic_term.year} &#183; {stream_name}{class_teacher_part}"
        story.extend(_build_timetable_pdf_table(doc, context, title, subtitle, mode=mode))

    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@staff_required
def download_grade_timetable_pdf(request, batch_id, grade_id):
    """Per-grade download — every stream of one grade, one stream per page."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    batch = _get_visible_timetable_batch(school, request.user, batch_id)
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    mode = request.GET.get('mode', 'color').lower()
    all_context = _build_timetable_grid_context(school, batch, None)
    streams = [s for s in all_context['streams'] if s.grade_id == grade.id]
    if not streams:
        messages.error(request, "No streams in that grade for this timetable.")
        return redirect('portal:timetable_review', batch_id=batch.id)

    from reportlab.platypus import SimpleDocTemplate, PageBreak
    response = HttpResponse(content_type='application/pdf')
    filename = f"{grade.name}_Timetable_{batch.academic_term.name}_{batch.academic_term.year}".replace(' ', '_') + '.pdf'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    doc = SimpleDocTemplate(
        response, pagesize=landscape(A4),
        rightMargin=0.15 * inch, leftMargin=0.15 * inch,
        topMargin=1.2 * inch, bottomMargin=1.05 * inch,
    )
    story = []
    branding = SchoolBranding.objects.filter(school=school).first()
    for i, s in enumerate(streams):
        if i:
            story.append(PageBreak())
        context = _build_timetable_grid_context(school, batch, s.id)
        class_teacher_name = _get_class_teacher_name(school, s)
        ct = f" &#183; Class Teacher: {class_teacher_name}" if class_teacher_name else ""
        subtitle = f"{batch.academic_term.name} {batch.academic_term.year} &#183; {grade.name} - {s.name}{ct}"
        story.extend(_build_timetable_pdf_table(doc, context, "Timetable", subtitle, mode=mode))
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


def _build_timetable_pdf_table(doc, context, title, subtitle, mode='color'):
    """Build a single timetable table flowable for a PDF."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Table, TableStyle, Paragraph, Spacer

    periods = context['periods']
    transposed_grid = context['transposed_grid']
    view_mode = context.get('view_mode', 'stream')
    bw = mode.lower() == 'bw'

    styles = {
        'title': ParagraphStyle('title', fontSize=16, leading=20, textColor=colors.HexColor('#0f172a'), alignment=1, fontName='Helvetica-Bold'),
        'subtitle': ParagraphStyle('subtitle', fontSize=9, leading=12, textColor=colors.HexColor('#64748b'), alignment=1, fontName='Helvetica-Bold', spaceAfter=6),
        'head': ParagraphStyle('head', fontSize=10, leading=12, textColor=colors.white, alignment=1, fontName='Helvetica-Bold'),
        'break_head': ParagraphStyle('break_head', fontSize=8, leading=9, textColor=colors.white, alignment=1, fontName='Helvetica-Bold'),
        'day': ParagraphStyle('day', fontSize=10, leading=12, textColor=colors.HexColor('#0f172a'), alignment=1, fontName='Helvetica-Bold'),
        'cell': ParagraphStyle('cell', fontSize=10, leading=12, textColor=colors.HexColor('#0f172a'), alignment=1),
        'break': ParagraphStyle('break', fontSize=10, leading=12, textColor=colors.HexColor('#94a3b8'), alignment=1, fontName='Helvetica-Bold'),
        'summary': ParagraphStyle('summary', fontSize=9, leading=13, textColor=colors.HexColor('#334155'), alignment=0),
        'signature': ParagraphStyle('signature', fontSize=9, leading=14, textColor=colors.HexColor('#334155'), alignment=0),
    }

    vertical = lambda t: '<br/>'.join(t)

    story = []
    story.append(Paragraph(title, styles['title']))
    story.append(Spacer(1, 4))
    story.append(Paragraph(subtitle, styles['subtitle']))

    data = [[Paragraph('Day', styles['head'])] + [
        '' if p.is_break else Paragraph(
            f"<b>{p.name}</b><br/><font size='6' color='#ffffff'>{p.start_time:%H:%M} - {p.end_time:%H:%M}</font>",
            styles['head'])
        for p in periods
    ]]

    span_commands = []
    bg_commands = []
    for row_idx, row in enumerate(transposed_grid, start=1):
        pdf_row = [''] * (len(periods) + 1)
        col_index = 0
        for cell in row['cells']:
            if cell.get('is_break'):
                if row_idx == 1:
                    pdf_row[col_index + 1] = Paragraph(vertical(cell.get('name', 'Break')), styles['break'])
                    span_commands.append(('SPAN', (col_index + 1, 1), (col_index + 1, len(transposed_grid))))
                    if not bw:
                        bg_commands.append(('BACKGROUND', (col_index + 1, 1), (col_index + 1, len(transposed_grid)), colors.HexColor('#f1f5f9')))
                else:
                    pdf_row[col_index + 1] = ''
                col_index += 1
            elif cell.get('entry'):
                entry = cell['entry']
                subject = entry.display_subject
                if view_mode == 'teacher':
                    subtext = (f"{entry.grade.name} - {entry.stream.name}" if entry.stream else entry.grade.name) if entry.grade else ''
                else:
                    subtext = entry.teacher_label
                text = f"<b>{subject}</b><br/>{subtext}"
                if entry.room:
                    text += f"<br/>Rm {entry.room.name}"
                if cell.get('colspan') == 2:
                    text += "<br/><i>Double</i>"
                pdf_row[col_index + 1] = Paragraph(text, styles['cell'])
                if not bw:
                    color = colors.HexColor(cell.get('subject_color') or '#ffffff')
                    if cell.get('colspan') == 2:
                        pdf_row[col_index + 2] = ''
                        span_commands.append(('SPAN', (col_index + 1, row_idx), (col_index + 2, row_idx)))
                        bg_commands.append(('BACKGROUND', (col_index + 1, row_idx), (col_index + 2, row_idx), color))
                        col_index += 2
                    else:
                        bg_commands.append(('BACKGROUND', (col_index + 1, row_idx), (col_index + 1, row_idx), color))
                        col_index += 1
                else:
                    if cell.get('colspan') == 2:
                        pdf_row[col_index + 2] = ''
                        span_commands.append(('SPAN', (col_index + 1, row_idx), (col_index + 2, row_idx)))
                        col_index += 2
                    else:
                        col_index += 1
            else:
                col_index += 1
        pdf_row[0] = Paragraph(row['day_label'], styles['day'])
        data.append(pdf_row)

    day_width = 0.65 * inch
    break_width = 0.35 * inch
    break_cols = sum(1 for p in periods if p.is_break)
    lesson_cols = len(periods) - break_cols
    lesson_width = (doc.width - day_width - break_cols * break_width) / max(lesson_cols, 1)
    col_widths = [day_width] + [break_width if p.is_break else lesson_width for p in periods]

    header_h = 0.65 * inch
    row_heights = [header_h] + [None] * len(transposed_grid)

    table = Table(data, colWidths=col_widths, rowHeights=row_heights, repeatRows=1)
    style = TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4f46e5')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND', (0, 1), (0, -1), colors.HexColor('#f8fafc')),
        ('FONTNAME', (0, 1), (0, -1), 'Helvetica-Bold'),
        ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#4f46e5')),
    ] + span_commands + bg_commands)
    table.setStyle(style)

    story.append(table)

    # Teacher-mode workload summary stays in the story; the signature strip is
    # canvas-drawn at the bottom of each page (see _draw_pdf_signature_footer)
    # so it can never overflow onto a new page.
    if view_mode == 'teacher':
        story.append(Spacer(1, 12))
        summary_lines = [
            f"<b>Workload Summary</b> — {context['total_slots']} lesson(s) per week · "
            f"{context['total_classes']} class(es) · {context['total_subjects']} subject(s)"
        ]
        class_bits = "  ·  ".join(
            f"{name}: {count}" for name, count in context.get('class_counts', [])
        )
        if class_bits:
            summary_lines.append(class_bits)
        story.append(Paragraph('<br/>'.join(summary_lines), styles['summary']))

    return story


def _draw_timetable_branding_header(canvas, doc, school, branding):
    """Draw school logo and name at the top of each timetable PDF page."""
    from reportlab.lib.utils import ImageReader

    width, height = doc.pagesize
    y = height - 0.25 * inch
    logo_height = 0

    if branding and branding.logo:
        try:
            logo_path = branding.logo.path
            if logo_path and os.path.exists(logo_path):
                logo = ImageReader(logo_path)
                logo_w, logo_h = logo.getSize()
                max_logo_height = 0.85 * inch
                max_logo_width = 1.8 * inch
                scale = min(max_logo_height / logo_h, max_logo_width / logo_w)
                scaled_width = logo_w * scale
                scaled_height = logo_h * scale
                logo_x = 0.5 * inch
                canvas.drawImage(logo, logo_x, y - scaled_height,
                                width=scaled_width, height=scaled_height,
                                mask='auto')
                logo_height = scaled_height
        except Exception:
            pass

    school_display = (branding.report_card_name if branding and branding.report_card_name else school.name).upper()
    details_center_x = width / 2
    details_y = y - (logo_height / 2) + 0.08 * inch if logo_height else y

    canvas.setFont("Helvetica-Bold", 16)
    canvas.drawCentredString(details_center_x, details_y, school_display)
    details_y -= 0.26 * inch

    detail_parts = []
    if school.motto:
        detail_parts.append(school.motto)
    if school.address:
        detail_parts.append(school.address.replace('\n', ' ').strip())
    if school.phone:
        detail_parts.append(f"Tel: {school.phone}")
    if detail_parts:
        canvas.setFont("Helvetica", 8)
        canvas.drawCentredString(details_center_x, details_y, "  •  ".join(detail_parts))
        details_y -= 0.16 * inch

    canvas.setStrokeColor(colors.HexColor('#e2e8f0'))
    canvas.setLineWidth(0.5)
    canvas.line(0.5 * inch, details_y, width - 0.5 * inch, details_y)


def _draw_pdf_signature_footer(canvas, doc, branding=None, user=None,
                               officer_role='Timetabler',
                               officer_sig=None, officer_name=''):
    """Signature strip pinned to the bottom of every page — drawn on the canvas
    so it can never spill onto a following page.
    Officer signature/name fall back to the generating user's teacher profile.
    For 'Timetabler', branding.timetabler_* takes precedence."""
    from reportlab.lib.utils import ImageReader

    width, _h = doc.pagesize
    line_y = 0.82 * inch
    img_max_w, img_max_h = 1.5 * inch, 0.42 * inch

    if not officer_sig and officer_role == 'Timetabler' and branding:
        officer_sig = branding.timetabler_signature
    if not officer_name and officer_role == 'Timetabler' and branding:
        officer_name = branding.timetabler_name or ''
    if user:
        if not officer_sig:
            tp = getattr(user, 'teacher_profile', None)
            if tp and tp.signature:
                officer_sig = tp.signature
        if not officer_name:
            officer_name = user.get_full_name() or user.username

    head_title = branding.get_head_designation_display() if branding else "Head of Institution"
    head_name = (branding.head_name or '') if branding else ''
    head_sig = branding.head_signature if branding else None

    cols = [
        ('Date', None, ''),
        (officer_role, officer_sig, officer_name),
        (head_title, head_sig, head_name),
    ]
    margin = 0.5 * inch
    usable = width - margin * 2
    centers = [margin + usable * f for f in (0.18, 0.5, 0.82)]
    half_line = 0.85 * inch

    canvas.setStrokeColor(colors.HexColor('#64748b'))
    canvas.setLineWidth(0.6)
    canvas.setFillColor(colors.HexColor('#475569'))
    for cx, (label, sig_field, name) in zip(centers, cols):
        if sig_field:
            try:
                path = sig_field.path
                if path and os.path.exists(path):
                    iw, ih = ImageReader(path).getSize()
                    s = min(img_max_w / iw, img_max_h / ih)
                    w, h = iw * s, ih * s
                    canvas.drawImage(path, cx - w / 2, line_y + 6,
                                     width=w, height=h, mask='auto')
            except Exception:
                pass
        if label == 'Date':
            # Pre-fill with today's date.
            canvas.setFont('Helvetica-Bold', 9)
            canvas.drawCentredString(cx, line_y + 8, timezone.now().strftime('%d %b %Y'))
        canvas.line(cx - half_line, line_y, cx + half_line, line_y)
        canvas.setFont('Helvetica', 8)
        canvas.drawCentredString(cx, line_y - 12, f"{name} — {label}" if name else label)

    # School stamp overlays the authority (rightmost) column — drawn last,
    # like a real stamp pressed over the signature.
    stamp = getattr(branding, 'school_stamp', None) if branding else None
    if stamp:
        try:
            path = stamp.path
            if path and os.path.exists(path):
                iw, ih = ImageReader(path).getSize()
                max_w, max_h = 1.05 * inch, 1.05 * inch
                s = min(max_w / iw, max_h / ih)
                w, h = iw * s, ih * s
                canvas.drawImage(path, width - margin - w, line_y + 8,
                                 width=w, height=h, mask='auto')
        except Exception:
            pass

    canvas.setFont('Helvetica-Oblique', 8)
    canvas.setFillColor(colors.HexColor('#94a3b8'))
    canvas.drawCentredString(width / 2, 0.45 * inch, 'Official Institutional Document')


def _timetable_page(canvas, doc, school=None, branding=None, timetabler=None):
    """Branding header + pinned signature footer on every timetable page."""
    _draw_timetable_branding_header(canvas, doc, school, branding)
    _draw_pdf_signature_footer(
        canvas, doc, branding=branding, user=timetabler, officer_role='Timetabler'
    )


@login_required
def download_teacher_timetable_pdf(request, teacher_id):
    """Download a single teacher's timetable as a PDF."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)

    is_admin = request.user.role == User.Role.ADMIN
    if not is_admin:
        user_teacher = getattr(request.user, 'teacher_profile', None)
        if not user_teacher or user_teacher.id != teacher.id:
            return HttpResponseForbidden("You can only download your own timetable.")

    assignment = SubjectAssignment.objects.filter(school=school, teacher=teacher).select_related('grade').first()
    learning_stage = _effective_learning_stage(assignment.grade) if assignment else None
    batch = _get_visible_timetable_batch(school, request.user, request.GET.get('batch_id'), learning_stage=learning_stage)

    if not batch:
        return HttpResponse("No timetable available for this teacher.", status=404)

    context = _build_timetable_grid_context(school, batch, teacher=teacher)
    mode = request.GET.get('mode', 'color').lower()

    from reportlab.platypus import SimpleDocTemplate
    response = HttpResponse(content_type='application/pdf')
    teacher_name = f"{teacher.first_name} {teacher.last_name}"
    filename = f"Timetable_{teacher_name}_{batch.academic_term.name}_{batch.learning_stage}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=0.15 * inch,
        leftMargin=0.15 * inch,
        topMargin=1.2 * inch,
        bottomMargin=1.05 * inch,
    )

    title = f"Timetable - {teacher_name}"
    subtitle = f"{batch.academic_term.name} {batch.academic_term.year} &#183; {batch.get_learning_stage_display()}"
    branding = SchoolBranding.objects.filter(school=school).first()
    story = _build_timetable_pdf_table(doc, context, title, subtitle, mode=mode)
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@admin_required
def download_all_teachers_timetable_pdf(request):
    """Download every teacher's timetable as a single multi-page PDF."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    batch_id = request.GET.get('batch_id')
    teachers = TeacherProfile.objects.filter(school=school).order_by('last_name', 'first_name')
    mode = request.GET.get('mode', 'color').lower()
    branding = SchoolBranding.objects.filter(school=school).first()

    from reportlab.platypus import SimpleDocTemplate, PageBreak
    response = HttpResponse(content_type='application/pdf')
    filename = f"All_Teachers_Timetable_{school.name}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=0.15 * inch,
        leftMargin=0.15 * inch,
        topMargin=1.2 * inch,
        bottomMargin=1.05 * inch,
    )

    story = []
    first_page = True
    for teacher in teachers:
        assignment = SubjectAssignment.objects.filter(school=school, teacher=teacher).select_related('grade').first()
        learning_stage = _effective_learning_stage(assignment.grade) if assignment else None
        batch = _get_visible_timetable_batch(school, request.user, batch_id, learning_stage=learning_stage)
        if not batch:
            continue
        context = _build_timetable_grid_context(school, batch, teacher=teacher)
        teacher_name = f"{teacher.first_name} {teacher.last_name}"
        title = f"Timetable - {teacher_name}"
        subtitle = f"{batch.academic_term.name} {batch.academic_term.year} &#183; {batch.get_learning_stage_display()}"
        if not first_page:
            story.append(PageBreak())
        first_page = False
        story.extend(_build_timetable_pdf_table(doc, context, title, subtitle, mode=mode))

    if not story:
        return HttpResponse("No timetables available to download.", status=404)

    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


def _build_master_timetable_context(school, user, learning_stage, days, batch_id=None):
    """Build the master timetable grid: rows are streams/classes, columns are periods.
    days is a list of day values (e.g. ['MON','TUE',...])."""
    batch = _get_visible_timetable_batch(school, user, batch_id, learning_stage=learning_stage)
    if not batch:
        return None

    period_groups = list(
        TimetableEntry.objects.filter(batch=batch)
        .select_related('period')
        .values_list('period__period_group', flat=True)
        .distinct()
    )
    period_group = period_groups[0] if period_groups else 'default'

    periods = list(Period.objects.filter(
        school=school, learning_stage=learning_stage, period_group=period_group
    ).order_by('sequence', 'start_time'))

    streams = []
    for s in StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'):
        if _effective_learning_stage(s.grade) == learning_stage:
            streams.append(s)
    # Grades without streams get a whole-grade row; entries key on -grade_id
    stream_grade_ids = {s.grade_id for s in streams}
    for g in GradeDefinition.objects.filter(school=school).exclude(id__in=stream_grade_ids).order_by('sequence'):
        if _effective_learning_stage(g) == learning_stage:
            streams.append(SimpleNamespace(id=-g.id, name='Whole grade', grade=g, grade_id=g.id, is_grade_level=True))

    entries = TimetableEntry.objects.filter(batch=batch, day__in=days).select_related(
        'period', 'assignment__teacher', 'assignment__subject', 'stream__grade', 'grade', 'room', 'elective_group'
    ).prefetch_related(
        'elective_group__subjects__subject',
        'elective_group__subjects__teacher',
        'elective_group__subjects__room',
    )
    entry_map_by_day = {day: {} for day in days}
    for e in entries:
        key_sid = e.stream_id if e.stream_id is not None else -(e.grade_id or 0)
        entry_map_by_day.setdefault(e.day, {})[(key_sid, e.period_id)] = e

    subject_names = sorted({e.display_subject for e in entries})
    subject_colors = {name: _subject_color(i) for i, name in enumerate(subject_names)}

    day_labels = {value: value.upper() for value, _ in Day.choices}
    day_grids = []
    for day in days:
        entry_map = entry_map_by_day.get(day, {})
        grid = []
        for s in streams:
            row_cells = []
            i = 0
            while i < len(periods):
                p = periods[i]
                if p.is_break:
                    row_cells.append({'is_break': True, 'name': p.name})
                    i += 1
                    continue
                entry = entry_map.get((s.id, p.id))
                if entry and entry.is_double_partner_of_id:
                    # this is the second half of a double lesson; skip, it was merged with the main cell
                    i += 1
                    continue
                if entry:
                    colspan = 1
                    next_i = i + 1
                    if next_i < len(periods):
                        next_p = periods[next_i]
                        if not next_p.is_break:
                            partner = entry_map.get((s.id, next_p.id))
                            if partner and partner.is_double_partner_of_id == entry.id:
                                colspan = 2
                    row_cells.append({
                        'entry': entry,
                        'colspan': colspan,
                        'subject_color': subject_colors.get(entry.display_subject),
                    })
                    i += colspan
                else:
                    row_cells.append({'free': True})
                    i += 1
            grid.append({'stream': s, 'cells': row_cells})
        day_grids.append({'day': day, 'day_label': day_labels.get(day, day), 'grid': grid})

    return {
        'batch': batch,
        'learning_stage': learning_stage,
        'periods': periods,
        'streams': streams,
        'day_grids': day_grids,
        'subject_colors': subject_colors,
    }


def _default_master_learning_stage(school, user):
    """Default to the latest visible batch's learning stage, or PRIMARY if none."""
    batch = _get_visible_timetable_batch(school, user, None)
    return batch.learning_stage if batch else LearningStage.PRIMARY


@staff_required
def timetable_master(request):
    """Master timetable view: classes as rows, periods as columns."""
    school = request.user.school
    learning_stage = request.GET.get('learning_stage')
    if not learning_stage or learning_stage not in dict(LearningStage.choices):
        learning_stage = _default_master_learning_stage(school, request.user)

    day_param = request.GET.get('day', 'ALL')
    if day_param == 'ALL':
        days = [value for value, _ in Day.choices]
    elif day_param in dict(Day.choices):
        days = [day_param]
    else:
        day_param = 'ALL'
        days = [value for value, _ in Day.choices]

    day_choices = [('ALL', 'All days')] + list(Day.choices)

    context = {
        'learning_stages': LearningStage.choices,
        'days': day_choices,
        'selected_stage': learning_stage,
        'selected_day': day_param,
    }

    master = _build_master_timetable_context(school, request.user, learning_stage, days, request.GET.get('batch_id'))
    if master:
        context.update(master)
    else:
        context['no_timetable'] = True

    return render(request, 'portal/timetable_master.html', context)


@staff_required
def download_master_timetable_pdf(request):
    """Download the master timetable as a PDF. Supports single day or all days."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    learning_stage = request.GET.get('learning_stage')
    if not learning_stage or learning_stage not in dict(LearningStage.choices):
        learning_stage = _default_master_learning_stage(school, request.user)

    day_param = request.GET.get('day', 'ALL')
    if day_param == 'ALL':
        days = [value for value, _ in Day.choices]
    elif day_param in dict(Day.choices):
        days = [day_param]
    else:
        day_param = 'ALL'
        days = [value for value, _ in Day.choices]

    master = _build_master_timetable_context(school, request.user, learning_stage, days, request.GET.get('batch_id'))
    if not master:
        return HttpResponse("No timetable available to download.", status=404)

    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
    from reportlab.lib.styles import ParagraphStyle

    response = HttpResponse(content_type='application/pdf')
    filename = f"Master_Timetable_{school.name}_{learning_stage}_{day_param}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=0.15 * inch,
        leftMargin=0.15 * inch,
        topMargin=1.2 * inch,
        bottomMargin=1.05 * inch,
    )

    mode = request.GET.get('mode', 'color').lower()
    bw = mode == 'bw'

    styles = {
        'title': ParagraphStyle('title', fontSize=16, leading=20, textColor=colors.HexColor('#0f172a'), alignment=1, fontName='Helvetica-Bold'),
        'subtitle': ParagraphStyle('subtitle', fontSize=9, leading=12, textColor=colors.HexColor('#64748b'), alignment=1, fontName='Helvetica-Bold', spaceAfter=6),
        'head': ParagraphStyle('head', fontSize=9, leading=11, textColor=colors.white, alignment=1, fontName='Helvetica-Bold'),
        'class': ParagraphStyle('class', fontSize=9, leading=11, textColor=colors.HexColor('#0f172a'), alignment=1, fontName='Helvetica-Bold'),
        'cell': ParagraphStyle('cell', fontSize=8, leading=10, textColor=colors.white, alignment=1),
        'cell_bw': ParagraphStyle('cell_bw', fontSize=8, leading=10, textColor=colors.HexColor('#0f172a'), alignment=1),
        'break': ParagraphStyle('break', fontSize=8, leading=10, textColor=colors.HexColor('#94a3b8'), alignment=1, fontName='Helvetica-Bold'),
    }

    stage_name = dict(LearningStage.choices).get(learning_stage, learning_stage)
    title = "Master Timetable"
    main_subtitle = f"{master['batch'].academic_term.name} {master['batch'].academic_term.year} &#183; {stage_name}"
    periods = master['periods']

    def _build_table(day_grid):
        header = [Paragraph('Class', styles['head'])] + [
            '' if p.is_break else Paragraph(
                f"<b>{p.name}</b><br/><font size='5' color='#ffffff'>{p.start_time:%H:%M} - {p.end_time:%H:%M}</font>",
                styles['head'])
            for p in periods
        ]
        data = [header]

        bg_commands = []
        span_commands = []
        for row_idx, row in enumerate(day_grid['grid'], start=1):
            pdf_row = [Paragraph(f"{row['stream'].grade.name} - {row['stream'].name}", styles['class'])]
            col_index = 0
            for cell in row['cells']:
                col_index += 1
                if cell.get('is_break'):
                    pdf_row.append(Paragraph(cell['name'], styles['break']))
                elif cell.get('entry'):
                    entry = cell['entry']
                    text = f"<b>{entry.display_subject}</b><br/>{entry.teacher_label}"
                    if entry.room:
                        text += f"<br/>Rm {entry.room.name}"
                    pdf_row.append(Paragraph(text, styles['cell_bw' if bw else 'cell']))
                    if not bw:
                        color = colors.HexColor(cell.get('subject_color') or '#ffffff')
                        if cell.get('colspan') == 2:
                            pdf_row.append('')
                            span_commands.append(('SPAN', (col_index, row_idx), (col_index + 1, row_idx)))
                            bg_commands.append(('BACKGROUND', (col_index, row_idx), (col_index + 1, row_idx), color))
                            col_index += 1
                        else:
                            bg_commands.append(('BACKGROUND', (col_index, row_idx), (col_index, row_idx), color))
                    else:
                        if cell.get('colspan') == 2:
                            pdf_row.append('')
                            span_commands.append(('SPAN', (col_index, row_idx), (col_index + 1, row_idx)))
                            col_index += 1
                else:
                    pdf_row.append('')
            data.append(pdf_row)

        class_width = 1.0 * inch
        break_width = 0.35 * inch
        break_cols = sum(1 for p in periods if p.is_break)
        lesson_cols = len(periods) - break_cols
        lesson_width = (doc.width - class_width - break_cols * break_width) / max(lesson_cols, 1)
        col_widths = [class_width] + [break_width if p.is_break else lesson_width for p in periods]

        header_h = 0.55 * inch
        row_heights = [header_h] + [None] * len(day_grid['grid'])

        table = Table(data, colWidths=col_widths, rowHeights=row_heights, repeatRows=1)
        table_style = TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4f46e5')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BACKGROUND', (0, 1), (0, -1), colors.HexColor('#f8fafc')),
            ('FONTNAME', (0, 1), (0, -1), 'Helvetica-Bold'),
            ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#4f46e5')),
        ] + span_commands + bg_commands)
        table.setStyle(table_style)
        return table

    story = [Paragraph(title, styles['title']), Spacer(1, 4), Paragraph(main_subtitle, styles['subtitle']), Spacer(1, 6)]
    first = True
    for day_grid in master['day_grids']:
        if not first:
            story.append(PageBreak())
        first = False
        story.append(Paragraph(day_grid['day_label'], styles['subtitle']))
        story.append(Spacer(1, 4))
        story.append(_build_table(day_grid))
        story.append(Spacer(1, 6))

    branding = SchoolBranding.objects.filter(school=school).first()
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@staff_required
def timetable_public(request):
    """
    Staff-only published timetable view. Only published batches are visible.
    Accessible to administrators and teachers.
    """
    school = request.user.school
    batch_id = request.GET.get('batch_id')
    stream_id = request.GET.get('stream_id')
    learning_stage = None
    if stream_id:
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        learning_stage = _effective_learning_stage(stream.grade)

    batch = _get_visible_timetable_batch(school, request.user, batch_id, learning_stage=learning_stage)

    if not batch:
        return render(request, 'portal/timetable_public.html', {'no_published': True})

    context = _build_timetable_grid_context(school, batch, stream_id)
    context['is_public'] = True
    return render(request, 'portal/timetable_public.html', context)


@admin_required
@require_POST
def publish_timetable(request, batch_id):
    """Publish a draft timetable batch — locks the lesson grid underneath it."""
    school = request.user.school
    batch = get_object_or_404(TimetableBatch, id=batch_id, school=school)
    batch.status = TimetableBatch.Status.PUBLISHED
    batch.published_at = timezone.now()
    batch.published_by = request.user
    batch.save()
    # Publishing locks the grid: every lesson entry and every period row in the
    # batch's period group is marked locked until the batch is unpublished.
    TimetableEntry.objects.filter(batch=batch).update(locked=True)
    Period.objects.filter(
        school=school, learning_stage=batch.learning_stage,
        period_group__in=TimetableEntry.objects.filter(batch=batch)
            .values_list('period__period_group', flat=True).distinct(),
    ).update(locked=True)
    notified = notify_timetable_published(batch, actor=request.user)
    messages.success(
        request,
        f"Timetable published successfully. {notified} teacher{'s' if notified != 1 else ''} notified."
    )
    return redirect('portal:timetable_review', batch_id=batch.id)


@admin_required
@require_POST
def unpublish_timetable(request, batch_id):
    """Unpublish a published timetable batch so it can be modified."""
    school = request.user.school
    batch = get_object_or_404(TimetableBatch, id=batch_id, school=school)
    batch.status = TimetableBatch.Status.DRAFT
    batch.published_at = None
    batch.published_by = None
    batch.save()
    TimetableEntry.objects.filter(batch=batch).update(locked=False)
    Period.objects.filter(
        school=school, learning_stage=batch.learning_stage,
        period_group__in=TimetableEntry.objects.filter(batch=batch)
            .values_list('period__period_group', flat=True).distinct(),
    ).update(locked=False)
    messages.success(request, "Timetable unpublished. You can now modify or regenerate it.")
    return redirect('portal:timetable_review', batch_id=batch.id)


@admin_required
@require_POST
def archive_timetable(request, batch_id):
    """Archive a batch — keeps history but removes it from the live views.
    Non-admins only ever see PUBLISHED batches, so archived ones disappear."""
    school = request.user.school
    batch = get_object_or_404(TimetableBatch, id=batch_id, school=school)
    action = request.POST.get('action', 'archive')
    if action == 'archive':
        batch.status = TimetableBatch.Status.ARCHIVED
        messages.info(request, "Timetable archived.")
    else:
        batch.status = TimetableBatch.Status.DRAFT
        messages.info(request, "Timetable restored to Draft.")
    batch.save()
    return redirect('portal:timetable_review', batch_id=batch.id)


def _get_visible_timetable_batch(school, user, batch_id=None, learning_stage=None):
    """Return the batch a user may view. Admins see drafts; non-admins only published."""
    is_admin = user.role == User.Role.ADMIN
    qs = TimetableBatch.objects.filter(school=school)
    if not is_admin:
        qs = qs.filter(status=TimetableBatch.Status.PUBLISHED)
    if learning_stage:
        qs = qs.filter(learning_stage=learning_stage)

    if batch_id:
        return get_object_or_404(qs, id=batch_id)
    # For published (non-admin) views, show the most recently published batch.
    return qs.order_by('-generated_at' if is_admin else '-published_at').first()


@login_required
def timetable_stream(request, stream_id):
    """Read-only timetable grid for a single stream."""
    school = request.user.school
    stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
    batch = _get_visible_timetable_batch(
        school, request.user, request.GET.get('batch_id'), learning_stage=_effective_learning_stage(stream.grade)
    )

    streams = StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name')
    if not batch:
        return render(request, 'portal/timetable_stream.html', {
            'stream': stream,
            'streams': streams,
            'no_timetable': True,
        })

    context = _build_timetable_grid_context(school, batch, stream_id=stream.id)
    context['streams'] = streams
    context['selected_stream'] = stream
    return render(request, 'portal/timetable_stream.html', context)


@admin_required
def timetable_teachers(request):
    """List all teachers with links to their individual timetables."""
    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school).order_by('last_name', 'first_name')
    batches = TimetableBatch.objects.filter(school=school).select_related('academic_term').order_by('-generated_at')
    has_batch = {b.learning_stage: b for b in batches}

    teacher_batches = {}
    lesson_counts = {}
    for t in teachers:
        level = t.assigned_level
        batch = has_batch.get(level)
        if not batch:
            assignment = SubjectAssignment.objects.filter(school=school, teacher=t).select_related('grade').first()
            level = _effective_learning_stage(assignment.grade) if assignment else None
            batch = has_batch.get(level)
        teacher_batches[t.id] = batch
        if batch:
            lesson_counts[t.id] = TimetableEntry.objects.filter(batch=batch, assignment__teacher=t).count()
        else:
            lesson_counts[t.id] = 0

    return render(request, 'portal/timetable_teachers.html', {
        'teachers': teachers,
        'teacher_batches': teacher_batches,
        'lesson_counts': lesson_counts,
    })


@login_required
def timetable_teacher(request, teacher_id):
    """Read-only timetable grid for a single teacher."""
    school = request.user.school
    teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)

    # Teachers can only view their own timetable; admins can view any.
    is_admin = request.user.role == User.Role.ADMIN
    if not is_admin:
        user_teacher = getattr(request.user, 'teacher_profile', None)
        if not user_teacher or user_teacher.id != teacher.id:
            return HttpResponseForbidden("You can only view your own timetable.")

    assignment = SubjectAssignment.objects.filter(school=school, teacher=teacher).select_related('grade').first()
    learning_stage = _effective_learning_stage(assignment.grade) if assignment else None
    batch = _get_visible_timetable_batch(school, request.user, request.GET.get('batch_id'), learning_stage=learning_stage)

    teachers = TeacherProfile.objects.filter(school=school).order_by('last_name', 'first_name')
    if not batch:
        return render(request, 'portal/timetable_teacher.html', {
            'teacher': teacher,
            'teachers': teachers,
            'no_timetable': True,
        })

    context = _build_timetable_grid_context(school, batch, teacher=teacher)
    context['teachers'] = teachers
    context['selected_teacher'] = teacher
    return render(request, 'portal/timetable_teacher.html', context)


@admin_required
def delete_timetable_batch(request, batch_id):
    """Delete a timetable batch and all its entries."""
    school = request.user.school
    batch = get_object_or_404(TimetableBatch, id=batch_id, school=school)
    term_id = batch.academic_term.id
    batch.delete()
    messages.success(request, 'Timetable deleted successfully.')
    return redirect('portal:timetable_generate')


# --- AUTHENTICATION VIEWS ---

def pwa_manifest(request):
    """Serve the PWA manifest. Phones get /dashboard/ as the start page (app
    experience); desktop installs keep the public landing page."""
    ua = request.META.get('HTTP_USER_AGENT', '')
    is_mobile = bool(re.search(r'Mobi|Android|iPhone|iPad|iPod', ua, re.I))
    manifest = {
        'name': 'Mwalimu Ease',
        'short_name': 'MwalimuEase',
        'id': '/',
        'start_url': '/dashboard/' if is_mobile else '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#0f172a',
        'theme_color': '#0ea5e9',
        'icons': [
            {'src': '/static/icons/icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
            {'src': '/static/icons/icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
            {'src': '/static/icons/icon-512-maskable.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    return JsonResponse(manifest, content_type='application/manifest+json')


def parent_login_redirect(request):
    """
    Redirect to login page with parent tab pre-selected.
    This provides a user-friendly URL for parents: mwalimuease.com/login/parent
    """
    from django.urls import reverse
    login_url = reverse('portal:login')
    return redirect(f"{login_url}?mode=parent")

class CustomLoginView(LoginView):
    template_name = 'portal/login.html'

    def get_success_url(self):
        # Redirect support staff to a custom dashboard
        if self.request.user.role == User.Role.SUPPORT_STAFF:
            return reverse('portal:support_staff_home')
        # Redirect parents to parent dashboard
        if self.request.user.role == User.Role.PARENT:
            return reverse('portal:parent_dashboard')
        return super().get_success_url()

    def form_valid(self, form):
        remember_me = self.request.POST.get('remember_me')
        if not remember_me:
            # Session expires when browser is closed
            self.request.session.set_expiry(0)
        else:
            # Session lasts for 2 weeks
            self.request.session.set_expiry(1209600)

        login_type = self.request.POST.get('login_type')
        username = form.cleaned_data.get('username')
        password = form.cleaned_data.get('password')
        
        user = authenticate(self.request, username=username, password=password)
        
        if user is not None:
            # Support Staff Login - No school code required, automatically uses their assigned school
            if login_type == 'support_staff':
                if user.role == User.Role.SUPPORT_STAFF:
                    if user.school:
                        login(self.request, user)
                        return redirect(self.get_success_url())
                    else:
                        messages.error(self.request, "Access Denied: Your account is not linked to any school.")
                        return self.form_invalid(form)
                else:
                    messages.error(self.request, "Access Denied: This login is for support staff only.")
                    return self.form_invalid(form)
            
            # Parent Login - Requires school code verification
            elif login_type == 'parent':
                if user.role == User.Role.PARENT:
                    school_code = self.request.POST.get('school_code', '').upper()
                    if user.school and user.school.code == school_code:
                        login(self.request, user)
                        return redirect(self.get_success_url())
                    else:
                        messages.error(self.request, "Access Denied: School code does not match account.")
                        return self.form_invalid(form)
                else:
                    messages.error(self.request, "Access Denied: This login is for parents only.")
                    return self.form_invalid(form)
            
            # Admin/Teacher Login - Requires school code verification
            else:
                school_code = self.request.POST.get('school_code', '').upper()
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

# ----------------------------------------------------------------------
# Parent Portal Views
# ----------------------------------------------------------------------
def parent_activate(request):
    """
    Parent activation flow:
    - New parents: Enter school code, admission number, activation code, then create account
    - Existing parents: Add additional children by entering school code, admission number, activation code
    """
    # Parents can't access this if already logged in and trying to access restricted areas
    if request.user.is_authenticated and request.user.role == User.Role.PARENT:
        return redirect('portal:parent_dashboard')
    
    if request.method == 'POST':
        # Rate limiting by IP
        from .middleware import RateLimitMiddleware
        ip = RateLimitMiddleware(None).get_client_ip(request)
        cache_key = f"parent_activate_limit_{ip}"
        attempt_count = cache.get(cache_key, 0)
        
        if attempt_count >= 5:
            messages.error(request, "Too many activation attempts. Please try again in an hour.")
            return render(request, 'portal/parent/activate.html')
        
        # Increment attempt counter
        cache.set(cache_key, attempt_count + 1, 3600)
        
        school_code = request.POST.get('school_code', '').upper()
        admission_number = request.POST.get('admission_number', '').strip()
        activation_code = request.POST.get('activation_code', '').strip().upper()
        
        # Validate all fields are present
        if not all([school_code, admission_number, activation_code]):
            messages.error(request, "All fields are required.")
            return render(request, 'portal/parent/activate.html')
        
        # Look up student
        try:
            student = Student.objects.get(
                school__code=school_code,
                admission_number=admission_number
            )
        except Student.DoesNotExist:
            messages.error(request, "Invalid activation details. Please check your information and try again.")
            return render(request, 'portal/parent/activate.html')
        
        # Look up unused activation code
        try:
            access_code = ParentAccessCode.objects.get(
                student=student,
                code=activation_code,
                is_used=False
            )
        except ParentAccessCode.DoesNotExist:
            messages.error(request, "Invalid activation details. Please check your information and try again.")
            return render(request, 'portal/parent/activate.html')
        
        # Check if parent is already logged in (adding additional child)
        if request.user.is_authenticated and request.user.role == User.Role.PARENT:
            parent = request.user
            
            # Check if this link already exists
            if ParentStudentLink.objects.filter(parent=parent, student=student).exists():
                messages.error(request, "This child is already linked to your account.")
                return render(request, 'portal/parent/activate.html')
            
            # Create the link
            ParentStudentLink.objects.create(
                school=student.school,
                parent=parent,
                student=student,
                relationship=ParentStudentLink.Relationship.GUARDIAN  # Default for additional children
            )
            
            # Mark the code as used
            access_code.is_used = True
            access_code.used_at = timezone.now()
            access_code.save()
            
            messages.success(request, f"Successfully linked {student.first_name} {student.last_name} to your account.")
            return redirect('portal:parent_dashboard')
        
        # New parent activation - create account
        name = request.POST.get('name', '').strip()
        phone_or_email = request.POST.get('phone_or_email', '').strip()
        password = request.POST.get('password', '')
        relationship = request.POST.get('relationship', ParentStudentLink.Relationship.GUARDIAN)
        
        if not all([name, phone_or_email, password]):
            messages.error(request, "All fields are required to create your account.")
            return render(request, 'portal/parent/activate.html')
        
        # Check if user already exists with this identifier (phone or email)
        existing_user = User.objects.filter(
            Q(username=phone_or_email) | Q(email=phone_or_email),
            role=User.Role.PARENT
        ).first()
        
        if existing_user:
            # Log in existing user and link the child
            parent = existing_user
            
            # Check if this link already exists
            if ParentStudentLink.objects.filter(parent=parent, student=student).exists():
                messages.error(request, "This child is already linked to your account.")
                return render(request, 'portal/parent/activate.html')
            
            # Create the link
            ParentStudentLink.objects.create(
                school=student.school,
                parent=parent,
                student=student,
                relationship=relationship
            )
            
            # Mark the code as used
            access_code.is_used = True
            access_code.used_at = timezone.now()
            access_code.save()
            
            # Log the parent in
            login(request, parent, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, f"Successfully linked {student.first_name} {student.last_name} to your account. You can now view all your children's performance.")
            return redirect('portal:parent_dashboard')
        
        # Create new parent user
        try:
            parent = User.objects.create_user(
                username=phone_or_email,
                email=phone_or_email if '@' in phone_or_email else '',
                password=password,
                role=User.Role.PARENT,
                school=student.school,
                first_name=name.split()[0] if name else '',
                last_name=' '.join(name.split()[1:]) if len(name.split()) > 1 else ''
            )
            
            # Create the link
            ParentStudentLink.objects.create(
                school=student.school,
                parent=parent,
                student=student,
                relationship=relationship
            )
            
            # Mark the code as used
            access_code.is_used = True
            access_code.used_at = timezone.now()
            access_code.save()
            
            # Log the parent in
            login(request, parent, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, f"Account created successfully! {student.first_name} {student.last_name} has been linked to your account.")
            return redirect('portal:parent_dashboard')
            
        except Exception as e:
            messages.error(request, "An error occurred creating your account. Please try again.")
            return render(request, 'portal/parent/activate.html')
    
    return render(request, 'portal/parent/activate.html')

@login_required
def parent_dashboard(request):
    """Parent dashboard showing all linked children with performance and fee summaries."""
    # Ensure only parents can access this
    if request.user.role != User.Role.PARENT:
        messages.error(request, "Access Denied: This page is for parents only.")
        return redirect('portal:dashboard')
    
    parent = request.user
    school = parent.school
    
    # Get all verified children for this parent
    children_links = ParentStudentLink.objects.filter(
        parent=parent,
        is_verified=True
    ).select_related('student__grade', 'student__stream')
    
    children_data = []
    for link in children_links:
        student = link.student
        
        # Calculate performance summary
        from django.db.models import Avg
        latest_avg = Mark.objects.filter(
            student=student,
            school=school
        ).aggregate(Avg('score'))['score__avg'] or 0
        
        # Get trend (compare with previous term if possible)
        trend_arrow = "→"
        trend_class = "text-slate-400"
        if latest_avg > 70:
            trend_arrow = "↑"
            trend_class = "text-emerald-600"
        elif latest_avg < 50:
            trend_arrow = "↓"
            trend_class = "text-rose-600"
        
        # Calculate fee balance
        total_due = StudentFee.objects.filter(
            student=student,
            school=school
        ).aggregate(Sum('amount_due'))['amount_due__sum'] or Decimal('0')
        total_paid = Transaction.objects.filter(
            student_fee__student=student,
            school=school
        ).aggregate(Sum('amount'))['amount__sum'] or Decimal('0')
        balance = total_due - total_paid

        # Latest active clearance session (if any) for the progress card
        clearance_session = (
            ClearanceSession.objects
            .filter(school=school, student=student, is_deleted=False)
            .prefetch_related('departmental_items', 'role_items')
            .order_by('-initiated_at')
            .first()
        )
        clearance_info = None
        if clearance_session:
            c_cleared, c_flagged, c_pending, c_total = clearance_session.progress()
            clearance_info = {
                'status': clearance_session.status,
                'status_display': clearance_session.get_status_display(),
                'cleared': c_cleared,
                'total': c_total,
                'pct': round(c_cleared * 100 / c_total) if c_total else 0,
            }

        children_data.append({
            'student': student,
            'relationship': link.get_relationship_display(),
            'latest_avg': round(latest_avg, 1),
            'trend_arrow': trend_arrow,
            'trend_class': trend_class,
            'balance': float(balance),
            'has_balance': balance > 0,
            'clearance': clearance_info,
        })
    
    # If only one child, redirect to their performance view
    if len(children_data) == 1:
        return redirect('portal:parent_student_performance', student_id=children_data[0]['student'].id)
    
    return render(request, 'portal/parent/dashboard.html', {
        'children_data': children_data
    })

@login_required
def parent_student_performance(request, student_id):
    """Detailed performance view for a specific student."""
    # Ensure only parents can access this
    if request.user.role != User.Role.PARENT:
        messages.error(request, "Access Denied: This page is for parents only.")
        return redirect('portal:dashboard')
    
    parent = request.user
    school = parent.school
    
    # Verify the parent has access to this student
    student = get_object_or_404(
        Student,
        id=student_id,
        school=school,
        parent_links__parent=parent,
        parent_links__is_verified=True
    )
    
    # Get marks data for chart
    marks = Mark.objects.filter(
        student=student,
        school=school
    ).select_related('assessment', 'subject').order_by('assessment__created_at')
    
    # Group by assessment for trend chart
    assessment_data = {}
    for mark in marks:
        if mark.assessment:
            if mark.assessment.id not in assessment_data:
                assessment_data[mark.assessment.id] = {
                    'name': mark.assessment.name,
                    'date': mark.assessment.created_at,
                    'ck': _assessment_chrono_key(mark.assessment),
                    'scores': []
                }
            if mark.score >= 0:  # Exclude cancelled marks
                assessment_data[mark.assessment.id]['scores'].append(float(mark.score))
    
    # Calculate averages per assessment
    trend_data = []
    for aid, data in assessment_data.items():
        if data['scores']:
            avg_score = sum(data['scores']) / len(data['scores'])
            trend_data.append({
                'name': data['name'],
                'date': data['date'],
                'ck': data['ck'],
                'average': round(avg_score, 1)
            })
    
    trend_data.sort(key=lambda x: x['ck'])
    
    # Subject breakdown table
    subject_breakdown = {}
    for mark in marks:
        if mark.subject:
            if mark.subject.id not in subject_breakdown:
                subject_breakdown[mark.subject.id] = {
                    'subject': mark.subject,
                    'scores': [],
                    'assessments': []
                }
            if mark.score >= 0:
                subject_breakdown[mark.subject.id]['scores'].append(float(mark.score))
                subject_breakdown[mark.subject.id]['assessments'].append(mark.assessment.name if mark.assessment else 'N/A')
    
    # Calculate averages per subject
    subject_data = []
    for sid, data in subject_breakdown.items():
        if data['scores']:
            avg_score = sum(data['scores']) / len(data['scores'])
            subject_data.append({
                'subject': data['subject'],
                'average': round(avg_score, 1),
                'count': len(data['scores'])
            })
    
    subject_data.sort(key=lambda x: x['average'], reverse=True)
    
    # Get all children for navigation
    children_links = ParentStudentLink.objects.filter(
        parent=parent,
        is_verified=True
    ).select_related('student')
    
    return render(request, 'portal/parent/performance.html', {
        'student': student,
        'trend_data': trend_data,
        'subject_data': subject_data,
        'children_links': children_links
    })

@login_required
def parent_student_fees(request, student_id):
    """Detailed fee view for a specific student."""
    # Ensure only parents can access this
    if request.user.role != User.Role.PARENT:
        messages.error(request, "Access Denied: This page is for parents only.")
        return redirect('portal:dashboard')
    
    parent = request.user
    school = parent.school
    
    # Verify the parent has access to this student
    student = get_object_or_404(
        Student,
        id=student_id,
        school=school,
        parent_links__parent=parent,
        parent_links__is_verified=True
    )
    
    # Get fee balances grouped by category/term
    student_fees = StudentFee.objects.filter(
        student=student,
        school=school
    ).select_related('fee_structure__category')
    
    fee_summary = {}
    for fee in student_fees:
        category = fee.fee_structure.category.name if fee.fee_structure.category else 'General'
        term = fee.fee_structure.term
        
        key = f"{category}_{term}"
        if key not in fee_summary:
            fee_summary[key] = {
                'category': category,
                'term': term,
                'amount_due': Decimal('0'),
                'amount_paid': Decimal('0'),
                'balance': Decimal('0')
            }
        
        fee_summary[key]['amount_due'] += fee.amount_due
        fee_summary[key]['amount_paid'] += fee.amount_paid
        fee_summary[key]['balance'] += fee.balance
    
    # Convert Decimal values to float for template rendering
    for key in fee_summary:
        fee_summary[key]['amount_due'] = float(fee_summary[key]['amount_due'])
        fee_summary[key]['amount_paid'] = float(fee_summary[key]['amount_paid'])
        fee_summary[key]['balance'] = float(fee_summary[key]['balance'])
    
    fee_summary_list = list(fee_summary.values())
    
    # Get transaction history (one level deeper)
    transactions = Transaction.objects.filter(
        student_fee__student=student,
        school=school
    ).select_related('student_fee__fee_structure__category').order_by('-date')
    
    # Convert Decimal amounts to float for template rendering
    for transaction in transactions:
        transaction.amount_float = float(transaction.amount)
    
    # Get all children for navigation
    children_links = ParentStudentLink.objects.filter(
        parent=parent,
        is_verified=True
    ).select_related('student')
    
    return render(request, 'portal/parent/fees.html', {
        'student': student,
        'fee_summary': fee_summary_list,
        'transactions': transactions,
        'children_links': children_links
    })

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

                    # Staff without email (teachers, support staff, parents, students)
                    # get an admin-approved reset request instead of an email link.
                    if user.role != User.Role.ADMIN:
                        if not PasswordResetRequest.objects.filter(
                            user=user, status=PasswordResetRequest.Status.PENDING
                        ).exists():
                            PasswordResetRequest.objects.create(school=school, user=user)
                        return redirect('portal:password_reset_done')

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


@login_required
def password_reset_requests(request):
    """Admin inbox of staff password reset requests awaiting in-person approval."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    requests_qs = PasswordResetRequest.objects.filter(
        school=request.user.school
    ).select_related('user', 'resolved_by')

    pending = [r for r in requests_qs if r.status == PasswordResetRequest.Status.PENDING and not r.is_expired]
    expired = [r for r in requests_qs if r.status == PasswordResetRequest.Status.PENDING and r.is_expired]
    resolved = requests_qs.exclude(status=PasswordResetRequest.Status.PENDING)[:20]

    return render(request, 'portal/teachers/password_reset_requests.html', {
        'pending': pending,
        'expired': expired,
        'resolved': resolved,
    })


@login_required
@require_POST
def approve_password_reset(request, pk):
    """Approve a staff reset request: issue a one-time temporary password."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    req = get_object_or_404(
        PasswordResetRequest, pk=pk, school=request.user.school,
        status=PasswordResetRequest.Status.PENDING
    )
    if req.is_expired:
        messages.error(request, "That reset request has expired. Ask the staff member to submit a new one.")
        return redirect('portal:password_reset_requests')

    temp_password = generate_temp_password()
    req.user.set_password(temp_password)
    req.user.save(update_fields=['password'])

    teacher_profile = getattr(req.user, 'teacher_profile', None)
    if teacher_profile:
        teacher_profile.must_change_password = True
        teacher_profile.save(update_fields=['must_change_password'])

    req.status = PasswordResetRequest.Status.APPROVED
    req.resolved_by = request.user
    req.resolved_at = timezone.now()
    req.save(update_fields=['status', 'resolved_by', 'resolved_at'])

    return render(request, 'portal/teachers/password_reset_approved.html', {
        'reset_request': req,
        'temp_password': temp_password,
    })


@login_required
@require_POST
def deny_password_reset(request, pk):
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    req = get_object_or_404(
        PasswordResetRequest, pk=pk, school=request.user.school,
        status=PasswordResetRequest.Status.PENDING
    )
    req.status = PasswordResetRequest.Status.DENIED
    req.resolved_by = request.user
    req.resolved_at = timezone.now()
    req.save(update_fields=['status', 'resolved_by', 'resolved_at'])
    messages.info(request, f"Reset request for {req.user.username} was denied.")
    return redirect('portal:password_reset_requests')


@require_POST
def passkey_login(request):
    """Biometric (WebAuthn) sign-in. The browser posts the assertion in a
    `passkeys` field; PasskeyModelBackend verifies it and returns the user."""
    if not request.POST.get('passkeys'):
        return JsonResponse({'status': 'ERR', 'message': 'No biometric credential was provided.'}, status=400)

    try:
        user = authenticate(request)
    except Exception:
        user = None
    if user is None:
        return JsonResponse({'status': 'ERR', 'message': 'Biometric sign-in failed or was cancelled.'}, status=400)
    if not user.school_id:
        return JsonResponse({'status': 'ERR', 'message': 'This passkey is not linked to a school account.'}, status=403)

    login(request, user)
    request.session.set_expiry(1209600)

    if user.role == User.Role.SUPPORT_STAFF:
        url = reverse('portal:support_staff_home')
    elif user.role == User.Role.PARENT:
        url = reverse('portal:parent_dashboard')
    else:
        url = reverse('portal:dashboard')
    return JsonResponse({'status': 'OK', 'redirect': url})


@login_required
def biometric_settings(request):
    """Manage the passkeys (fingerprint/face/PIN) registered on this account."""
    from passkeys.models import UserPasskey
    keys = UserPasskey.objects.filter(user=request.user).order_by('-added_on')
    return render(request, 'portal/biometric_settings.html', {'keys': keys})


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
        school.address = request.POST.get('address', '').strip()
        school.website = request.POST.get('website', '').strip()
        school.county = request.POST.get('county', '').strip()
        school.sub_county = request.POST.get('sub_county', '').strip()
        school.registration_code = request.POST.get('registration_code', '').strip()
        school.contact_email = request.POST.get('contact_email', '').strip()
        school.phone = request.POST.get('phone', '').strip()
        school.save(update_fields=[
            'address', 'website', 'county', 'sub_county', 'registration_code', 'contact_email', 'phone'])
        messages.success(request, "School details updated successfully!")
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
    except Exception:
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
    file_format = request.GET.get('format', 'png').lower()
    if file_format == 'pdf':
        image.convert('RGB').save(output, format='PDF', save_all=True)
        content_type = 'application/pdf'
        filename = f'{school_code}_credentials.pdf'
    else:
        image.save(output, format='PNG')
        content_type = 'image/png'
        filename = f'{school_code}_credentials.png'
    output.seek(0)

    response = HttpResponse(output.getvalue(), content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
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
                        'is_pending': school.approval_status == School.ApprovalStatus.PENDING,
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
                'is_pending': school.approval_status == School.ApprovalStatus.PENDING,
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

                # Track affiliate referral if a code was passed in
                ref_code = request.session.pop('referral_code', None)
                if ref_code:
                    referrer = User.objects.filter(referral_code=ref_code.upper().strip()).first()
                    if referrer:
                        Referral.objects.create(
                            referrer=referrer,
                            referred_school=new_school,
                            school_name_at_signup=new_school.name
                        )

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

                # Notify site admins that a new school is awaiting approval
                try:
                    notify_email = getattr(settings, 'SCHOOL_APPROVAL_NOTIFY_EMAIL', '') or settings.EMAIL_HOST_USER
                    notify_cc = [e for e in getattr(settings, 'SCHOOL_APPROVAL_NOTIFY_CC', [
                        'collinskibowen@gmail.com', 'wecarecenter790@gmail.com'
                    ]) if e != notify_email]
                    EmailMessage(
                        subject=f"New school pending approval: {new_school.name} ({new_school.code})",
                        body=(
                            f"A new school has registered and is awaiting approval.\n\n"
                            f"School: {new_school.name} ({new_school.code})\n"
                            f"Phone: {new_school.phone or '-'}\n"
                            f"Admin email: {user_email or '-'}\n"
                            f"Admin username: {generated_username}\n\n"
                            f"Review it in the master schools admin."
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        to=[notify_email],
                        cc=notify_cc,
                    ).send(fail_silently=True)
                except Exception:
                    pass

                return render(request, 'portal/setup_success.html', {
                    'username': generated_username,
                    'password': temp_password,
                    'school_name': school_name,
                    'school_code': school_code,
                    'is_pending': new_school.approval_status == School.ApprovalStatus.PENDING,
                })
        except Exception as e:
            messages.error(request, f"An error occurred during setup: {str(e)}. Please try again.")
            return render(request, 'portal/setup_school.html')

    return render(request, 'portal/setup_school.html')

@admin_required
def activity_logs(request):
    """Admin-only audit trail of mutating actions performed by school members."""
    school = request.user.school

    # Purge logs older than one week.
    if request.method == 'POST' and request.POST.get('action') == 'purge_old':
        cutoff = timezone.now() - timedelta(days=7)
        deleted, _ = ActivityLog.objects.filter(
            school=school, created_at__lt=cutoff
        ).delete()
        messages.success(
            request, f"Deleted {deleted} log entr{'y' if deleted == 1 else 'ies'} older than 7 days."
        )
        return redirect('portal:activity_logs')

    logs = ActivityLog.objects.filter(school=school).select_related('user')

    member_id = request.GET.get('member', '').strip()
    category = request.GET.get('category', '').strip().upper()
    q = request.GET.get('q', '').strip()
    date_from = request.GET.get('from', '').strip()
    date_to = request.GET.get('to', '').strip()

    if member_id.isdigit():
        logs = logs.filter(user_id=int(member_id))
    if category in ('CREATE', 'UPDATE', 'DELETE', 'OTHER'):
        logs = logs.filter(category=category)
    if q:
        logs = logs.filter(Q(action__icontains=q) | Q(path__icontains=q) | Q(details__icontains=q))
    if date_from:
        logs = logs.filter(created_at__date__gte=date_from)
    if date_to:
        logs = logs.filter(created_at__date__lte=date_to)

    paginator = Paginator(logs, 50)
    page_obj = paginator.get_page(request.GET.get('page'))

    members = User.objects.filter(school=school).order_by('first_name', 'username')

    return render(request, 'portal/activity_logs.html', {
        'logs': page_obj,
        'page_obj': page_obj,
        'members': members,
        'member_id': member_id,
        'category': category,
        'q': q,
        'date_from': date_from,
        'date_to': date_to,
        'active': 'activity_logs',
    })


@login_required
def pending_approval(request):
    """Holding page for schools awaiting admin approval."""
    school = request.user.school
    if not school or school.approval_status == School.ApprovalStatus.APPROVED:
        return redirect('portal:dashboard')
    return render(request, 'portal/pending_approval.html', {
        'school': school,
        'is_rejected': school.approval_status == School.ApprovalStatus.REJECTED,
        'setup_creds': {
            'username': request.session.get('setup_u'),
            'password': request.session.get('setup_p'),
            'school_code': request.session.get('setup_c'),
        } if request.session.get('setup_u') else None,
    })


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

    # RESTRICTED: Support staff cannot access the main dashboard
    if user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff should use their dedicated dashboard.")
        return redirect('portal:support_staff_home')

    # RESTRICTED: Parents should use their dedicated dashboard
    if user.role == User.Role.PARENT:
        return redirect('portal:parent_dashboard')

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
            pass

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
    # command-center attention metrics
    attention = {}
    try:
        from .models_portals import AdmissionEnquiry, AdmissionApplication, ExamSchedule
        attention['enquiries'] = AdmissionEnquiry.objects.filter(school=school, status='NEW').count()
        attention['applications'] = AdmissionApplication.objects.filter(
            school=school, status__in=['APPLIED', 'APPROVED']).count()
        attention['draft_schedules'] = ExamSchedule.objects.filter(school=school, status='DRAFT').count()
    except Exception:
        pass
    attention['marks_missing'] = Mark.objects.filter(school=school, score__isnull=True).count()
    attention['unpaid'] = Invoice.objects.filter(school=school, status__in=['UNPAID', 'PARTIAL']).count()         if 'Invoice' in dir() else 0
    attention['upcoming_evals'] = Assessment.objects.filter(
        school=school, start_date__gte=timezone.now().date()).count() if hasattr(Assessment, 'start_date') else 0

    context = {
        'school': school,
        'student_count': student_count,
        'teacher_count': teacher_count,
        'grade_count': grade_count,
        'attention': attention,
        'is_admin': user.role == User.Role.ADMIN,
        # Get recent students added to this school
        'recent_students': Student.objects.filter(school=school, is_alumni=False).order_by('-id')[:5],
        'pending_reset_count': PasswordResetRequest.objects.filter(
            school=school, status=PasswordResetRequest.Status.PENDING
        ).count() if user.role == User.Role.ADMIN else 0,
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
def bulk_upload_students_lookup(request):
    """
    Lightweight lookup endpoint for the client-side student bulk uploader.
    Returns the selected grade/stream metadata, existing admission numbers,
    and all available pathways.
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access denied'}, status=403)

    school = request.user.school
    stream_id = request.GET.get('stream_id')
    grade_id = request.GET.get('grade_id')

    if not stream_id and not grade_id:
        return JsonResponse({'error': 'stream_id or grade_id is required'}, status=400)

    if stream_id:
        stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
        grade = stream.grade
    else:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        if grade.streams.exists():
            return JsonResponse({'error': f'Grade {grade.name} has defined streams; select a stream.'}, status=400)
        stream = None

    existing_adms = list(Student.objects.filter(school=school).values_list('admission_number', flat=True))
    max_adm = 0
    for adm in existing_adms:
        try:
            num = int(str(adm).strip())
            if num > max_adm:
                max_adm = num
        except (ValueError, TypeError):
            pass

    pathways = list(Pathway.objects.all().values('id', 'name', 'code'))

    return JsonResponse({
        'stream': {'id': stream.id, 'name': stream.name, 'grade_id': grade.id, 'grade_name': grade.name} if stream else None,
        'grade': {'id': grade.id, 'name': grade.name, 'requires_pathway': grade.requires_pathway},
        'max_admission_number': max_adm,
        'existing_admission_numbers': existing_adms,
        'pathways': pathways,
    })


@login_required
def bulk_upload_students(request):
    """
    RESTRICTED: Only administrators can perform bulk student uploads.
    Client-side parsing now supplies JSON records; this view validates and
    renders the confirmation screen, then saves confirmed records.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can perform bulk uploads.")
        return redirect('portal:dashboard')

    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')


    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            return _save_bulk_upload_students(request, school)

        records_json = request.POST.get('records')
        if records_json:
            try:
                students_data = json.loads(records_json)
            except json.JSONDecodeError:
                messages.error(request, "Invalid data submitted. Please try uploading again.")
                return redirect(request.get_full_path())
            return _preview_bulk_upload_students(request, school, students_data)

        messages.error(request, "Bulk upload requires JavaScript. If JavaScript is enabled, please use the Upload & Review button.")
        return redirect(request.get_full_path())

    return render(request, 'portal/students/bulk_upload_form.html', {'grades': grades})

def _save_bulk_upload_students(request, school):
    first_names = request.POST.getlist('first_name')
    last_names = request.POST.getlist('last_name')
    genders = request.POST.getlist('gender')
    admission_numbers = request.POST.getlist('admission_number')
    assessment_numbers = request.POST.getlist('assessment_number')
    stream_ids = request.POST.getlist('stream_id')
    grade_ids = request.POST.getlist('grade_id')
    pathway_ids = request.POST.getlist('pathway_id')

    n = len(first_names)
    created_count = 0
    failed_rows = []

    adms = [admission_numbers[i].strip() for i in range(n) if i < len(admission_numbers) and admission_numbers[i].strip()]
    seen_adms = set()
    duplicate_upload_adms = set()
    for adm in adms:
        if adm in seen_adms:
            duplicate_upload_adms.add(adm)
        seen_adms.add(adm)

    existing_adms = set(Student.objects.filter(admission_number__in=seen_adms, school=school).values_list('admission_number', flat=True))

    stream_id_set = {int(stream_ids[i]) for i in range(n) if i < len(stream_ids) and stream_ids[i]}
    grade_id_set = {int(grade_ids[i]) for i in range(n) if i < len(grade_ids) and grade_ids[i]}
    pathway_id_set = {int(pathway_ids[i]) for i in range(n) if i < len(pathway_ids) and pathway_ids[i]}

    stream_map = {s.id: s for s in StreamDefinition.objects.filter(id__in=stream_id_set, school=school).select_related('grade')}
    grade_map = {g.id: g for g in GradeDefinition.objects.filter(id__in=grade_id_set, school=school)}
    pathway_map = {p.id: p for p in Pathway.objects.filter(id__in=pathway_id_set)}
    all_pathways = list(Pathway.objects.all())

    for i in range(n):
        f_name = first_names[i].strip() if i < len(first_names) else ''
        l_name = last_names[i].strip() if i < len(last_names) else ''
        gender = genders[i] if i < len(genders) else ''
        adm = admission_numbers[i].strip() if i < len(admission_numbers) else ''
        asm = assessment_numbers[i].strip() if i < len(assessment_numbers) else ''
        sid = stream_ids[i] if i < len(stream_ids) else ''
        gid = grade_ids[i] if i < len(grade_ids) else ''
        pid = pathway_ids[i] if i < len(pathway_ids) else ''

        if not f_name or not l_name or not adm:
            failed_rows.append(f"Row {i+1}: Missing required fields.")
            continue

        if adm in existing_adms or adm in duplicate_upload_adms:
            failed_rows.append(f"Row {i+1} ({adm}): ADM {adm} exists.")
            continue

        target_stream = None
        target_grade = None
        if sid:
            target_stream = stream_map.get(int(sid))
            if not target_stream:
                failed_rows.append(f"Row {i+1} ({adm}): Selected Stream not found.")
                continue
            target_grade = target_stream.grade
        else:
            if not gid:
                failed_rows.append(f"Row {i+1} ({adm}): Missing class assignment (stream or grade).")
                continue
            target_grade = grade_map.get(int(gid))
            if not target_grade:
                failed_rows.append(f"Row {i+1} ({adm}): Selected Grade not found.")
                continue
            if target_grade.streams.exists():
                failed_rows.append(f"Row {i+1} ({adm}): Grade {target_grade.name} has defined streams; select a stream instead.")
                continue

        pathway = None
        if target_grade.requires_pathway:
            if not pid:
                failed_rows.append(f"Row {i+1} ({adm}): Pathway is required for {target_grade.name}.")
                continue
            pathway = pathway_map.get(int(pid))
            if not pathway:
                pathway_names = ', '.join(p.name for p in all_pathways)
                failed_rows.append(f"Row {i+1} ({adm}): Selected pathway not found. Use: {pathway_names}.")
                continue

        try:
            with transaction.atomic():
                Student.objects.create(
                    first_name=f_name,
                    last_name=l_name,
                    gender=gender if gender in ('M', 'F') else None,
                    admission_number=adm,
                    assessment_number=asm or None,
                    grade=target_grade,
                    stream=target_stream,
                    pathway=pathway,
                    school=school
                )
            created_count += 1
        except IntegrityError as exc:
            failed_rows.append(f"Row {i+1} ({adm}): {exc}")
        except Exception as exc:
            failed_rows.append(f"Row {i+1} ({adm}): {exc}")

    if created_count > 0:
        messages.success(request, f"Successfully uploaded {created_count} students.")
        request.session['show_confetti'] = True

    if failed_rows:
        for error in failed_rows[:10]:
            messages.error(request, error)
        if len(failed_rows) > 10:
            messages.error(request, f"...and {len(failed_rows) - 10} more errors.")

    return redirect('portal:student_list')


def _preview_bulk_upload_students(request, school, students_data):
    if not isinstance(students_data, list):
        messages.error(request, "Invalid data submitted.")
        return redirect(request.get_full_path())

    adms = [str(s.get('admission_number', '')).strip() for s in students_data if s.get('admission_number')]
    seen_adms = set()
    duplicate_upload_adms = set()
    for adm in adms:
        if adm in seen_adms:
            duplicate_upload_adms.add(adm)
        seen_adms.add(adm)

    existing_adms = set(Student.objects.filter(admission_number__in=seen_adms, school=school).values_list('admission_number', flat=True))

    stream_ids = {int(s.get('stream_id')) for s in students_data if s.get('stream_id')}
    grade_ids = {int(s.get('grade_id')) for s in students_data if s.get('grade_id')}
    pathway_ids = {int(s.get('pathway_id')) for s in students_data if s.get('pathway_id')}

    stream_map = {s.id: s for s in StreamDefinition.objects.filter(id__in=stream_ids, school=school).select_related('grade')}
    grade_map = {g.id: g for g in GradeDefinition.objects.filter(id__in=grade_ids, school=school)}
    pathway_map = {p.id: p for p in Pathway.objects.filter(id__in=pathway_ids)}

    final_students = []
    has_errors = False
    has_pathways = False

    for s in students_data:
        row_idx = s.get('row_idx', '?')
        f_name = str(s.get('first_name', '')).strip()
        l_name = str(s.get('last_name', '')).strip()
        gender = s.get('gender', '')
        adm = str(s.get('admission_number', '')).strip()
        asm = str(s.get('assessment_number', '') or '').strip()
        sid = s.get('stream_id')
        gid = s.get('grade_id')
        pid = s.get('pathway_id')
        pathway_name = str(s.get('pathway_name', '') or '').strip()
        is_auto_adm = bool(s.get('is_auto_adm', False))
        grade_requires_pathway = bool(s.get('grade_requires_pathway', False))

        error = None
        if not f_name or not l_name or not adm:
            error = "Missing required fields."
        elif adm in existing_adms or adm in duplicate_upload_adms:
            error = f"ADM {adm} exists."

        target_stream = None
        target_grade = None
        pathway_obj = None
        if not error:
            if sid:
                target_stream = stream_map.get(int(sid))
                if not target_stream:
                    error = "Selected Stream not found."
                else:
                    target_grade = target_stream.grade
            else:
                if gid:
                    target_grade = grade_map.get(int(gid))
                if not target_grade:
                    error = "Selected Grade not found."
                elif target_grade.streams.exists():
                    error = f"Grade {target_grade.name} has defined streams; select a stream instead."

            if target_grade and target_grade.requires_pathway:
                if not pid:
                    error = f"Pathway is required for {target_grade.name}."
                else:
                    pathway_obj = pathway_map.get(int(pid))
                    if not pathway_obj:
                        error = "Selected pathway not found."
                    else:
                        pathway_name = pathway_obj.name

        if error:
            has_errors = True

        if pathway_name or pathway_obj or grade_requires_pathway:
            has_pathways = True

        final_students.append({
            'row_idx': row_idx,
            'first_name': f_name,
            'last_name': l_name,
            'gender': gender,
            'admission_number': adm,
            'assessment_number': asm,
            'grade_name': target_grade.name if target_grade else (s.get('grade_name') or ''),
            'stream_name': target_stream.name if target_stream else (s.get('stream_name') or ''),
            'stream_id': target_stream.id if target_stream else (sid or ''),
            'grade_id': target_grade.id if target_grade else (gid or ''),
            'pathway_name': pathway_name,
            'pathway_id': pathway_obj.id if pathway_obj else (pid or ''),
            'error': error,
            'is_auto_adm': is_auto_adm,
            'grade_requires_pathway': grade_requires_pathway,
        })

    return render(request, 'portal/students/bulk_upload_confirm.html', {
        'students': final_students,
        'has_errors': has_errors,
        'has_pathways': has_pathways,
    })


@login_required
def add_teacher(request):
    """
    RESTRICTED: Only administrators can add new teachers or staff members to the system.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can add teachers.")
        return redirect('portal:dashboard')

    school = request.user.school
    current_year = timezone.now().year
    default_password = f"{school.code.replace(' ', '')}{current_year}"

    if request.method == 'POST':
        f_name = request.POST.get('first_name', '').strip()
        l_name = request.POST.get('last_name', '').strip()
        # System Role dropdown: 'TEACHER' or one of the AdminRole keys
        # (blueprint §5 — admin posts sign in as Administrator + get a ribbon).
        system_role = request.POST.get('system_role', 'TEACHER')
        admin_role = system_role if system_role in AdminRole.values else ''
        role = User.Role.ADMIN if admin_role else User.Role.TEACHER
        extra_duties = [d for d in request.POST.getlist('extra_duties')
                        if d in AdminRole.values and d != admin_role]
        phone = request.POST.get('phone', '').strip()[:20]
        email = request.POST.get('email', '').strip()[:150]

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
            email=email,
            school=school,
            role=role
        )
        
        new_user.set_password(default_password)
        new_user.save()
        
        profile = TeacherProfile(
            user=new_user,
            school=school,
            first_name=f_name,
            last_name=l_name,
            must_change_password=True,
            admin_role=admin_role,
            extra_duties=extra_duties,
            phone=phone,
        )
        if request.FILES.get('photo'):
            profile.photo = request.FILES['photo']
        profile.save()
        
        messages.success(request, f"Teacher {f_name} added!")
        return render(request, 'portal/teachers/add_teacher.html', {
            'created': True,
            'username': username,
            'password': default_password,
            'name': f"{f_name} {l_name}",
            'role': AdminRole(admin_role).label if admin_role else new_user.get_role_display(),
            'school_name': school.name,
            'school_code': school.code
        })

    return render(request, 'portal/teachers/add_teacher.html', {
        'school_code': school.code.lower(),
        'default_password': default_password,
        'admin_roles': AdminRole.choices,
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

        # System Role: 'TEACHER', 'ADMIN' (legacy admin login without a named
        # post — pre-AdminRole accounts) or an AdminRole key (=> ADMIN login).
        system_role = request.POST.get('system_role')
        if system_role is not None:
            if system_role == User.Role.ADMIN:
                teacher.admin_role = ''
                user.role = User.Role.ADMIN
            else:
                teacher.admin_role = system_role if system_role in AdminRole.values else ''
                user.role = User.Role.ADMIN if teacher.admin_role else User.Role.TEACHER
        else:
            user.role = request.POST.get('role', user.role)

        # A user cannot strip their own admin access (mirrors mobile API rule).
        if user.pk == request.user.pk and user.role != User.Role.ADMIN:
            user.role = User.Role.ADMIN
            teacher.admin_role = ''
            messages.warning(request, "You cannot remove your own admin access.")

        teacher.extra_duties = [d for d in request.POST.getlist('extra_duties')
                                if d in AdminRole.values and d != teacher.admin_role]
        teacher.phone = request.POST.get('phone', '').strip()[:20]
        user.email = request.POST.get('email', user.email or '').strip()[:150]

        teacher.assigned_level = request.POST.get('assigned_level') or None

        if request.FILES.get('photo'):
            teacher.photo = request.FILES['photo']
        if request.POST.get('clear_photo') == 'true' and teacher.photo:
            teacher.photo.delete(save=False)
            teacher.photo = None

        new_password = request.POST.get('password')
        if new_password:
            user.set_password(new_password)

        teacher.save()
        user.save()

        messages.success(request, f"Profile for {teacher.first_name} updated successfully.")
        next_url = request.GET.get('next') or 'portal:teacher_list'
        return redirect(next_url)

    return render(request, 'portal/teachers/edit_teacher.html', {
        'teacher': teacher,
        'roles': User.Role.choices,
        'admin_roles': AdminRole.choices,
        'learning_stages': LearningStage.choices,
        # Pre-AdminRole admins: ADMIN login with no named (or a stale) post —
        # offer that state explicitly so saving the form doesn't demote them.
        'legacy_admin': (user.role == User.Role.ADMIN
                         and teacher.admin_role not in AdminRole.values),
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
    log_activity(request, f"Deleted teacher {name}", category='DELETE')
    
    messages.success(request, f"Teacher {name} has been removed from the system.")
    return redirect('portal:teacher_list')

# ----------------------------------------------------------------------
# Parent Management Views
# ----------------------------------------------------------------------
@login_required
def parent_list(request):
    """List all parents for the school."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage parents.")
        return redirect('portal:dashboard')
    
    # RESTRICTED: Parents cannot access parent management
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access parent management.")
        return redirect('portal:parent_dashboard')
    
    parents = User.objects.filter(school=request.user.school, role=User.Role.PARENT)
    return render(request, 'portal/parents/parent_list.html', {'parents': parents, 'school': request.user.school, 'active': 'parents'})

@login_required
def edit_parent(request, pk):
    """Edit parent details."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can edit parents.")
        return redirect('portal:dashboard')
    
    # RESTRICTED: Parents cannot access parent management
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access parent management.")
        return redirect('portal:parent_dashboard')
    
    parent = get_object_or_404(User, id=pk, school=request.user.school, role=User.Role.PARENT)
    
    if request.method == 'POST':
        parent.first_name = request.POST.get('first_name', '').strip()
        parent.last_name = request.POST.get('last_name', '').strip()
        parent.email = request.POST.get('email', '').strip()
        
        new_password = request.POST.get('password')
        if new_password:
            parent.set_password(new_password)
        
        parent.save()
        messages.success(request, f"Parent {parent.get_full_name()} updated successfully.")
        return redirect('portal:parent_list')
    
    # Get linked students for this parent
    linked_students = ParentStudentLink.objects.filter(parent=parent).select_related('student')
    
    return render(request, 'portal/parents/edit_parent.html', {
        'parent': parent,
        'linked_students': linked_students,
        'active': 'parents'
    })

@login_required
@require_POST
def delete_parent(request, pk):
    """Delete a parent."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete parents.")
        return redirect('portal:dashboard')
    
    # RESTRICTED: Parents cannot access parent management
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access parent management.")
        return redirect('portal:parent_dashboard')
    
    parent = get_object_or_404(User, id=pk, school=request.user.school, role=User.Role.PARENT)
    name = parent.get_full_name() or parent.username
    
    # Delete parent (this will also delete ParentStudentLink via CASCADE)
    parent.delete()
    log_activity(request, f"Deleted parent {name}", category='DELETE')
    
    messages.success(request, f"Parent {name} has been removed from the system.")
    return redirect('portal:parent_list')

@login_required
def add_student(request):
    """
    RESTRICTED: Only Administrators can add students.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can add students.")
        return redirect('portal:dashboard')
    
    from .models import Pathway

    school = request.user.school

    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    from .models import SchoolEnabledPathway
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
        ).distinct().prefetch_related('tracks')

    # Subject combinations offered per pathway/track (from the pathway selector config)
    pathway_combinations = {}
    for pathway in pathways:
        tracks_payload = []
        for track in pathway.tracks.all():
            tracks_payload.append({
                'id': track.id,
                'name': track.name,
                'combinations': _track_subject_combinations(school, track),
            })
        pathway_combinations[str(pathway.id)] = tracks_payload



    if request.method == 'POST':
        f_name = request.POST.get('first_name', '').strip()
        l_name = request.POST.get('last_name', '').strip()

        if len(f_name.split()) > 1 or len(l_name.split()) > 1:
            messages.error(request, "Only a single name is allowed in each box (no spaces).")
            return redirect(request.get_full_path())

        stream_id = request.POST.get('stream')
        grade_id = request.POST.get('grade_id')

        selected_stream = None
        target_grade = None

        if stream_id:
            selected_stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            target_grade = selected_stream.grade

        else:
            # grade-only enrollment
            if not grade_id:
                messages.error(request, "Please select a Stream or Grade.")
                return redirect(request.get_full_path())
            target_grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
            # If grade has streams, require selecting a stream
            if target_grade.streams.exists():
                messages.error(request, f"Grade {target_grade.name} has defined streams; please select a stream.")
                return redirect(request.get_full_path())

        # Check if pathway is required for this grade
        track = None
        subject_combination = ''
        if target_grade and target_grade.requires_pathway:
            pathway_id = request.POST.get('pathway')
            if not pathway_id:
                messages.error(request, f"Pathway selection is required for {target_grade.name}.")
                return redirect(request.get_full_path())
            try:
                pathway = Pathway.objects.get(id=pathway_id)
            except Pathway.DoesNotExist:
                messages.error(request, "Selected pathway not found.")
                return redirect(request.get_full_path())

            # Subject combination -> determines the student's track
            track_id = request.POST.get('track')
            subject_combination = (request.POST.get('subject_combination') or '').strip()

            pathway_tracks = pathway_combinations.get(str(pathway.id), [])
            combos_available = any(t['combinations'] for t in pathway_tracks)

            if track_id:
                track = Track.objects.filter(id=track_id, pathway=pathway).first()
                if not track:
                    messages.error(request, "Selected track does not belong to the chosen pathway.")
                    return redirect(request.get_full_path())

            if combos_available:
                if not track or not subject_combination:
                    messages.error(request, "Please select a subject combination for this pathway.")
                    return redirect(request.get_full_path())
                valid_codes = {
                    c['code']
                    for t in pathway_tracks if t['id'] == track.id
                    for c in t['combinations']
                }
                if subject_combination not in valid_codes:
                    messages.error(request, "Selected subject combination is not valid for this track.")
                    return redirect(request.get_full_path())
            else:
                track = None
                subject_combination = ''
        else:
            pathway = None

        try:
            student = Student.objects.create(
                first_name=f_name,
                last_name=l_name,
                gender=request.POST.get('gender'),
                admission_number=request.POST.get('admission_number'),
                assessment_number=request.POST.get('assessment_number'),
                date_of_birth=parse_date(request.POST.get('date_of_birth', '') or '') or None,
                grade=target_grade,
                stream=selected_stream,
                pathway=pathway,
                track=track,
                subject_combination=subject_combination or None,
                school=school
            )
        except IntegrityError as exc:
            if 'unique_adm_per_school' in str(exc):
                messages.error(request, "Duplicate admission number for this school. Please use a different admission number.")
                return redirect(request.get_full_path())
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

    return render(request, 'portal/students/add_student_form.html', {
        'grades': grades,
        'pathways': pathways,
        'pathway_combinations': pathway_combinations,
    })


@login_required
def scan_student_register(request):
    """
    RESTRICTED:
    - Admins: Can scan registers for any grade/stream.
    - Class Teachers: Can only scan for their assigned stream.
    - Support Staff: Cannot scan registers.
    """
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot scan registers.")
        return redirect('portal:support_staff_home')

    school = request.user.school

    # Permission & Data Scope Check
    if request.user.role == User.Role.ADMIN:
        grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    else:
        teacher = getattr(request.user, 'teacher_profile', None)
        if teacher and teacher.is_class_teacher and teacher.assigned_grade_id:
            grades = GradeDefinition.objects.filter(id=teacher.assigned_grade_id).prefetch_related('streams')
        else:
            messages.error(request, "Access Denied: You are not authorized to scan registers or your class assignment is missing.")
            return redirect('portal:dashboard')

    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct()

    candidates = []
    raw_text = ""
    stage = ""
    target_grade = None
    selected_stream = None
    pathway = None

    if request.method == 'POST':
        stream_id = request.POST.get('stream')
        grade_id = request.POST.get('grade_id')
        selected_stream = None
        target_grade = None
        pathway = None

        if stream_id:
            selected_stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
            target_grade = selected_stream.grade

            if request.user.role != User.Role.ADMIN:
                if selected_stream.id != teacher.assigned_stream_id:
                    messages.error(request, "Access Denied: You can only scan registers for your own class.")
                    return redirect(request.get_full_path())
        else:
            if not grade_id:
                messages.error(request, "Please select a Stream or Grade.")
                return redirect(request.get_full_path())
            target_grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
            if request.user.role != User.Role.ADMIN and target_grade.id != teacher.assigned_grade_id:
                messages.error(request, "Access Denied: You can only scan registers for your own class.")
                return redirect(request.get_full_path())
            if target_grade.streams.exists():
                messages.error(request, f"Grade {target_grade.name} has defined streams; please select a stream.")
                return redirect(request.get_full_path())

        if target_grade and target_grade.requires_pathway:
            pathway_id = request.POST.get('pathway')
            if not pathway_id:
                messages.error(request, f"Pathway selection is required for {target_grade.name}.")
                return redirect(request.get_full_path())
            try:
                pathway = Pathway.objects.get(id=pathway_id)
            except Pathway.DoesNotExist:
                messages.error(request, "Selected pathway not found.")
                return redirect(request.get_full_path())

        if request.POST.get('confirm'):
            first_names = request.POST.getlist('first_name')
            last_names = request.POST.getlist('last_name')
            genders = request.POST.getlist('gender')
            admission_numbers = request.POST.getlist('admission_number')
            raw_text = request.POST.get('raw_text', '')

            missing = False
            for i in range(len(first_names)):
                fn = (first_names[i] or '').strip()
                ln = (last_names[i] or '').strip()
                adm = (admission_numbers[i] or '').strip()
                g = (genders[i] or '').strip() or None
                candidates.append({
                    'first_name': fn,
                    'last_name': ln,
                    'admission_number': adm,
                    'gender': g,
                    'raw_line': ''
                })
                if not fn or not ln or not adm:
                    missing = True

            if missing:
                messages.error(request, "First name, last name, and admission number are required for every student.")
                stage = 'confirm'
            else:
                students, errors = _save_ocr_candidates(candidates, school, target_grade, selected_stream, pathway)

                if students:
                    messages.success(request, f"Successfully added {len(students)} students from the scanned register.")
                for err in errors[:10]:
                    messages.warning(request, err)

                if not errors:
                    return redirect('portal:student_list')
                return redirect('portal:student_list')

        else:
            photos = request.FILES.getlist('register_photos')
            if not photos:
                photo = request.FILES.get('register_photo')
                if photo:
                    photos = [photo]

            if not photos:
                messages.error(request, "No register image provided. Upload a file or capture a photo.")
            elif len(photos) > 4:
                messages.error(request, "You can upload up to 4 images at a time.")
            else:
                try:
                    raw_texts = []
                    for photo in photos:
                        image_bytes = _compress_image_for_ocr(photo)
                        text = _call_ocr_space(image_bytes, filename=getattr(photo, 'name', 'register.jpg'))
                        raw_texts.append(text)

                    raw_text = "\n".join(raw_texts)

                    if not raw_text.strip():
                        messages.warning(request, "No readable text was found in the images. Try clearer photos.")
                    else:
                        candidates, errors = _extract_candidates(raw_text, school)
                        for err in errors[:10]:
                            messages.warning(request, err)
                        if candidates:
                            stage = 'confirm'
                        else:
                            messages.warning(request, "No students could be parsed from the images.")

                except ValueError as e:
                    messages.error(request, str(e))
                except requests.RequestException:
                    messages.error(request, "Could not reach the OCR service. Please check your internet connection and try again.")
                except Exception as e:
                    messages.error(request, f"An unexpected error occurred: {e}")

    return render(request, 'portal/students/scan_register.html', {
        'grades': grades,
        'pathways': pathways,
        'candidates': candidates,
        'raw_text': raw_text,
        'stage': stage,
        'target_grade': target_grade,
        'selected_stream': selected_stream,
        'pathway': pathway,
    })

@login_required
def teacher_list(request):
    # RESTRICTED: Support staff cannot access teacher management
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access teacher management.")
        return redirect('portal:support_staff_home')
    
    # RESTRICTED: Parents cannot access teacher management
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access teacher management.")
        return redirect('portal:parent_dashboard')
    
    teachers = TeacherProfile.objects.filter(
        school=request.user.school).select_related('user')
    pending_resets = PasswordResetRequest.objects.filter(
        school=request.user.school, status=PasswordResetRequest.Status.PENDING
    ).count()
    return render(request, 'portal/teachers/teacher_list.html', {
        'teachers': teachers, 'school': request.user.school,
        'pending_resets': pending_resets,
    })


@login_required
def teacher_signatures(request):
    """Admin page to upload / manage official signature images for teachers."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage teacher signatures.")
        return redirect('portal:dashboard')

    school = request.user.school

    if request.method == 'POST':
        teacher = get_object_or_404(
            TeacherProfile, pk=request.POST.get('teacher_id'), school=school
        )
        if request.POST.get('action') == 'remove':
            teacher.signature = None
            teacher.save(update_fields=['signature'])
            messages.success(request, f"Removed signature for {teacher.first_name} {teacher.last_name}.")
        else:
            sig_base64 = request.POST.get('signature_base64', '')
            if sig_base64 and ';base64,' in sig_base64:
                from django.core.files.base import ContentFile
                import base64
                import uuid
                fmt, imgstr = sig_base64.split(';base64,')
                ext = fmt.split('/')[-1]
                teacher.signature = ContentFile(
                    base64.b64decode(imgstr), name=f"teacher_sig_{uuid.uuid4()}.{ext}"
                )
                teacher.save(update_fields=['signature'])
                messages.success(request, f"Signature saved for {teacher.first_name} {teacher.last_name}.")
            else:
                messages.error(request, "Draw the signature on the pad first.")
        return redirect('portal:teacher_signatures')

    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    return render(request, 'portal/teachers/signatures.html', {
        'teachers': teachers,
        'active': 'teachers',
    })

def _normalize_teacher_name(item):
    """Extract first and second name from various key conventions."""
    first = ''
    second = ''

    for key in ('firstName', 'first_name', 'first'):
        if item.get(key):
            first = str(item[key]).strip()
            break

    for key in ('secondName', 'second_name', 'second', 'lastName', 'last_name', 'last'):
        if item.get(key):
            second = str(item[key]).strip()
            break

    if not first or not second:
        name = str(item.get('name', item.get('fullName', item.get('full_name', '')))).strip()
        if name:
            parts = name.split()
            first = parts[0]
            second = ' '.join(parts[1:]) if len(parts) > 1 else ''

    return first, second


def _bulk_create_teachers(school, teachers_data, assigned_level=None):
    """Create users and TeacherProfile records from a list of teacher data dicts."""
    current_year = timezone.now().year
    generated_password = f"{school.code.replace(' ', '')}{current_year}"
    created_accounts = []
    skipped_count = 0

    for teacher_data in teachers_data:
        first_name, second_name = _normalize_teacher_name(teacher_data)

        if not first_name or not second_name:
            skipped_count += 1
            continue

        # Use the first word of first_name and the last word of second_name for the username
        first_part = first_name.split()[0].lower()
        last_part = second_name.split()[-1].lower()

        # Generate username matching single upload format: firstname.lastname@schoolcode
        username = f"{first_part}.{last_part}@{school.code.lower()}"

        # Check for username collisions and add random number if needed
        if User.objects.filter(username=username).exists():
            username = f"{first_part}{random.randint(10,99)}@{school.code.lower()}"

        # Check again with new username
        if User.objects.filter(username=username).exists():
            skipped_count += 1
            continue

        user = User.objects.create(
            username=username,
            first_name=first_name,
            last_name=second_name,
            school=school,
            role=User.Role.TEACHER
        )
        user.set_password(generated_password)
        user.save()

        TeacherProfile.objects.create(
            user=user,
            school=school,
            first_name=first_name,
            last_name=second_name,
            assigned_level=assigned_level,
            must_change_password=True
        )

        created_accounts.append({
            'first_name': first_name,
            'second_name': second_name,
            'username': username,
            'password': generated_password,
        })

    return created_accounts, skipped_count


@login_required
@require_POST
def bulk_upload_teachers(request):
    """Handle bulk upload of teachers from Excel file."""
    try:
        data = json.loads(request.body)
        teachers_data = data.get('teachers', [])

        if not teachers_data:
            return JsonResponse({'success': False, 'error': 'No teacher data provided'})

        created_accounts, skipped_count = _bulk_create_teachers(request.user.school, teachers_data)

        return JsonResponse({
            'success': True,
            'created_count': len(created_accounts),
            'skipped_count': skipped_count
        })

    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


@login_required
def bulk_upload_teachers_ai(request):
    """AI-powered JSON bulk upload page for teachers with preview and confirm."""
    if request.user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    school = request.user.school
    summary = None
    preview_rows = []
    created_accounts = []
    assigned_level = request.POST.get('assigned_level', '') if request.method == 'POST' else ''
    json_payload = ''
    errors = []

    if request.method == 'POST':
        json_payload = request.POST.get('json_payload', '')
        try:
            data = json.loads(json_payload)
        except json.JSONDecodeError:
            errors.append('Invalid JSON. Please paste a valid JSON array or object.')
            data = []

        if not errors:
            teachers_data = data if isinstance(data, list) else data.get('teachers', [])

            if request.POST.get('confirmed'):
                created_accounts, skipped_count = _bulk_create_teachers(school, teachers_data, assigned_level=assigned_level or None)
                summary = {
                    'created': len(created_accounts),
                    'skipped': skipped_count,
                    'total': len(created_accounts) + skipped_count,
                }
            else:
                created_accounts = []
                current_year = timezone.now().year
                generated_password = f"{school.code.replace(' ', '')}{current_year}"
                for idx, item in enumerate(teachers_data, start=1):
                    first_name, second_name = _normalize_teacher_name(item)
                    if first_name and second_name:
                        first_part = first_name.split()[0].lower()
                        last_part = second_name.split()[-1].lower()
                        username = f"{first_part}.{last_part}@{school.code.lower()}"
                        preview_rows.append({
                            'row': idx,
                            'first_name': first_name,
                            'second_name': second_name,
                            'username': username,
                            'password': generated_password,
                            'valid': True,
                            'errors': [],
                        })
                    else:
                        preview_rows.append({
                            'row': idx,
                            'first_name': first_name or '—',
                            'second_name': second_name or '—',
                            'username': '—',
                            'password': '—',
                            'valid': False,
                            'errors': ['Could not parse first and second name'],
                        })

    return render(request, 'portal/teachers/teacher_bulk_upload_ai.html', {
        'summary': summary,
        'preview_rows': preview_rows,
        'created_accounts': created_accounts,
        'assigned_level': assigned_level,
        'learning_stages': LearningStage.choices,
        'json_payload': json_payload,
        'errors': errors,
    })

@login_required
def download_student_registry_excel(request):
    """Download student registry as Excel file, respecting the same filters as the list view."""
    school = request.user.school
    students = Student.objects.filter(school=school, is_alumni=False).select_related('grade', 'stream', 'pathway')

    search_query = request.GET.get('search', '').strip()
    if search_query:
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
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)

    sort_by = request.GET.get('sort', 'name')
    if sort_by == 'admission':
        students = students.order_by('admission_number', 'first_name', 'last_name')
    elif sort_by == 'assessment':
        students = students.order_by('assessment_number', 'first_name', 'last_name')
    else:
        students = students.order_by('first_name', 'last_name')

    # Create workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Student Registry"

    # Add headers
    headers = ['ID', 'Admission Number', 'Assessment Number', 'First Name', 'Last Name', 'Gender', 'Grade', 'Stream', 'Pathway', 'Is Alumni', 'Graduation Year']
    ws.append(headers)

    # Style the header row
    header_fill = openpyxl.styles.PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
    header_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)

    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    # Add student data
    for student in students:
        row_data = [
            student.id,
            student.admission_number,
            student.assessment_number or '',
            student.first_name,
            student.last_name,
            student.get_gender_display() or '',
            student.grade.name if student.grade else '',
            student.stream.name if student.stream else '',
            student.pathway.name if student.pathway else '',
            'Yes' if student.is_alumni else 'No',
            student.graduation_year or ''
        ]
        ws.append(row_data)
    
    # Auto-adjust column widths
    for column in ws.columns:
        max_length = 0
        column_letter = column[0].column_letter
        for cell in column:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column_letter].width = adjusted_width
    
    # Prepare response
    filter_label = 'all'
    if stream_id:
        stream = StreamDefinition.objects.filter(id=stream_id, school=school).select_related('grade').first()
        if stream:
            filter_label = f"{stream.grade.name}_{stream.name}"
    elif grade_id:
        grade = GradeDefinition.objects.filter(id=grade_id, school=school).first()
        if grade:
            filter_label = grade.name

    safe_filter = filter_label.replace(' ', '_')
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="student_registry_{safe_filter}_{timezone.now().date()}.xlsx"'

    # Save workbook to response
    wb.save(response)
    
    return response


# Senior School Pathway Selector Data Structure
SENIOR_SCHOOL_COMBINATIONS = {
    'STEM': {
        'PURE SCIENCES': [
            ['Advanced Mathematics', 'Biology', 'Agriculture'],
            ['Advanced Mathematics', 'Biology', 'Aviation'],
            ['Advanced Mathematics', 'Biology', 'Building Construction'],
            ['Advanced Mathematics', 'Biology', 'Business Studies'],
            ['Advanced Mathematics', 'Biology', 'Chemistry'],
            ['Advanced Mathematics', 'Biology', 'Computer Studies'],
            ['Advanced Mathematics', 'Biology', 'Electricity'],
            ['Advanced Mathematics', 'Biology', 'Geography'],
            ['Advanced Mathematics', 'Biology', 'Home Science'],
            ['Advanced Mathematics', 'Biology', 'Marine & Fisheries'],
            ['Advanced Mathematics', 'Biology', 'Metal Work'],
            ['Advanced Mathematics', 'Biology', 'Physics'],
            ['Advanced Mathematics', 'Biology', 'Power Mechanics'],
            ['Advanced Mathematics', 'Biology', 'Woodwork'],
            ['Advanced Mathematics', 'Chemistry', 'Agriculture'],
            ['Advanced Mathematics', 'Chemistry', 'Aviation'],
            ['Advanced Mathematics', 'Chemistry', 'Building Construction'],
            ['Advanced Mathematics', 'Chemistry', 'Business Studies'],
            ['Advanced Mathematics', 'Chemistry', 'Computer Studies'],
            ['Advanced Mathematics', 'Chemistry', 'Electricity'],
            ['Advanced Mathematics', 'Chemistry', 'Geography'],
            ['Advanced Mathematics', 'Chemistry', 'Home Science'],
            ['Advanced Mathematics', 'Chemistry', 'Marine & Fisheries'],
            ['Advanced Mathematics', 'Chemistry', 'Metal Work'],
            ['Advanced Mathematics', 'Chemistry', 'Physics'],
            ['Advanced Mathematics', 'Chemistry', 'Power Mechanics'],
            ['Advanced Mathematics', 'Chemistry', 'Wood Work'],
            ['Advanced Mathematics', 'General Science', 'Agriculture'],
            ['Advanced Mathematics', 'General Science', 'Aviation'],
            ['Advanced Mathematics', 'General Science', 'Building Construction'],
            ['Advanced Mathematics', 'General Science', 'Business Studies'],
            ['Advanced Mathematics', 'General Science', 'Computer Studies'],
            ['Advanced Mathematics', 'General Science', 'Electricity'],
            ['Advanced Mathematics', 'General Science', 'Geography'],
            ['Advanced Mathematics', 'General Science', 'Home Science'],
            ['Advanced Mathematics', 'General Science', 'Metal Work'],
            ['Advanced Mathematics', 'General Science', 'Power Mechanics'],
            ['Advanced Mathematics', 'General Science', 'Wood Work'],
            ['Advanced Mathematics', 'Physics', 'Agriculture'],
            ['Advanced Mathematics', 'Physics', 'Aviation'],
            ['Advanced Mathematics', 'Physics', 'Building & Construction'],
            ['Advanced Mathematics', 'Physics', 'Business Studies'],
            ['Advanced Mathematics', 'Physics', 'Computer Studies'],
            ['Advanced Mathematics', 'Physics', 'Electricity'],
            ['Advanced Mathematics', 'Physics', 'Geography'],
            ['Advanced Mathematics', 'Physics', 'Home Science'],
            ['Advanced Mathematics', 'Physics', 'Marine & Fisheries'],
            ['Advanced Mathematics', 'Physics', 'Metal Work'],
            ['Advanced Mathematics', 'Physics', 'Power Mechanics'],
            ['Advanced Mathematics', 'Physics', 'Woodwork'],
            ['Biology', 'Chemistry', 'Agriculture'],
            ['Biology', 'Chemistry', 'Aviation'],
            ['Biology', 'Chemistry', 'Building Construction'],
            ['Biology', 'Chemistry', 'Business Studies'],
            ['Biology', 'Chemistry', 'Computer Studies'],
            ['Biology', 'Chemistry', 'Electricity'],
            ['Biology', 'Chemistry', 'Geography'],
            ['Biology', 'Chemistry', 'Home Science'],
            ['Biology', 'Chemistry', 'Metal Work'],
            ['Biology', 'Chemistry', 'Power Mechanics'],
            ['Biology', 'Chemistry', 'Wood Work'],
            ['Biology', 'Physics', 'Agriculture'],
            ['Biology', 'Physics', 'Aviation'],
            ['Biology', 'Physics', 'Building Construction'],
            ['Biology', 'Physics', 'Business Studies'],
            ['Biology', 'Physics', 'Computer Studies'],
            ['Biology', 'Physics', 'Electricity'],
            ['Biology', 'Physics', 'Geography'],
            ['Biology', 'Physics', 'Home Science'],
            ['Biology', 'Physics', 'Metal Work'],
            ['Biology', 'Physics', 'Power Mechanics'],
            ['Biology', 'Physics', 'Wood Work'],
            ['Chemistry', 'Physics', 'Agriculture'],
            ['Chemistry', 'Physics', 'Aviation'],
            ['Chemistry', 'Physics', 'Building Construction'],
            ['Chemistry', 'Physics', 'Business Studies'],
            ['Chemistry', 'Physics', 'Computer Studies'],
            ['Chemistry', 'Physics', 'Electricity'],
            ['Chemistry', 'Physics', 'Geography'],
            ['Chemistry', 'Physics', 'Home Science'],
            ['Chemistry', 'Physics', 'Metal Work'],
            ['Chemistry', 'Physics', 'Power Mechanics'],
            ['Chemistry', 'Physics', 'Wood Work'],
        ],
        'APPLIED SCIENCES': [
            ['Agriculture', 'Business studies', 'Aviation'],
            ['Agriculture', 'Business studies', 'Biology'],
            ['Agriculture', 'Business studies', 'Building Construction'],
            ['Agriculture', 'Business studies', 'Chemistry'],
            ['Agriculture', 'Business studies', 'Computer Studies'],
            ['Agriculture', 'Business studies', 'Electricity'],
            ['Agriculture', 'Business studies', 'General Science'],
            ['Agriculture', 'Business studies', 'Geography'],
            ['Agriculture', 'Business studies', 'Marine and fisheries'],
            ['Agriculture', 'Business studies', 'Advanced Mathematics'],
            ['Agriculture', 'Business studies', 'Metal work'],
            ['Agriculture', 'Business studies', 'Physics'],
            ['Agriculture', 'Business studies', 'Power Mechanics'],
            ['Agriculture', 'Business studies', 'Woodwork'],
            ['Agriculture', 'Computer Studies', 'Aviation'],
            ['Agriculture', 'Computer Studies', 'Biology'],
            ['Agriculture', 'Computer Studies', 'Building Construction'],
            ['Agriculture', 'Computer Studies', 'Business Studies'],
            ['Agriculture', 'Computer Studies', 'Chemistry'],
            ['Agriculture', 'Computer Studies', 'Electricity'],
            ['Agriculture', 'Computer Studies', 'General Science'],
            ['Agriculture', 'Computer Studies', 'Geography'],
            ['Agriculture', 'Computer Studies', 'Home Science'],
            ['Agriculture', 'Computer Studies', 'Marine & Fisheries'],
            ['Agriculture', 'Computer Studies', 'Advanced Mathematics'],
            ['Agriculture', 'Computer Studies', 'Metal Work'],
            ['Agriculture', 'Computer Studies', 'Physics'],
            ['Agriculture', 'Computer Studies', 'Power Mechanics'],
            ['Agriculture', 'Computer Studies', 'Wood work'],
            ['Agriculture', 'Geography', 'Aviation'],
            ['Agriculture', 'Geography', 'Biology'],
            ['Agriculture', 'Geography', 'Building Construction'],
            ['Agriculture', 'Geography', 'Computer Science'],
            ['Agriculture', 'Geography', 'Electricity'],
            ['Agriculture', 'Geography', 'General Science'],
            ['Agriculture', 'Geography', 'Marine & Fisheries'],
            ['Agriculture', 'Geography', 'Advanced Mathematics'],
            ['Agriculture', 'Geography', 'Metal Work'],
            ['Agriculture', 'Geography', 'Physics'],
            ['Agriculture', 'Geography', 'Power Mechanics'],
            ['Agriculture', 'Geography', 'Wood work'],
            ['Agriculture', 'Home Science', 'Aviation'],
            ['Agriculture', 'Home Science', 'Biology'],
            ['Agriculture', 'Home Science', 'Building Construction'],
            ['Agriculture', 'Home Science', 'Business Studies'],
            ['Agriculture', 'Home Science', 'Chemistry'],
            ['Agriculture', 'Home Science', 'Electricity'],
            ['Agriculture', 'Home Science', 'General Science'],
            ['Agriculture', 'Home Science', 'Geography'],
            ['Agriculture', 'Home Science', 'Marine & Fisheries'],
            ['Agriculture', 'Home Science', 'Advanced Mathematics'],
            ['Agriculture', 'Home Science', 'Metal Work'],
            ['Agriculture', 'Home Science', 'Physics'],
            ['Agriculture', 'Home Science', 'Power Mechanics'],
            ['Agriculture', 'Home Science', 'Woodwork'],
            ['Computer Studies', 'Geography', 'Aviation'],
            ['Computer Studies', 'Geography', 'Biology'],
            ['Computer Studies', 'Geography', 'Building Construction'],
            ['Computer Studies', 'Geography', 'Chemistry'],
            ['Computer Studies', 'Geography', 'Electricity'],
            ['Computer Studies', 'Geography', 'General Science'],
            ['Computer Studies', 'Geography', 'Marine & Fisheries'],
            ['Computer Studies', 'Geography', 'Advanced Mathematics'],
            ['Computer Studies', 'Geography', 'Metal Work'],
            ['Computer Studies', 'Geography', 'Physics'],
            ['Computer Studies', 'Geography', 'Power Mechanics B'],
            ['Computer Studies', 'Geography', 'Wood work'],
            ['Computer Studies', 'Business studies', 'Aviation'],
            ['Computer Studies', 'Business studies', 'General Science'],
            ['Computer Studies', 'Business studies', 'Marine & Fisheries'],
            ['Computer Studies', 'Business studies', 'Physics'],
            ['Computer Studies', 'Business studies', 'Biology'],
            ['Computer Studies', 'Business studies', 'Building Construction'],
            ['Computer Studies', 'Business studies', 'Chemistry'],
            ['Computer Studies', 'Business studies', 'Electricity'],
            ['Computer Studies', 'Business studies', 'Geography'],
            ['Computer Studies', 'Business studies', 'Advanced Mathematics'],
            ['Computer Studies', 'Business studies', 'Metal Work'],
            ['Computer Studies', 'Business studies', 'Power Mechanics'],
            ['Computer Studies', 'Business studies', 'Wood Work'],
            ['Computer Studies', 'Home Science', 'Aviation'],
            ['Computer Studies', 'Home Science', 'Biology'],
            ['Computer Studies', 'Home Science', 'Building Construction'],
            ['Computer Studies', 'Home Science', 'Business Studies'],
            ['Computer Studies', 'Home Science', 'Chemistry'],
            ['Computer Studies', 'Home Science', 'Electricity'],
            ['Computer Studies', 'Home Science', 'General Science'],
            ['Computer Studies', 'Home Science', 'Geography'],
            ['Computer Studies', 'Home Science', 'Marine & Fisheries'],
            ['Computer Studies', 'Home Science', 'Advanced Mathematics'],
            ['Computer Studies', 'Home Science', 'Metal Work'],
            ['Computer Studies', 'Home Science', 'Physics'],
            ['Computer Studies', 'Home Science', 'Power Mechanics'],
            ['Computer Studies', 'Home Science', 'Wood Work'],
        ],
        'TECHNICAL STUDIES': [
            ['Aviation', 'Business Studies', 'Biology'],
            ['Aviation', 'Business Studies', 'Chemistry'],
            ['Aviation', 'Business Studies', 'Computer Studies'],
            ['Aviation', 'Business Studies', 'General Science'],
            ['Aviation', 'Business Studies', 'Geography'],
            ['Aviation', 'Business Studies', 'Home Science'],
            ['Aviation', 'Business Studies', 'Marine & Fisheries'],
            ['Aviation', 'Business Studies', 'Advanced Mathematics'],
            ['Aviation', 'Business Studies', 'Media Technology'],
            ['Aviation', 'Business Studies', 'Physics'],
            ['Aviation', 'General Science', 'Agriculture'],
            ['Aviation', 'General Science', 'Business Studies'],
            ['Aviation', 'General Science', 'Computer Studies'],
            ['Aviation', 'General Science', 'Home Science'],
            ['Aviation', 'General Science', 'Marine & Fisheries'],
            ['Aviation', 'General Science', 'Advanced Mathematics'],
            ['Aviation', 'General Science', 'Media Technology'],
            ['Aviation', 'General Science', 'Power Mechanics'],
            ['Aviation', 'Geography', 'Biology'],
            ['Aviation', 'Geography', 'Business Studies'],
            ['Aviation', 'Geography', 'Chemistry'],
            ['Aviation', 'Geography', 'Computer Studies'],
            ['Aviation', 'Geography', 'General Science'],
            ['Aviation', 'Geography', 'Home Science'],
            ['Aviation', 'Geography', 'Marine & Fisheries'],
            ['Aviation', 'Geography', 'Advanced Mathematics'],
            ['Aviation', 'Geography', 'Media Technology'],
            ['Aviation', 'Geography', 'Physics'],
            ['Building Construction', 'Business Studies', 'Biology'],
            ['Building Construction', 'Business Studies', 'Chemistry'],
            ['Building Construction', 'Business Studies', 'Computer Studies'],
            ['Building Construction', 'Business Studies', 'General Science'],
            ['Building Construction', 'Business Studies', 'Geography'],
            ['Building Construction', 'Business Studies', 'Home Science'],
            ['Building Construction', 'Business Studies', 'Marine & Fisheries'],
            ['Building Construction', 'Business Studies', 'Advanced Mathematics'],
            ['Building Construction', 'Business Studies', 'Media Technology'],
            ['Building Construction', 'Business Studies', 'Physics'],
            ['Building Construction', 'General Science', 'Computer Studies'],
            ['Building Construction', 'General Science', 'Geography'],
            ['Building Construction', 'General Science', 'Home Science'],
            ['Building Construction', 'General Science', 'Marine & Fisheries'],
            ['Building Construction', 'General Science', 'Advanced Mathematics'],
            ['Building Construction', 'General Science', 'Media Technology'],
            ['Building Construction', 'Geography', 'Biology'],
            ['Building Construction', 'Geography', 'Chemistry'],
            ['Building Construction', 'Geography', 'Computer Studies'],
            ['Building Construction', 'Geography', 'Home Science'],
            ['Building Construction', 'Geography', 'Marine & Fisheries'],
            ['Building Construction', 'Geography', 'Advanced Mathematics'],
            ['Building Construction', 'Geography', 'Media Technology'],
            ['Building Construction', 'Geography', 'Physics'],
            ['Electricity', 'Business Studies', 'Biology'],
            ['Electricity', 'Business Studies', 'Chemistry'],
            ['Electricity', 'Business Studies', 'Computer Studies'],
            ['Electricity', 'Business Studies', 'Geography'],
            ['Electricity', 'Business Studies', 'Home Science'],
            ['Electricity', 'Business Studies', 'Marine & Fisheries'],
            ['Electricity', 'Business Studies', 'Advanced Mathematics'],
            ['Electricity', 'Business Studies', 'Media Technology'],
            ['Electricity', 'Business Studies', 'Physics'],
            ['Electricity', 'General Science', 'Computer Studies'],
            ['Electricity', 'General Science', 'Home Science'],
            ['Electricity', 'General Science', 'Marine & Fisheries'],
            ['Electricity', 'General Science', 'Advanced Mathematics'],
            ['Electricity', 'General Science', 'Media Technology'],
            ['Electricity', 'Geography', 'Biology'],
            ['Electricity', 'Geography', 'Chemistry'],
            ['Electricity', 'Geography', 'Computer Studies'],
            ['Electricity', 'Geography', 'Home Science'],
            ['Electricity', 'Geography', 'Marine & Fisheries'],
            ['Electricity', 'Geography', 'Advanced Mathematics'],
            ['Electricity', 'Geography', 'Media Technology'],
            ['Electricity', 'Geography', 'Physics'],
            ['Marine & Fisheries', 'Business Studies', 'Biology'],
            ['Marine & Fisheries', 'Business Studies', 'Chemistry'],
            ['Marine & Fisheries', 'Business Studies', 'Computer Studies'],
            ['Marine & Fisheries', 'Business Studies', 'General Science'],
            ['Marine & Fisheries', 'Business Studies', 'Geography'],
            ['Marine & Fisheries', 'Business Studies', 'Home Science'],
            ['Marine & Fisheries', 'Business Studies', 'Advanced Mathematics'],
            ['Marine & Fisheries', 'Business Studies', 'Media Technology'],
            ['Marine & Fisheries', 'Business Studies', 'Physics'],
            ['Marine & Fisheries', 'General Science', 'Computer Studies'],
            ['Marine & Fisheries', 'General Science', 'Home Science'],
            ['Marine & Fisheries', 'General Science', 'Advanced Mathematics'],
            ['Marine & Fisheries', 'General Science', 'Media Technology'],
            ['Marine & Fisheries', 'Geography', 'Biology'],
            ['Marine & Fisheries', 'Geography', 'Chemistry'],
            ['Marine & Fisheries', 'Geography', 'Computer Studies'],
            ['Marine & Fisheries', 'Geography', 'Home Science'],
            ['Marine & Fisheries', 'Geography', 'Advanced Mathematics'],
            ['Marine & Fisheries', 'Geography', 'Media Technology'],
            ['Marine & Fisheries', 'Geography', 'Physics'],
            ['Media Technology', 'Business Studies', 'Biology'],
            ['Media Technology', 'Business Studies', 'Chemistry'],
            ['Media Technology', 'Business Studies', 'Computer Studies'],
            ['Media Technology', 'Business Studies', 'Geography'],
            ['Media Technology', 'Business Studies', 'Home Science'],
            ['Media Technology', 'Business Studies', 'Marine & Fisheries'],
            ['Media Technology', 'Business Studies', 'Advanced Mathematics'],
            ['Media Technology', 'Business Studies', 'Physics'],
            ['Media Technology', 'General Science', 'Computer Studies'],
            ['Media Technology', 'General Science', 'Home Science'],
            ['Media Technology', 'General Science', 'Marine & Fisheries'],
            ['Media Technology', 'General Science', 'Advanced Mathematics'],
            ['Media Technology', 'Geography', 'Biology'],
            ['Media Technology', 'Geography', 'Chemistry'],
            ['Media Technology', 'Geography', 'Computer Studies'],
            ['Media Technology', 'Geography', 'Home Science'],
            ['Media Technology', 'Geography', 'Marine & Fisheries'],
            ['Media Technology', 'Geography', 'Advanced Mathematics'],
            ['Media Technology', 'Geography', 'Physics'],
            ['Metal Work', 'Business Studies', 'Aviation'],
            ['Metal Work', 'Business Studies', 'Biology'],
            ['Metal Work', 'Business Studies', 'Chemistry'],
            ['Metal Work', 'Business Studies', 'Computer Studies'],
            ['Metal Work', 'Business Studies', 'General Science'],
            ['Metal Work', 'Business Studies', 'Geography'],
            ['Metal Work', 'Business Studies', 'Home Science'],
            ['Metal Work', 'Business Studies', 'Marine & Fisheries'],
            ['Metal Work', 'Business Studies', 'Advanced Mathematics'],
            ['Metal Work', 'Business Studies', 'Media Technology'],
            ['Metal Work', 'Business Studies', 'Physics'],
            ['Metal Work', 'General Science', 'Computer Studies'],
            ['Metal Work', 'General Science', 'Home Science'],
            ['Metal Work', 'General Science', 'Marine & Fisheries'],
            ['Metal Work', 'General Science', 'Advanced Mathematics'],
            ['Metal Work', 'General Science', 'Media Technology'],
            ['Metal Work', 'Geography', 'Biology'],
            ['Metal Work', 'Geography', 'Chemistry'],
            ['Metal Work', 'Geography', 'Computer Studies'],
            ['Metal Work', 'Geography', 'General Science'],
            ['Metal Work', 'Geography', 'Home Science'],
            ['Metal Work', 'Geography', 'Marine & Fisheries'],
            ['Metal Work', 'Geography', 'Advanced Mathematics'],
            ['Metal Work', 'Geography', 'Media Technology'],
            ['Metal Work', 'Geography', 'Physics'],
            ['Power Mechanics', 'Business Studies', 'Biology'],
            ['Power Mechanics', 'Business Studies', 'Chemistry'],
            ['Power Mechanics', 'Business Studies', 'Computer Studies'],
            ['Power Mechanics', 'Business Studies', 'General Science'],
            ['Power Mechanics', 'Business Studies', 'Geography'],
            ['Power Mechanics', 'Business Studies', 'Home Science'],
            ['Power Mechanics', 'Business Studies', 'Marine & Fisheries'],
            ['Power Mechanics', 'Business Studies', 'Advanced Mathematics'],
            ['Power Mechanics', 'Business Studies', 'Media Technology'],
            ['Power Mechanics', 'Business Studies', 'Physics'],
            ['Power Mechanics', 'General Science', 'Computer Studies'],
            ['Power Mechanics', 'General Science', 'Home Science'],
            ['Power Mechanics', 'General Science', 'Marine & Fisheries'],
            ['Power Mechanics', 'General Science', 'Advanced Mathematics'],
            ['Power Mechanics', 'General Science', 'Media Technology'],
            ['Power Mechanics', 'Geography', 'Biology'],
            ['Power Mechanics', 'Geography', 'Chemistry'],
            ['Power Mechanics', 'Geography', 'Computer Studies'],
            ['Power Mechanics', 'Geography', 'Home Science'],
            ['Power Mechanics', 'Geography', 'Marine & Fisheries'],
            ['Power Mechanics', 'Geography', 'Advanced Mathematics'],
            ['Power Mechanics', 'Geography', 'Media Technology'],
            ['Power Mechanics', 'Geography', 'Physics'],
            ['Wood Work', 'Business Studies', 'Biology'],
            ['Wood Work', 'Business Studies', 'Chemistry'],
            ['Wood Work', 'Business Studies', 'Computer Studies'],
            ['Wood Work', 'Business Studies', 'General Science'],
            ['Wood Work', 'Business Studies', 'Geography'],
            ['Wood Work', 'Business Studies', 'Home Science'],
            ['Wood Work', 'Business Studies', 'Marine & Fisheries'],
            ['Wood Work', 'Business Studies', 'Advanced Mathematics'],
            ['Wood Work', 'Business Studies', 'Physics'],
            ['Wood Work', 'General Science', 'Computer Studies'],
            ['Wood Work', 'General Science', 'Geography'],
            ['Wood Work', 'General Science', 'Home Science'],
            ['Wood Work', 'General Science', 'Marine & Fisheries'],
            ['Wood Work', 'General Science', 'Advanced Mathematics'],
            ['Wood Work', 'General Science', 'Media Technology'],
            ['Wood Work', 'Geography', 'Biology'],
            ['Wood Work', 'Geography', 'Chemistry'],
            ['Wood Work', 'Geography', 'Computer Studies'],
            ['Wood Work', 'Geography', 'General Science'],
            ['Wood Work', 'Geography', 'Home Science'],
            ['Wood Work', 'Geography', 'Marine & Fisheries'],
            ['Wood Work', 'Geography', 'Advanced Mathematics'],
            ['Wood Work', 'Geography', 'Media Technology'],
            ['Wood Work', 'Geography', 'Physics'],
        ]
    },
    'SOCIAL SCIENCES': {
        'HUMANITIES & BUSINESS STUDIES': [
            ['Business Studies', 'History & Citizenship', 'Arabic'],
            ['Business Studies', 'History & Citizenship', 'Computer Studies'],
            ['Business Studies', 'History & Citizenship', 'CRE/IRE/HRE'],
            ['Business Studies', 'History & Citizenship', 'Fasihi ya Kiswahili'],
            ['Business Studies', 'History & Citizenship', 'French'],
            ['Business Studies', 'History & Citizenship', 'General Science'],
            ['Business Studies', 'History & Citizenship', 'Geography'],
            ['Business Studies', 'History & Citizenship', 'German'],
            ['Business Studies', 'History & Citizenship', 'Literature in English'],
            ['Business Studies', 'History & Citizenship', 'Mandarin'],
            ['Business Studies', 'History & Citizenship', 'Advanced Mathematics'],
            ['CRE/IRE/HRE', 'Business Studies', 'Arabic'],
            ['CRE/IRE/HRE', 'Business Studies', 'Computer Studies'],
            ['CRE/IRE/HRE', 'Business Studies', 'Fasihi ya Kiswahili'],
            ['CRE/IRE/HRE', 'Business Studies', 'French'],
            ['CRE/IRE/HRE', 'Business Studies', 'General Science'],
            ['CRE/IRE/HRE', 'Business Studies', 'Geography'],
            ['CRE/IRE/HRE', 'Business Studies', 'German'],
            ['CRE/IRE/HRE', 'Business Studies', 'History & Citizenship'],
            ['CRE/IRE/HRE', 'Business Studies', 'Literature in English'],
            ['CRE/IRE/HRE', 'Business Studies', 'Mandarin'],
            ['CRE/IRE/HRE', 'Business Studies', 'Advanced Mathematics'],
            ['CRE/IRE/HRE', 'Geography', 'Arabic'],
            ['CRE/IRE/HRE', 'Geography', 'Computer Studies'],
            ['CRE/IRE/HRE', 'Geography', 'Fasihi ya Kiswahili'],
            ['CRE/IRE/HRE', 'Geography', 'French'],
            ['CRE/IRE/HRE', 'Geography', 'General Science'],
            ['CRE/IRE/HRE', 'Geography', 'German'],
            ['CRE/IRE/HRE', 'Geography', 'Literature in English'],
            ['CRE/IRE/HRE', 'Geography', 'Mandarin'],
            ['CRE/IRE/HRE', 'Geography', 'Advanced Mathematics'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Arabic'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Computer Studies'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Fasihi ya Kiswahili'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'French'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'General Science'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Geography'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'German'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Literature in English'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Mandarin'],
            ['CRE/IRE/HRE', 'History & Citizenship', 'Advanced Mathematics'],
            ['Geography', 'Business Studies', 'Arabic'],
            ['Geography', 'Business Studies', 'Computer Studies'],
            ['Geography', 'Business Studies', 'Fasihi ya Kiswahili'],
            ['Geography', 'Business Studies', 'French'],
            ['Geography', 'Business Studies', 'General Science'],
            ['Geography', 'Business Studies', 'German'],
            ['Geography', 'Business Studies', 'Indigenous Language'],
            ['Geography', 'Business Studies', 'Literature in English'],
            ['Geography', 'Business Studies', 'Mandarin'],
            ['Geography', 'Business Studies', 'Advanced Mathematics'],
            ['Geography', 'Business Studies', 'Sign Language'],
            ['History & Citizenship', 'Geography', 'Arabic'],
            ['History & Citizenship', 'Geography', 'Business Studies'],
            ['History & Citizenship', 'Geography', 'Computer Studies'],
            ['History & Citizenship', 'Geography', 'CRE/IRE/HRE'],
            ['History & Citizenship', 'Geography', 'Fasihi ya Kiswahili'],
            ['History & Citizenship', 'Geography', 'French'],
            ['History & Citizenship', 'Geography', 'General Science'],
            ['History & Citizenship', 'Geography', 'German'],
            ['History & Citizenship', 'Geography', 'Literature in English'],
            ['History & Citizenship', 'Geography', 'Mandarin'],
            ['History & Citizenship', 'Geography', 'Advanced Mathematics'],
        ],
        'LANGUAGES & LITERATURE': [
            ['Arabic', 'French', 'Business Studies'],
            ['Arabic', 'French', 'Computer Studies'],
            ['Arabic', 'French', 'CRE/IRE/HRE'],
            ['Arabic', 'French', 'General Science'],
            ['Arabic', 'French', 'Geography'],
            ['Arabic', 'French', 'History & Citizenship'],
            ['Arabic', 'French', 'Mandarin'],
            ['Arabic', 'French', 'Advanced Mathematics'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Arabic'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Business Studies'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Chinese'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Computer Studies'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'CRE/IRE/HRE'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'French'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'General Science'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Geography'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'History & Citizenship'],
            ['Fasihi ya Kiswahili', 'Sign Language', 'Advanced Mathematics'],
            ['French', 'German', 'Business Studies'],
            ['French', 'German', 'Computer Studies'],
            ['French', 'German', 'CRE/IRE/HRE'],
            ['French', 'German', 'General Science'],
            ['French', 'German', 'Geography'],
            ['French', 'German', 'History & Citizenship'],
            ['French', 'German', 'Advanced Mathematics'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Arabic'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Business Studies'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Computer Studies'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'CRE/IRE/HRE'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'French'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'General Science'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Geography'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'German'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'History & Citizenship'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Mandarin'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Advanced Mathematics'],
            ['Indigenous Language', 'Fasihi ya Kiswahili', 'Sign Language'],
            ['Indigenous Language', 'Literature in English', 'Arabic'],
            ['Indigenous Language', 'Literature in English', 'Business Studies'],
            ['Indigenous Language', 'Literature in English', 'Computer Studies'],
            ['Indigenous Language', 'Literature in English', 'CRE/IRE/HRE'],
            ['Indigenous Language', 'Literature in English', 'Fasihi ya Kiswahili'],
            ['Indigenous Language', 'Literature in English', 'French'],
            ['Indigenous Language', 'Literature in English', 'General Science'],
            ['Indigenous Language', 'Literature in English', 'Geography'],
            ['Indigenous Language', 'Literature in English', 'German'],
            ['Indigenous Language', 'Literature in English', 'History & Citizenship'],
            ['Indigenous Language', 'Literature in English', 'Mandarin'],
            ['Indigenous Language', 'Literature in English', 'Advanced Mathematics'],
            ['Indigenous Language', 'Literature in English', 'Sign Language'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Arabic'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Business Studies'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Computer Studies'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'French'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Geography'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'History & Citizenship'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Mandarin'],
            ['Literature in English', 'Fasihi ya Kiswahili', 'Sign Language'],
            ['Mandarin', 'French', 'Business Studies'],
            ['Mandarin', 'French', 'Computer Studies'],
            ['Mandarin', 'French', 'CRE/IRE/HRE'],
            ['Mandarin', 'French', 'General Science'],
            ['Mandarin', 'French', 'Geography'],
            ['Mandarin', 'French', 'History & Citizenship'],
            ['Mandarin', 'French', 'Mathematics'],
            ['Sign Language', 'Arabic', 'Business Studies'],
            ['Sign Language', 'Arabic', 'Computer Studies'],
            ['Sign Language', 'Arabic', 'CRE/IRE/HRE'],
            ['Sign Language', 'Arabic', 'French'],
            ['Sign Language', 'Arabic', 'General Science'],
            ['Sign Language', 'Arabic', 'Geography'],
            ['Sign Language', 'Arabic', 'History & Citizenship'],
            ['Sign Language', 'Arabic', 'Mandarin'],
            ['Sign Language', 'Arabic', 'Advanced Mathematics'],
        ]
    },
    'ARTS & SPORTS': {
        'ARTS': [
            ['Fine Arts, Theatre & Film', 'Arabic'],
            ['Fine Arts, Theatre & Film', 'Biology'],
            ['Fine Arts, Theatre & Film', 'Business Studies'],
            ['Fine Arts, Theatre & Film', 'Computer Studies'],
            ['Fine Arts, Theatre & Film', 'CRE/IRE/HRE'],
            ['Fine Arts, Theatre & Film', 'Fasihi ya Kiswahili'],
            ['Fine Arts, Theatre & Film', 'French'],
            ['Fine Arts, Theatre & Film', 'General Science'],
            ['Fine Arts, Theatre & Film', 'Geography'],
            ['Fine Arts, Theatre & Film', 'German'],
            ['Fine Arts, Theatre & Film', 'History & Citizenship'],
            ['Fine Arts, Theatre & Film', 'Literature in English'],
            ['Fine Arts, Theatre & Film', 'Mandarin'],
            ['Fine Arts, Theatre & Film', 'Advanced Mathematics'],
            ['Fine Arts, Theatre & Film', 'Sports & Recreation'],
            ['Music & Dance', 'Fine Arts', 'Arabic'],
            ['Music & Dance', 'Fine Arts', 'Biology'],
            ['Music & Dance', 'Fine Arts', 'Business Studies'],
            ['Music & Dance', 'Fine Arts', 'Computer Studies'],
            ['Music & Dance', 'Fine Arts', 'CRE/IRE/HRE'],
            ['Music & Dance', 'Fine Arts', 'Fasihi ya Kiswahili'],
            ['Music & Dance', 'Fine Arts', 'French'],
            ['Music & Dance', 'Fine Arts', 'General Science'],
            ['Music & Dance', 'Fine Arts', 'Geography'],
            ['Music & Dance', 'Fine Arts', 'German'],
            ['Music & Dance', 'Fine Arts', 'History & Citizenship'],
            ['Music & Dance', 'Fine Arts', 'Literature in English'],
            ['Music & Dance', 'Fine Arts', 'Mandarin'],
            ['Music & Dance', 'Fine Arts', 'Advanced Mathematics'],
            ['Music & Dance', 'Fine Arts', 'Sports & Recreation'],
            ['Music & Dance', 'Fine Arts', 'Theatre & Film'],
            ['Theatre & Film', 'Music & Dance', 'Arabic'],
            ['Theatre & Film', 'Music & Dance', 'Biology'],
            ['Theatre & Film', 'Music & Dance', 'Business Studies'],
            ['Theatre & Film', 'Music & Dance', 'Computer Studies'],
            ['Theatre & Film', 'Music & Dance', 'CRE/IRE/HRE'],
            ['Theatre & Film', 'Music & Dance', 'Fasihi ya Kiswahili'],
            ['Theatre & Film', 'Music & Dance', 'French'],
            ['Theatre & Film', 'Music & Dance', 'General Science'],
            ['Theatre & Film', 'Music & Dance', 'Geography'],
            ['Theatre & Film', 'Music & Dance', 'German'],
            ['Theatre & Film', 'Music & Dance', 'History & Citizenship'],
            ['Theatre & Film', 'Music & Dance', 'Literature in English'],
            ['Theatre & Film', 'Music & Dance', 'Mandarin'],
            ['Theatre & Film', 'Music & Dance', 'Advanced Mathematics'],
            ['Theatre & Film', 'Music & Dance', 'Sports & Recreation'],
        ],
        'SPORTS & RECREATION': [
            ['Sports & Recreation', 'Biology', 'Arabic'],
            ['Sports & Recreation', 'Biology', 'Business Studies'],
            ['Sports & Recreation', 'Biology', 'Computer Studies'],
            ['Sports & Recreation', 'Biology', 'CRE/IRE/HRE'],
            ['Sports & Recreation', 'Biology', 'Fasihi ya Kiswahili'],
            ['Sports & Recreation', 'Biology', 'French'],
            ['Sports & Recreation', 'Biology', 'Geography'],
            ['Sports & Recreation', 'Biology', 'German'],
            ['Sports & Recreation', 'Biology', 'History & Citizenship'],
            ['Sports & Recreation', 'Biology', 'Literature in English'],
            ['Sports & Recreation', 'Biology', 'Mandarin'],
            ['Sports & Recreation', 'Biology', 'Advanced Mathematics'],
            ['Sports & Recreation', 'Biology', 'Media Technology'],
            ['Sports & Recreation', 'General Science', 'Arabic'],
            ['Sports & Recreation', 'General Science', 'Business Studies'],
            ['Sports & Recreation', 'General Science', 'Computer Studies'],
            ['Sports & Recreation', 'General Science', 'CRE/IRE/HRE'],
            ['Sports & Recreation', 'General Science', 'Fasihi ya Kiswahili'],
            ['Sports & Recreation', 'General Science', 'French'],
            ['Sports & Recreation', 'General Science', 'Geography'],
            ['Sports & Recreation', 'General Science', 'German'],
            ['Sports & Recreation', 'General Science', 'History & Citizenship'],
            ['Sports & Recreation', 'General Science', 'Literature in English'],
            ['Sports & Recreation', 'General Science', 'Mandarin'],
            ['Sports & Recreation', 'General Science', 'Advanced Mathematics'],
            ['Sports & Recreation', 'General Science', 'Media Technology'],
        ]
    }
}


@login_required
def senior_school_pathway_selector(request):
    """Senior School Pathway Selector for Grade 10, 11, 12 students."""
    school = request.user.school
    
    # Check if school has senior secondary grades
    has_senior_secondary = GradeDefinition.objects.filter(
        school=school, 
        requires_pathway=True
    ).exists()
    
    if not has_senior_secondary:
        messages.warning(request, "Pathway selector is only available for Grade 10, 11, and 12.")
        return redirect('portal:subject_setup')
    
    # Ensure pathways and tracks exist in database
    _ensure_senior_school_pathways()
    
    grades = GradeDefinition.objects.filter(
        school=school, 
        requires_pathway=True
    ).prefetch_related('streams')
    
    students = Student.objects.filter(
        school=school,
        grade__requires_pathway=True,
        is_alumni=False
    ).select_related('grade', 'stream', 'pathway')
    
    context = {
        'school': school,
        'grades': grades,
        'students': students,
        'pathway_data': SENIOR_SCHOOL_COMBINATIONS,
        'has_senior_secondary': has_senior_secondary,
    }
    
    return render(request, 'portal/senior_school_pathway_selector.html', context)


def _ensure_senior_school_pathways():
    """Ensure all pathways and tracks from SENIOR_SCHOOL_COMBINATIONS exist in database."""
    from .models import Pathway, Track
    import hashlib
    
    # Create code mapping for tracks to ensure they fit in 20 chars
    track_code_map = {
        'PURE SCIENCES': 'PURE_SCI',
        'APPLIED SCIENCES': 'APP_SCI',
        'TECHNICAL STUDIES': 'TECH_STU',
        'HUMANITIES & BUSINESS STUDIES': 'HUM_BUS',
        'LANGUAGES & LITERATURE': 'LANG_LIT',
        'ARTS': 'ARTS',
        'SPORTS & RECREATION': 'SPRT_REC'
    }
    
    for pathway_name, tracks in SENIOR_SCHOOL_COMBINATIONS.items():
        # Generate a unique code for pathway (max 20 chars)
        pathway_code = pathway_name.upper().replace(' ', '_').replace('&', 'AND')[:20]
        
        # Create or get pathway using code to avoid duplicates
        pathway, created = Pathway.objects.get_or_create(
            code=pathway_code,
            defaults={
                'name': pathway_name,
                'description': f'{pathway_name} pathway for Senior Secondary School'
            }
        )
        
        # Update name if pathway already exists with different name
        if not created and pathway.name != pathway_name:
            pathway.name = pathway_name
            pathway.save()
        
        # Create or get tracks
        for track_name, combinations in tracks.items():
            # Use pre-defined code or generate a short hash-based code
            track_code = track_code_map.get(track_name)
            if not track_code:
                # Generate a short hash-based code
                track_hash = hashlib.md5(track_name.encode()).hexdigest()[:8].upper()
                track_code = f"TRK_{track_hash}"
            
            # Use (pathway, name) for unique constraint
            track, track_created = Track.objects.get_or_create(
                pathway=pathway,
                name=track_name,
                defaults={
                    'code': track_code,
                    'description': f'{track_name} track in {pathway_name}',
                    'suggested_subjects': combinations[0] if combinations else []
                }
            )
            
            # Update code and other fields if track already exists
            if not track_created:
                if track.code != track_code:
                    track.code = track_code
                if track.description != f'{track_name} track in {pathway_name}':
                    track.description = f'{track_name} track in {pathway_name}'
                if not track.suggested_subjects and combinations:
                    track.suggested_subjects = combinations[0]
                track.save()


@login_required
def load_pathway_configuration(request):
    """Load school's pathway configuration."""
    school = request.user.school
    
    # Subject name mapping for CBC variations to common database names
    SUBJECT_NAME_MAPPING = {
        'Advanced Mathematics': ['Advanced Computing', 'Advanced Mathematics', 'Additional Mathematics'],
        'Business Studies': ['Business Studies', 'Business', 'Commerce'],
        'Computer Studies': ['Computer Studies', 'Computer Science', 'ICT'],
        'CRE/IRE/HRE': ['Religious Education', 'CRE', 'IRE', 'HRE', 'Christian Religious Education', 'Islamic Religious Education', 'Hindu Religious Education'],
        'Fasihi ya Kiswahili': ['Fasihi ya Kiswahili', 'Kiswahili Literature', 'Kiswahili Fasihi'],
        'Literature in English': ['Literature in English', 'English Literature', 'Literature'],
        'General Science': ['General Science', 'Integrated Science', 'Science'],
        'Aviation': ['Aviation', 'Aviation Technology'],
        'Building Construction': ['Building Construction', 'Building & Construction', 'Construction'],
        'Electricity': ['Electricity', 'Electrical Technology', 'Electrical'],
        'Marine & Fisheries': ['Marine & Fisheries', 'Marine and Fisheries', 'Fisheries'],
        'Media Technology': ['Media Technology', 'Media Studies'],
        'Metal Work': ['Metal Work', 'Metalwork'],
        'Power Mechanics': ['Power Mechanics', 'Power Mechanics'],
        'Wood Work': ['Wood Work', 'Woodwork'],
        'Home Science': ['Home Science'],
        'Sports & Recreation': ['Sports & Recreation', 'Physical Education', 'PE', 'Sports'],
        'Fine Arts, Theatre & Film': ['Fine Arts', 'Theatre & Film', 'Art and Design', 'Drama'],
        'Music & Dance': ['Music & Dance', 'Music', 'Dance'],
        'Theatre & Film': ['Theatre & Film', 'Drama', 'Film Studies'],
        'History & Citizenship': ['History & Citizenship', 'History', 'Citizenship Education'],
        'Geography': ['Geography'],
        'French': ['French', 'French Language'],
        'German': ['German', 'German Language'],
        'Arabic': ['Arabic', 'Arabic Language'],
        'Mandarin': ['Mandarin', 'Chinese', 'Mandarin Chinese'],
        'Indigenous Language': ['Indigenous Language', 'Native Language', 'Mother Tongue'],
        'Sign Language': ['Sign Language', 'Kenyan Sign Language', 'KSL'],
    }
    
    # Load enabled pathways
    enabled_pathways = {}
    enabled_pathway_records = SchoolEnabledPathway.objects.filter(
        school=school,
        enabled=True
    ).select_related('pathway')
    
    for record in enabled_pathway_records:
        enabled_pathways[record.pathway.name] = True
    
    # Load enabled subjects per track
    enabled_subjects = {}
    tracks = Track.objects.filter(
        pathway__in=enabled_pathway_records.values_list('pathway', flat=True)
    ).select_related('pathway')
    
    for track in tracks:
        key = f"{track.pathway.name}-{track.name}"
        if track.available_subjects:
            # Get subject names from IDs (electives only; compulsory are added client-side)
            subject_names = []
            for subject_id in track.available_subjects:
                subject = Subject.objects.filter(id=subject_id, school=school).first()
                if subject:
                    subject_names.append(subject.name)
            enabled_subjects[key] = subject_names
    
    return JsonResponse({
        'success': True,
        'enabled_pathways': enabled_pathways,
        'enabled_subjects': enabled_subjects
    })


@login_required
def save_pathway_configuration(request):
    """Save school's pathway configuration."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid request method'})
    
    school = request.user.school
    
    # Subject name mapping for CBC variations to common database names
    SUBJECT_NAME_MAPPING = {
        'Advanced Mathematics': ['Advanced Computing', 'Advanced Mathematics', 'Additional Mathematics'],
        'Business Studies': ['Business Studies', 'Business', 'Commerce'],
        'Computer Studies': ['Computer Studies', 'Computer Science', 'ICT'],
        'CRE/IRE/HRE': ['Religious Education', 'CRE', 'IRE', 'HRE', 'Christian Religious Education', 'Islamic Religious Education', 'Hindu Religious Education'],
        'Fasihi ya Kiswahili': ['Fasihi ya Kiswahili', 'Kiswahili Literature', 'Kiswahili Fasihi'],
        'Literature in English': ['Literature in English', 'English Literature', 'Literature'],
        'General Science': ['General Science', 'Integrated Science', 'Science'],
        'Aviation': ['Aviation', 'Aviation Technology'],
        'Building Construction': ['Building Construction', 'Building & Construction', 'Construction'],
        'Electricity': ['Electricity', 'Electrical Technology', 'Electrical'],
        'Marine & Fisheries': ['Marine & Fisheries', 'Marine and Fisheries', 'Fisheries'],
        'Media Technology': ['Media Technology', 'Media Studies'],
        'Metal Work': ['Metal Work', 'Metalwork'],
        'Power Mechanics': ['Power Mechanics', 'Power Mechanics'],
        'Wood Work': ['Wood Work', 'Woodwork'],
        'Home Science': ['Home Science'],
        'Sports & Recreation': ['Sports & Recreation', 'Physical Education', 'PE', 'Sports'],
        'Fine Arts, Theatre & Film': ['Fine Arts', 'Theatre & Film', 'Art and Design', 'Drama'],
        'Music & Dance': ['Music & Dance', 'Music', 'Dance'],
        'Theatre & Film': ['Theatre & Film', 'Drama', 'Film Studies'],
        'History & Citizenship': ['History & Citizenship', 'History', 'Citizenship Education'],
        'Geography': ['Geography'],
        'French': ['French', 'French Language'],
        'German': ['German', 'German Language'],
        'Arabic': ['Arabic', 'Arabic Language'],
        'Mandarin': ['Mandarin', 'Chinese', 'Mandarin Chinese'],
        'Indigenous Language': ['Indigenous Language', 'Native Language', 'Mother Tongue'],
        'Sign Language': ['Sign Language', 'Kenyan Sign Language', 'KSL'],
    }
    
    try:
        data = json.loads(request.body)
        enabled_pathways = data.get('enabled_pathways', {})
        enabled_subjects = data.get('enabled_subjects', {})
        
        # Debug logging
        print(f"Saving configuration for school: {school.name}")
        print(f"Enabled pathways: {enabled_pathways}")
        print(f"Enabled subjects count: {len(enabled_subjects)}")
        
        # Update enabled pathways
        for pathway_name, is_enabled in enabled_pathways.items():
            pathway_code = pathway_name.upper().replace(' ', '_').replace('&', 'AND')[:20]
            pathway = Pathway.objects.filter(code=pathway_code).first()
            if pathway:
                school_enabled, _ = SchoolEnabledPathway.objects.get_or_create(
                    school=school,
                    pathway=pathway
                )
                school_enabled.enabled = is_enabled
                school_enabled.save()
                print(f"Updated pathway {pathway_name}: enabled={is_enabled}")
            else:
                print(f"Pathway not found: {pathway_name} (code: {pathway_code})")
        
        # Update enabled subjects per track
        for key, subject_names in enabled_subjects.items():
            parts = key.split('-', 1)
            if len(parts) == 2:
                pathway_name, track_name = parts
                pathway_code = pathway_name.upper().replace(' ', '_').replace('&', 'AND')[:20]
                
                pathway = Pathway.objects.filter(code=pathway_code).first()
                # Use name for track lookup since unique constraint is on (pathway, name)
                track = Track.objects.filter(pathway=pathway, name=track_name).first()
                
                if pathway and track:
                    # Get subject IDs from names with fuzzy matching
                    subject_ids = []
                    for subject_name in subject_names:
                        # Try mapping first
                        possible_names = SUBJECT_NAME_MAPPING.get(subject_name, [subject_name])
                        found = False
                        
                        for possible_name in possible_names:
                            # Try exact match
                            subject = Subject.objects.filter(name=possible_name, school=school).first()
                            if not subject:
                                # Try fuzzy match (case-insensitive, contains)
                                subject = Subject.objects.filter(name__icontains=possible_name, school=school).first()
                            
                            if subject:
                                subject_ids.append(subject.id)
                                print(f"Found subject: {subject.name} (ID: {subject.id}) - mapped from '{subject_name}'")
                                found = True
                                break
                        
                        if not found:
                            print(f"Subject not found: {subject_name} (tried: {possible_names})")
                    
                    track.available_subjects = subject_ids
                    track.save()
                    print(f"Updated track {track_name}: {len(subject_ids)} subjects saved")
                else:
                    print(f"Track not found: {key} (pathway: {pathway_name}, track: {track_name})")
        
        # Set compulsory subjects for every track in enabled pathways
        COMPULSORY_SUBJECT_SEARCHES = {
            'English': ['English'],
            'Community Service Learning (CSL)': ['Community Service Learning', 'CSL', 'Community Service'],
            'Core Mathematics': ['Core Mathematics'],
            'Essential Mathematics': ['Essential Mathematics'],
            'Kiswahili / Kenyan Sign Language (KSL)': ['Kiswahili', 'Kenyan Sign Language', 'KSL', 'Sign Language'],
        }

        for pathway_name, is_enabled in enabled_pathways.items():
            if not is_enabled:
                continue

            pathway_code = pathway_name.upper().replace(' ', '_').replace('&', 'AND')[:20]
            pathway = Pathway.objects.filter(code=pathway_code).first()
            if not pathway:
                continue

            maths_name = 'Core Mathematics' if pathway_name == 'STEM' else 'Essential Mathematics'
            compulsory_names = [
                'English',
                'Community Service Learning (CSL)',
                maths_name,
                'Kiswahili / Kenyan Sign Language (KSL)',
            ]

            subject_ids = []
            for name in compulsory_names:
                subject = None
                for token in COMPULSORY_SUBJECT_SEARCHES.get(name, [name]):
                    subject = Subject.objects.filter(school=school, name__icontains=token).first()
                    if subject:
                        break
                if not subject:
                    subject = Subject.objects.create(name=name, school=school, system='CBC')
                subject_ids.append(subject.id)

            # Make sure these subjects belong to the senior secondary category
            ss_cbc_cat, _ = GradeCategory.objects.get_or_create(code='SS_CBC', defaults={'name': 'Senior Secondary (CBE)'})
            for subject_id in subject_ids:
                subject = Subject.objects.get(id=subject_id)
                if ss_cbc_cat not in subject.grade_categories.all():
                    subject.grade_categories.add(ss_cbc_cat)

            for track in Track.objects.filter(pathway=pathway):
                track.compulsory_subjects = subject_ids
                track.save()
                print(f"Updated track {track.name} with {len(subject_ids)} compulsory subjects")

        # Remove core subjects from available_subjects so it only stores the 3 electives
        for pathway_name, is_enabled in enabled_pathways.items():
            if not is_enabled:
                continue
            pathway_code = pathway_name.upper().replace(' ', '_').replace('&', 'AND')[:20]
            pathway = Pathway.objects.filter(code=pathway_code).first()
            if not pathway:
                continue
            for track in Track.objects.filter(pathway=pathway):
                comp_ids = set(track.compulsory_subjects or [])
                electives = [sid for sid in (track.available_subjects or []) if sid not in comp_ids]
                if len(electives) > 3:
                    electives = electives[:3]
                track.available_subjects = electives
                track.save()

        return JsonResponse({'success': True, 'message': 'Configuration saved successfully'})
    
    except Exception as e:
        import traceback
        print(f"Error saving configuration: {str(e)}")
        print(traceback.format_exc())
        return JsonResponse({'success': False, 'error': str(e)})


@login_required
def update_student_pathway(request, pk):
    """AJAX endpoint to update student pathway."""
    student = get_object_or_404(Student, pk=pk, school=request.user.school)
    
    # Permission check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
            return JsonResponse({'success': False, 'error': 'Access Denied: You can only edit students in your own class.'})
    
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            pathway_id = data.get('pathway_id')
            
            # Validate that the student is in Grade 10, 11, or 12
            if student.grade.name not in ['Grade 10', 'Grade 11', 'Grade 12']:
                return JsonResponse({'success': False, 'error': 'Pathway can only be updated for students in Grade 10, 11, or 12.'})
            
            # Update pathway with proper validation
            if pathway_id:
                # Check if pathway is enabled for this school
                pathway = Pathway.objects.filter(
                    pk=pathway_id,
                    schoolenabledpathway__school=request.user.school,
                    schoolenabledpathway__enabled=True
                ).first()
                
                if not pathway:
                    return JsonResponse({'success': False, 'error': 'Pathway not found or not enabled for your school.'})

                student.pathway = pathway
            else:
                student.pathway = None

            # Track/subject combination are pathway-specific — reset on pathway change
            student.track = None
            student.subject_combination = None

            # Save to database with proper error handling
            student.save()
            
            return JsonResponse({'success': True, 'message': 'Pathway updated successfully.'})
            
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'error': 'Invalid JSON data.'})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)})
    
    return JsonResponse({'success': False, 'error': 'Invalid request method.'})


@login_required
def student_list(request):
    # RESTRICTED: Support staff cannot access student management
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access student management.")
        return redirect('portal:support_staff_home')
    
    # RESTRICTED: Parents cannot access student management
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access student management.")
        return redirect('portal:parent_dashboard')
    
    school = request.user.school
    # Only show active students (not alumni)
    students = Student.objects.filter(school=school, is_alumni=False).select_related('grade', 'stream', 'pathway', 'track')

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
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().prefetch_related('tracks').order_by('name')

    show_confetti = request.session.pop('show_confetti', False)

    return render(request, 'portal/students/student_list.html', {
        'students': students,
        'grades': grades,
        'pathways': pathways,
        'search_query': search_query,
        'selected_grade': grade_id,
        'selected_stream': stream_id,
        'sort_by': sort_by,
        'show_confetti': show_confetti,
        'show_assessment_no': students.filter(assessment_number__gt='').exists(),
    })


@login_required
def student_id_cards(request):
    """
    Student ID card designer: search/filter students, preview a printable
    ID card (front/back), upload a photo and download the card as PNG.
    """
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access student management.")
        return redirect('portal:support_staff_home')
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access student management.")
        return redirect('portal:parent_dashboard')

    school = request.user.school
    students = Student.objects.filter(
        school=school, is_alumni=False
    ).select_related('grade', 'stream').order_by('first_name', 'last_name')

    search_query = request.GET.get('search', '').strip()
    if search_query:
        students = students.filter(
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query) |
            Q(admission_number__icontains=search_query)
        )

    grade_id = request.GET.get('grade', '')
    if grade_id:
        students = students.filter(grade_id=grade_id)

    student_pk = request.GET.get('student')
    selected_student = None
    if student_pk:
        selected_student = Student.objects.filter(school=school, pk=student_pk).select_related('grade', 'stream').first()
    if not selected_student:
        selected_student = students.first()

    grades = GradeDefinition.objects.filter(school=school).order_by('name')

    return render(request, 'portal/students/id_cards.html', {
        'students': students[:200],
        'grades': grades,
        'selected_student': selected_student,
        'search_query': search_query,
        'selected_grade': grade_id,
        'valid_until': date(timezone.now().year + 4, 12, 31),
    })


@login_required
@require_POST
def student_id_photo(request, pk):
    """Upload/replace the photo used on a student's ID card."""
    student = get_object_or_404(Student, pk=pk, school=request.user.school)

    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
            messages.error(request, "Access Denied: You can only update photos for students in your own class.")
            return redirect('portal:student_id_cards')

    photo = request.FILES.get('photo')
    if not photo:
        messages.error(request, "No photo was uploaded.")
    else:
        student.photo = photo
        student.save(update_fields=['photo'])
        messages.success(request, f"Photo updated for {student.first_name} {student.last_name}.")

    return redirect(reverse('portal:student_id_cards') + f'?student={student.pk}')


# ----------------------------------------------------------------------
# Student ID card PDF (upgrade blueprint §2)
# ----------------------------------------------------------------------
def _id_card_students(request):
    """Resolve the learner set from GET params (single / stream / grade /
    explicit selection / whole school), sorted class-then-name for printing."""
    school = request.user.school
    qs = Student.objects.filter(school=school, is_alumni=False)

    if request.GET.get('student'):
        qs = qs.filter(pk=request.GET['student'])
    elif request.GET.get('students'):
        ids = [i for i in request.GET['students'].split(',') if i.strip().isdigit()]
        qs = qs.filter(pk__in=ids)
    elif request.GET.get('stream'):
        qs = qs.filter(stream_id=request.GET['stream'])
    elif request.GET.get('grade'):
        qs = qs.filter(grade_id=request.GET['grade'])
    # 'all' or no filter -> whole school

    return list(qs.select_related('grade', 'stream').order_by(
        'grade__sequence', 'stream__name', 'first_name', 'last_name'))


def _id_card_options(request):
    def _colour(v, default):
        v = (v or '').strip()
        return v if re.match(r'^#[0-9a-fA-F]{3,8}$', v) else default
    try:
        valid_until = datetime.strptime(request.GET.get('valid_until', ''), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        valid_until = date(timezone.now().year + 4, 12, 31)
    try:
        per_sheet = int(request.GET.get('layout', 10))
    except (TypeError, ValueError):
        per_sheet = 10
    if per_sheet not in (10, 8):
        per_sheet = 10
    return {
        'valid_until': valid_until,
        'per_sheet': per_sheet,
        'order': 'separate' if request.GET.get('order') == 'separate' else 'pairs',
        'primary': _colour(request.GET.get('primary'), '#2563eb'),
        'secondary': _colour(request.GET.get('secondary'), '#14b8a6'),
    }


@login_required
def student_id_cards_pdf(request):
    """Download PDF: single or bulk student ID cards (front + back, A4 sheets).

    With ``?preview=1`` renders a confirmation page first (card count +
    missing-photo warning list) per the blueprint print flow.
    """
    if request.user.role in (User.Role.SUPPORT_STAFF, User.Role.PARENT):
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')

    students = _id_card_students(request)
    opts = _id_card_options(request)
    school = request.user.school

    if not students:
        messages.error(request, "No students selected for printing.")
        return redirect('portal:student_id_cards')

    denied = pdf_gate_students(request, students)
    if denied:
        return denied

    if request.GET.get('preview') == '1':
        missing = [s for s in students if not s.photo]
        return render(request, 'portal/students/id_cards_pdf_confirm.html', {
            'students': students,
            'missing_photos': missing,
            'opts': opts,
            'pages': (len(students) + opts['per_sheet'] - 1) // opts['per_sheet'] * 2,
            'query': request.GET.urlencode(),
            'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
            'streams': StreamDefinition.objects.filter(school=school).select_related('grade').order_by('grade__sequence', 'name'),
        })

    from .idcards_pdf import build_id_cards_pdf

    def _verify_url(student):
        return request.build_absolute_uri(
            reverse('portal:student_id_verify', kwargs={'token': _student_id_token(student)})
        )

    pdf = build_id_cards_pdf(
        school, students, getattr(school, 'branding', None),
        valid_until=opts['valid_until'].strftime('%B %Y'),
        verify_url_for=_verify_url,
        per_sheet=opts['per_sheet'], order=opts['order'],
        primary=opts['primary'], secondary=opts['secondary'],
    )
    log_activity(request, f"Downloaded {len(students)} student ID card(s) as PDF",
                 category='OTHER')
    resp = HttpResponse(pdf, content_type='application/pdf')
    name = 'id-card' if len(students) == 1 else 'id-cards'
    resp['Content-Disposition'] = f'attachment; filename="{name}-{school.code}.pdf"'
    return resp


_id_signer = Signer(salt='student-idcard')


def _student_id_token(student):
    """Signed, URL-safe token embedding the student pk (used by card-back QR)."""
    return _id_signer.sign(f'idcard:{student.pk}:{student.admission_number}')


def student_id_verify(request, token):
    """Public card-back QR target: confirms the card belongs to a real learner.
    Shows name, class and school only (no marks, no contacts)."""
    try:
        raw = _id_signer.unsign(token)
        _, pk, adm = raw.split(':', 2)
    except (BadSignature, ValueError):
        return render(request, 'portal/students/id_verify.html', {'ok': False}, status=404)

    student = Student.objects.filter(
        pk=pk, admission_number=adm,
    ).select_related('school', 'grade', 'stream').first()
    return render(request, 'portal/students/id_verify.html', {
        'ok': bool(student),
        'student': student,
    })


@login_required
def staff_id_cards_pdf(request):
    """Download staff ID cards PDF (front + back, A4) — role ribbon printed on
    the photo badge (upgrade blueprint §5). Admin only."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')

    school = request.user.school
    denied = pdf_gate_school(request)
    if denied:
        return denied

    qs = TeacherProfile.objects.filter(school=school).select_related('user')
    if request.GET.get('teacher'):
        qs = qs.filter(pk=request.GET['teacher'])
    teachers = list(qs.order_by('first_name', 'last_name'))
    opts = _id_card_options(request)

    if not teachers:
        messages.error(request, "No staff selected for printing.")
        return redirect('portal:teacher_list')

    if request.GET.get('preview') == '1':
        return render(request, 'portal/students/staff_id_cards_pdf_confirm.html', {
            'teachers': teachers,
            'missing_photos': [t for t in teachers if not t.photo],
            'opts': opts,
            'pages': (len(teachers) + opts['per_sheet'] // 2 - 1) // (opts['per_sheet'] // 2),
        })

    from .idcards_pdf import build_staff_id_cards_pdf
    pdf = build_staff_id_cards_pdf(
        school, teachers, getattr(school, 'branding', None),
        valid_until=opts['valid_until'].strftime('%B %Y'),
        per_sheet=opts['per_sheet'], order=opts['order'],
        primary=opts['primary'], secondary=opts['secondary'],
    )
    log_activity(request, f"Downloaded {len(teachers)} staff ID card(s) as PDF",
                 category='OTHER')
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="staff-id-cards-{school.code}.pdf"'
    return resp


@login_required
def edit_student(request, pk):
    """
    RESTRICTED: Admins or the student's Class Teacher can edit student details.
    """
    student = get_object_or_404(Student, pk=pk, school=request.user.school)
    
    # Permission Check
    if request.user.role != User.Role.ADMIN:
        teacher = getattr(request.user, 'teacher_profile', None)
        if not _is_class_teacher_of_student(teacher, student):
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
        student.date_of_birth = parse_date(request.POST.get('date_of_birth', '') or '') or None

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
        if not _is_class_teacher_of_student(teacher, student):
            messages.error(request, "Access Denied: You can only delete students in your own class.")
            return redirect('portal:student_list')

    name = f"{student.first_name} {student.last_name}"
    adm_no = student.admission_number
    student.delete()
    log_activity(request, f"Deleted student {name} (Adm: {adm_no})", category='DELETE')
    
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
    denied = pdf_gate_school(request)
    if denied:
        return denied

    students = Student.objects.filter(school=school).select_related('grade', 'stream')
    
    # Get school branding
    from .models import SchoolBranding
    branding = SchoolBranding.objects.filter(school=school).first()
    
    from django.db.models import Q

    # Apply same filters as main list
    search_query = request.GET.get('search', '').strip()
    if search_query:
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
    from reportlab.lib.pagesizes import letter, A4, landscape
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
    
    # Compact header with school branding
    y = height - 0.75 * inch
    logo_drawn = False
    logo_height = 0
    logo_right = 0.5 * inch
    
    # Add logo if available (left-aligned)
    if branding and branding.logo:
        try:
            from reportlab.lib.utils import ImageReader
            logo_path = branding.logo.path
            if logo_path and os.path.exists(logo_path):
                logo = ImageReader(logo_path)
                logo_w, logo_h = logo.getSize()
                max_logo_height = 0.75 * inch
                max_logo_width = 1.5 * inch
                scale = min(max_logo_height / logo_h, max_logo_width / logo_w)
                scaled_width = logo_w * scale
                scaled_height = logo_h * scale
                logo_x = 0.5 * inch
                c.drawImage(logo, logo_x, y - scaled_height, 
                           width=scaled_width, height=scaled_height, mask='auto')
                logo_drawn = True
                logo_height = scaled_height
                logo_right = logo_x + scaled_width + 0.4 * inch
        except:
            pass  # If logo fails to load, continue without it
    
    # School details centered in the remaining header space
    school_display_name = branding.report_card_name if branding and branding.report_card_name else school.name
    if logo_drawn:
        details_center_x = width / 2
        details_y = min(y - 0.15 * inch, y - logo_height / 2 + 0.4 * inch)
    else:
        details_center_x = width / 2
        details_y = y
    
    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(details_center_x, details_y, school_display_name.upper())
    details_y -= 0.25 * inch
    
    # School info
    if school.motto:
        c.setFont("Helvetica-Oblique", 8)
        c.drawCentredString(details_center_x, details_y, school.motto)
        details_y -= 0.18 * inch
    if school.address:
        c.setFont("Helvetica", 8)
        c.drawCentredString(details_center_x, details_y, school.address.replace('\n', ' ').strip())
        details_y -= 0.18 * inch
    if school.phone:
        c.setFont("Helvetica", 8)
        c.drawCentredString(details_center_x, details_y, f"Phone: {school.phone}")
        details_y -= 0.18 * inch
    
    # Position y below the lowest header element
    if logo_drawn:
        y = min(y - logo_height, details_y)
    else:
        y = details_y
    
    # Document title
    y -= 0.25 * inch
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(width/2, y, "OFFICIAL STUDENT REGISTRY")
    y -= 0.25 * inch
    
    # Table layout constants
    table_right = 7.65 * inch
    first_col_x = 0.5 * inch
    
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

    c.setFont("Helvetica-Bold", 8)
    c.drawString(first_col_x, y, filter_text)
    c.drawRightString(table_right, y, f"Total: {students.count()}")
    
    # Class teacher information if applicable
    class_teacher_info = ""
    if stream_id:
        try:
            stream = StreamDefinition.objects.get(id=stream_id, school=school)
            class_teacher = TeacherProfile.objects.filter(
                Q(assigned_stream=stream) |
                Q(assigned_grade=stream.grade, assigned_stream__isnull=True),
                school=school,
                is_class_teacher=True
            ).first()
            if class_teacher:
                class_teacher_name = f"{class_teacher.first_name} {class_teacher.last_name}".strip()
                if not class_teacher_name:
                    class_teacher_name = class_teacher.user.get_full_name().strip()
                if class_teacher_name:
                    class_teacher_info = f"Class Teacher: {class_teacher_name}"
        except StreamDefinition.DoesNotExist:
            pass
    elif grade_id:
        try:
            grade = GradeDefinition.objects.get(id=grade_id, school=school)
            class_teacher = TeacherProfile.objects.filter(
                Q(assigned_grade=grade) |
                Q(assigned_stream__grade=grade),
                school=school,
                is_class_teacher=True
            ).first()
            if class_teacher:
                class_teacher_name = f"{class_teacher.first_name} {class_teacher.last_name}".strip()
                if not class_teacher_name:
                    class_teacher_name = class_teacher.user.get_full_name().strip()
                if class_teacher_name:
                    class_teacher_info = f"Class Teacher: {class_teacher_name}"
        except GradeDefinition.DoesNotExist:
            pass
    
    if class_teacher_info:
        y -= 0.18 * inch
        c.setFont("Helvetica", 8)
        c.drawString(0.5 * inch, y, class_teacher_info)
    
    y -= 0.15 * inch
    
    # Table Header
    headers = ["#", "ADM", "Student Name", "Gender", "Grade", "Stream", " ", " ", " ", " "]
    cols = [0.5, 0.75, 1.35, 3.35, 3.85, 4.45, 5.05, 5.70, 6.35, 7.00]
    col_widths = [0.25, 0.60, 2.00, 0.50, 0.60, 0.60, 0.65, 0.65, 0.65, 0.65]
    row_height = 0.19
    header_top = 0.12
    header_bottom = 0.10
    row_top = 0.12
    row_bottom = 0.07
    
    c.setFont("Helvetica-Bold", 8)
    # Draw header background
    c.setFillColorRGB(0.95, 0.95, 0.95)
    c.rect(first_col_x, y - header_bottom * inch, table_right - first_col_x, (header_top + header_bottom) * inch, fill=1)
    c.setFillColorRGB(0, 0, 0)
    
    for i, h in enumerate(headers):
        c.drawString(cols[i] * inch + 2, y, h)
    
    # Vertical lines for header
    for x in cols:
        c.line(x * inch, y + header_top * inch, x * inch, y - header_bottom * inch)
    c.line(table_right, y + header_top * inch, table_right, y - header_bottom * inch)
    
    y -= (header_top + header_bottom) * inch
    c.setFont("Helvetica", 8)
    
    for idx, s in enumerate(students, 1):
        if y < 0.6 * inch:
            # Close the bottom of the current page's grid
            c.line(first_col_x, y + row_top * inch, table_right, y + row_top * inch)
            c.showPage()
            
            # Redraw header with school branding on new page
            y = height - 0.75 * inch
            logo_drawn = False
            logo_height = 0
            logo_right = 0.5 * inch
            
            # Add logo if available (left-aligned)
            if branding and branding.logo:
                try:
                    from reportlab.lib.utils import ImageReader
                    logo_path = branding.logo.path
                    if logo_path and os.path.exists(logo_path):
                        logo = ImageReader(logo_path)
                        logo_w, logo_h = logo.getSize()
                        max_logo_height = 0.75 * inch
                        max_logo_width = 1.5 * inch
                        scale = min(max_logo_height / logo_h, max_logo_width / logo_w)
                        scaled_width = logo_w * scale
                        scaled_height = logo_h * scale
                        logo_x = 0.5 * inch
                        c.drawImage(logo, logo_x, y - scaled_height, 
                                   width=scaled_width, height=scaled_height, mask='auto')
                        logo_drawn = True
                        logo_height = scaled_height
                        logo_right = logo_x + scaled_width + 0.4 * inch
                except:
                    pass  # If logo fails to load, continue without it
            
            # School details centered in the remaining header space
            school_display_name = branding.report_card_name if branding and branding.report_card_name else school.name
            if logo_drawn:
                details_center_x = width / 2
                details_y = min(y - 0.15 * inch, y - logo_height / 2 + 0.4 * inch)
            else:
                details_center_x = width / 2
                details_y = y
            
            c.setFont("Helvetica-Bold", 12)
            c.drawCentredString(details_center_x, details_y, school_display_name.upper())
            details_y -= 0.25 * inch
            
            # School info
            if school.motto:
                c.setFont("Helvetica-Oblique", 8)
                c.drawCentredString(details_center_x, details_y, school.motto)
                details_y -= 0.18 * inch
            if school.address:
                c.setFont("Helvetica", 8)
                c.drawCentredString(details_center_x, details_y, school.address.replace('\n', ' ').strip())
                details_y -= 0.18 * inch
            if school.phone:
                c.setFont("Helvetica", 8)
                c.drawCentredString(details_center_x, details_y, f"Phone: {school.phone}")
                details_y -= 0.18 * inch
            
            # Position y below the lowest header element
            if logo_drawn:
                y = min(y - logo_height, details_y)
            else:
                y = details_y
            
            # Document title
            y -= 0.25 * inch
            c.setFont("Helvetica-Bold", 10)
            c.drawCentredString(width/2, y, "OFFICIAL STUDENT REGISTRY")
            y -= 0.25 * inch
            
            # Filter info
            c.setFont("Helvetica-Bold", 8)
            c.drawString(first_col_x, y, filter_text)
            c.drawRightString(table_right, y, f"Total: {students.count()}")
            
            # Class teacher info if applicable
            if class_teacher_info:
                y -= 0.18 * inch
                c.setFont("Helvetica", 8)
                c.drawString(0.5 * inch, y, class_teacher_info)
            
            y -= 0.15 * inch
            
            # Redraw table headers
            c.setFont("Helvetica-Bold", 8)
            c.setFillColorRGB(0.95, 0.95, 0.95)
            c.rect(first_col_x, y - header_bottom * inch, table_right - first_col_x, (header_top + header_bottom) * inch, fill=1)
            c.setFillColorRGB(0, 0, 0)
            for i, h in enumerate(headers):
                c.drawString(cols[i] * inch + 2, y, h)
            # Vertical lines for header on new page
            for x in cols:
                c.line(x * inch, y + header_top * inch, x * inch, y - header_bottom * inch)
            c.line(table_right, y + header_top * inch, table_right, y - header_bottom * inch)
            y -= (header_top + header_bottom) * inch
            c.setFont("Helvetica", 8)
            
        # Draw horizontal line above the row
        c.line(first_col_x, y + row_top * inch, table_right, y + row_top * inch)
        
        c.drawString(cols[0] * inch + 2, y, str(idx))
        c.drawString(cols[1] * inch + 2, y, s.admission_number)
        c.drawString(cols[2] * inch + 2, y, f"{s.first_name} {s.last_name}")
        c.drawString(cols[3] * inch + 2, y, s.get_gender_display() or "-")
        c.drawString(cols[4] * inch + 2, y, s.grade.name if s.grade else "-")
        c.drawString(cols[5] * inch + 2, y, s.stream.name if s.stream else "-")
        # Blank columns 6, 7, 8, 9 don't need drawing
        
        # Vertical lines for the row
        for x in cols:
            c.line(x * inch, y + row_top * inch, x * inch, y - row_bottom * inch)
        c.line(table_right, y + row_top * inch, table_right, y - row_bottom * inch)
        
        y -= row_height * inch

    # Bottom line for the last row
    c.line(first_col_x, y + row_top * inch, table_right, y + row_top * inch)

    add_pdf_watermark_and_footer(c, school)
    c.save()
    return response

@login_required
def structure_view(request):
    """
    Shows the school grades and streams. Only admins can access.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can access school structure.")
        return redirect('portal:dashboard')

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

    has_senior_grades = grades.filter(requires_pathway=True).exists()

    return render(request, 'portal/structure.html', {
        'grades': grades,
        'standard_grades': standard_grades,
        'is_admin': request.user.role == User.Role.ADMIN,
        'has_senior_grades': has_senior_grades,
    })


@login_required
def setup_wizard(request):
    """Multi-step setup wizard: School, Structure, Subjects, optional Pathways, Finish."""
    user = request.user

    if user.school and user.has_completed_setup:
        return redirect('portal:dashboard')

    step = request.GET.get('step', 'school')
    if step not in ('school', 'structure', 'subjects', 'pathways', 'finish'):
        step = 'school'

    if step == 'school':
        # Gate school creation behind an explicit "register" intent so a
        # teacher/staff member who signs in with Google can't accidentally
        # create a duplicate school just by landing here.
        if not user.school:
            if request.GET.get('intent') == 'register':
                request.session['school_setup_intent'] = 'register'
            if request.session.get('school_setup_intent') != 'register':
                if request.method == 'POST':
                    messages.error(request, "Please confirm you want to register a new school.")
                return render(request, 'portal/setup_gate.html')

        if request.method == 'POST' and not user.school:
            school_name = request.POST.get('school_name', '').strip()
            school_code = request.POST.get('school_code', '').strip().upper()
            recovery_email = request.POST.get('recovery_email', '').strip()
            school_phone = request.POST.get('school_phone', '').strip()
            accept_terms = request.POST.get('accept_terms')

            if not all([school_name, school_code, recovery_email, school_phone]):
                messages.error(request, "All fields are required.")
            else:
                try:
                    validate_email(recovery_email)
                except ValidationError:
                    messages.error(request, "Please enter a valid email address.")
                else:
                    cleaned_phone = re.sub(r'[\s\-\(\)]', '', school_phone)
                    if not re.match(r'^(?:\+?254|0)[71]\d{8}$', cleaned_phone):
                        messages.error(request, "Please enter a valid Kenyan phone number (e.g., 0712345678 or +254712345678).")
                    elif not accept_terms:
                        messages.error(request, "You must accept the terms and conditions.")
                    else:
                        mutable_post = request.POST.copy()
                        mutable_post['school_phone'] = cleaned_phone
                        request._post = mutable_post
                        school_setup(request)
                        if user.school_id:
                            request.session.pop('school_setup_intent', None)
        return render(request, 'portal/setup_wizard.html', {
            'step': step,
            'school_created': bool(user.school),
            'setup_creds': {
                'username': request.session.get('setup_u'),
                'password': request.session.get('setup_p'),
                'school_name': request.session.get('setup_s'),
                'school_code': request.session.get('setup_c'),
            } if user.school else None,
        })

    # Future steps require a school to exist
    if not user.school:
        return redirect('portal:setup_wizard')

    school = user.school
    has_senior = GradeCategory.objects.filter(
        code='SS_CBC',
        gradedefinition__school=school
    ).exists()

    if step == 'structure':
        standard_grades_data = [
            ("PP1", "KINDERGARTEN"), ("PP2", "KINDERGARTEN"),
            ("Grade 1", "LOWER_PRIMARY"), ("Grade 2", "LOWER_PRIMARY"), ("Grade 3", "LOWER_PRIMARY"),
            ("Grade 4", "UPPER_PRIMARY"), ("Grade 5", "UPPER_PRIMARY"), ("Grade 6", "UPPER_PRIMARY"),
            ("Grade 7", "JSS"), ("Grade 8", "JSS"), ("Grade 9", "JSS"),
            ("Grade 10", "SS_CBC"), ("Grade 11", "SS_CBC"), ("Grade 12", "SS_CBC"),
            ("Form 3", "SS_844"), ("Form 4", "SS_844")
        ]

        existing_map = {
            g.name: [s.name for s in g.streams.all()]
            for g in GradeDefinition.objects.filter(school=school).prefetch_related('streams')
        }

        structure_data = []
        for name, cat in standard_grades_data:
            structure_data.append({
                'name': name,
                'category_code': cat,
                'selected': name in existing_map,
                'streams': [{'name': s} for s in existing_map.get(name, [])]
            })

        return render(request, 'portal/setup_wizard.html', {
            'step': step,
            'structure_data': structure_data,
            'has_senior': has_senior,
        })

    if step == 'subjects':
        from .subject_presets import PREDEFINED_SUBJECTS
        if not GradeDefinition.objects.filter(school=school).exists():
            return redirect(f'{reverse("portal:setup_wizard")}?step=structure')

        categories = GradeCategory.objects.filter(gradedefinition__school=school).distinct()
        existing = {
            (cat.code, sub.name.lower())
            for sub in Subject.objects.filter(school=school).prefetch_related('grade_categories')
            for cat in sub.grade_categories.all()
        }

        subject_data = []
        for cat in categories:
            names = PREDEFINED_SUBJECTS.get(cat.code, [])
            subject_data.append({
                'code': cat.code,
                'name': cat.name,
                'subjects': [
                    {'name': s, 'selected': (cat.code, s.lower()) in existing}
                    for s in names
                ]
            })

        if request.method == 'POST':
            try:
                data = json.loads(request.body)
                for item in data.get('subjects', []):
                    name = (item.get('name') or '').strip()
                    cat_code = item.get('category_code')
                    selected = item.get('selected', True)
                    if not name or not cat_code:
                        continue
                    try:
                        cat = GradeCategory.objects.get(code=cat_code)
                    except GradeCategory.DoesNotExist:
                        continue
                    subject = Subject.objects.filter(name__iexact=name, school=school).first()
                    if not selected:
                        # Chip deselected — unlink the subject from this category
                        if subject and cat in subject.grade_categories.all():
                            subject.grade_categories.remove(cat)
                        continue
                    system = '844' if cat.code == 'SS_844' else 'CBC'
                    if not subject:
                        subject = Subject.objects.create(name=name, school=school, system=system)
                    if cat not in subject.grade_categories.all():
                        subject.grade_categories.add(cat)
                return JsonResponse({'success': True})
            except Exception as e:
                return JsonResponse({'success': False, 'error': str(e)})

        return render(request, 'portal/setup_wizard.html', {
            'step': step,
            'subject_data': subject_data,
            'has_senior': has_senior,
        })

    if step == 'pathways':
        from .models import Pathway, Track, SchoolEnabledPathway

        if not has_senior:
            if request.method == 'POST':
                return JsonResponse({'success': True})
            return redirect(f'{reverse("portal:setup_wizard")}?step=finish')

        _ensure_senior_school_pathways()
        pathways = Pathway.objects.all()
        pathway_data = []
        for p in pathways:
            enabled = SchoolEnabledPathway.objects.filter(
                school=school, pathway=p, enabled=True
            ).exists()
            pathway_data.append({'name': p.name, 'code': p.code, 'enabled': enabled})

        if request.method == 'POST':
            try:
                data = json.loads(request.body)
                for name, is_enabled in data.get('enabled_pathways', {}).items():
                    pathway = Pathway.objects.filter(name=name).first()
                    if not pathway:
                        continue
                    sep, _ = SchoolEnabledPathway.objects.get_or_create(
                        school=school, pathway=pathway
                    )
                    sep.enabled = bool(is_enabled)
                    sep.save()
                return JsonResponse({'success': True})
            except Exception as e:
                return JsonResponse({'success': False, 'error': str(e)})

        return render(request, 'portal/setup_wizard.html', {
            'step': step,
            'has_senior': True,
            'pathway_data': pathway_data,
            'pathway_combinations': SENIOR_SCHOOL_COMBINATIONS,
        })

    return render(request, 'portal/setup_wizard.html', {'step': step, 'has_senior': has_senior})


@login_required
@require_POST
def pathway_create_api(request):
    """AJAX: create a new custom pathway for this school."""
    import json as _json
    try:
        data = _json.loads(request.body)
    except Exception:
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
        invalidate_grade_subject_map(school)

        with transaction.atomic():
            active_grade_ids = []
            active_stream_ids = set()
            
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
                stream_names = [s.get('name').strip().upper() for s in g_data.get('streams', []) if s.get('name', '').strip()]
                
                for s_name in stream_names:
                    stream, _ = StreamDefinition.objects.get_or_create(
                        school=school,
                        grade=grade,
                        name=s_name
                    )
                    active_stream_ids.add(stream.id)

            # Remove grades no longer in the list (cascades their streams)
            GradeDefinition.objects.filter(school=school).exclude(id__in=active_grade_ids).delete()

            # Hard cleanup: any stream for this school that is not in the saved
            # active structure is deleted. This ensures removing a stream from a
            # card actually deletes it and that no dead streams remain.
            StreamDefinition.objects.filter(school=school).exclude(id__in=active_stream_ids).delete()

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
        invalidate_grade_subject_map(school)

        if request.content_type == 'application/json':
            import json
            data = json.loads(request.body)
            selected_names = data.get('selected_grades', [])
            streams = data.get('streams', [])
            streams = [str(s).strip().upper() for s in streams if str(s).strip()]
        else:
            selected_names = request.POST.getlist('selected_grades')
            streams = request.POST.get('streams', '').split(',')
            streams = [s.strip().upper() for s in streams if s.strip()]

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


# Predefined subjects by category — the standard Kenyan curriculum catalog
# shown as checkboxes on the Subject Setup page.
PREDEFINED_SUBJECTS_BY_CATEGORY = {
    'KINDERGARTEN': [
        "Language Activities", "Mathematical Activities", "Environmental Activities",
        "Psychomotor Activities", "Religious Education Activities"
    ],
    'LOWER_PRIMARY': [
        "Mathematics", "Religious Education", "Kiswahili", "English",
        "Environmental Activities", "Creative Activities"
    ],
    'UPPER_PRIMARY': [
        "Mathematics", "English", "Kiswahili", "Agriculture",
        "Science & Technology", "Religious Education", "Social Studies",
        "Creative Arts & Sports"
    ],
    'JSS': [
        "English", "Kiswahili", "Integrated Science", "Agriculture & Nutrition",
        "Social Studies", "Creative Arts & Sports", "Religious Education",
        "Pre-Technical Studies", "Mathematics"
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

# Lowercased names of every catalog subject — used to tell standard (predefined)
# subjects from school-created custom ones.
PREDEFINED_SUBJECT_NAMES = {
    name.strip().lower()
    for names in PREDEFINED_SUBJECTS_BY_CATEGORY.values()
    for name in names
}


@login_required
def subject_setup(request):
    from .models import Track
    import json as _json

    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage subjects.")
        return redirect('portal:dashboard')

    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).select_related('category')
    
    if not grades.exists():
        messages.warning(request, "Please set up your school grades first before adding subjects.")
        return redirect('portal:structure')
    
    # Check if school has grade 10, 11, or 12 (requires pathway)
    has_senior_secondary = grades.filter(
        Q(requires_pathway=True) |
        Q(category__code='SS_CBC') |
        Q(name__icontains='Grade 10') |
        Q(name__icontains='Grade 11') |
        Q(name__icontains='Grade 12')
    ).exists()
    
    # Auto-seed the three CBE pathways if they don't exist yet
    if has_senior_secondary and not Pathway.objects.exists():
        _ensure_default_pathways()
    
    # ... rest of the view unchanged ...
    # Get active categories for this school (those with grades OR subjects)
    active_categories = GradeCategory.objects.filter(
        Q(gradedefinition__school=school) | Q(subjects__school=school)
    ).distinct()
    
    # Predefined subjects by category
    PREDEFINED_SUBJECTS = PREDEFINED_SUBJECTS_BY_CATEGORY

    if has_senior_secondary:
        # Automatically ensure all SS_CBC predefined subjects are created for the school
        # and associated with the SS_CBC GradeCategory
        ss_cbc_cat, created = GradeCategory.objects.get_or_create(code='SS_CBC', defaults={'name': 'Senior Secondary (CBE)'})
        
        # Only run the seeding if we're missing subjects - cheap count check vs full seeding
        ss_cbc_subject_count = Subject.objects.filter(
            school=school, grade_categories=ss_cbc_cat
        ).count()
        if ss_cbc_subject_count < len(PREDEFINED_SUBJECTS['SS_CBC']):
            # Optimized: Get all existing SS_CBC subjects in a single query
            existing_subjects = Subject.objects.filter(
                school=school,
                name__in=PREDEFINED_SUBJECTS['SS_CBC']
            ).values_list('name', flat=True)
            existing_subjects_lower = [name.lower() for name in existing_subjects]
            
            # Only create missing subjects
            subjects_to_create = []
            for sub_name in PREDEFINED_SUBJECTS['SS_CBC']:
                if sub_name.lower() not in existing_subjects_lower:
                    subjects_to_create.append(
                        Subject(name=sub_name, school=school, system='CBC')
                    )
            
            # Bulk create missing subjects
            if subjects_to_create:
                Subject.objects.bulk_create(subjects_to_create)
            
            # Now associate all subjects with SS_CBC category (optimized single query)
            # Refresh the list to include newly created subjects; skip deactivated
            # ones so an unchecked subject isn't silently re-linked.
            all_ss_subjects = Subject.objects.filter(
                school=school,
                name__in=PREDEFINED_SUBJECTS['SS_CBC'],
                is_active=True
            )
            
            # Get subjects that already have this category
            already_associated = all_ss_subjects.filter(
                grade_categories=ss_cbc_cat
            ).values_list('id', flat=True)
            
            # Associate the rest using bulk operation with through model
            subjects_to_associate = all_ss_subjects.exclude(
                id__in=already_associated
            )
            
            # Use bulk_create on through model for better performance
            through_model = Subject.grade_categories.through
            new_links = [
                through_model(subject_id=subj_id, gradecategory_id=ss_cbc_cat.id)
                for subj_id in subjects_to_associate.values_list('id', flat=True)
            ]
            if new_links:
                through_model.objects.bulk_create(new_links, ignore_conflicts=True)

    if request.method == 'POST':
        action = request.POST.get('action')
        invalidate_grade_subject_map(school)

        if action == 'add_predefined':
            selected_subjects = request.POST.getlist('subjects')
            category_id = request.POST.get('category_id')
            category = GradeCategory.objects.get(id=category_id)
            selected_set = set(s.strip() for s in selected_subjects if s.strip())
            
            system = '844' if category.code == 'SS_844' else 'CBC'

            added_count = 0
            for sub_name in selected_subjects:
                # Robustly find or create a subject for this exact name and system
                subject = Subject.objects.filter(
                    name__iexact=sub_name,
                    school=school,
                    system=system,
                ).first()
                if not subject:
                    subject = Subject.objects.create(name=sub_name, school=school, system=system)
                elif not subject.is_active:
                    # Re-checking a previously removed standard subject restores it
                    subject.is_active = True
                    subject.save(update_fields=['is_active'])

                if category not in subject.grade_categories.all():
                    subject.grade_categories.add(category)
                    added_count += 1

            # Remove any wrong-system duplicates of the selected names from this category
            removed_count = 0
            for sub_name in selected_subjects:
                for wrong in Subject.objects.filter(
                    name__iexact=sub_name,
                    school=school,
                    grade_categories=category,
                ).exclude(system=system):
                    wrong.grade_categories.remove(category)
                    removed_count += 1

            # Remove unselected subjects from this category
            for subject in Subject.objects.filter(school=school, grade_categories=category):
                if subject.name not in selected_set:
                    subject.grade_categories.remove(category)
                    removed_count += 1
            
            if added_count > 0 or removed_count > 0:
                messages.success(request, f"Saved {len(selected_set)} subjects for {category.name}")
            else:
                messages.info(request, f"No changes to {category.name}")
            
            return redirect(f"{reverse('portal:subject_setup')}?added=1")
            
        elif action == 'add_custom':
            sub_name = request.POST.get('name', '').strip()
            category_ids = request.POST.getlist('categories')
            system = request.POST.get('system', 'CBC')

            # Persist categories for redirect
            persist_url = reverse('portal:subject_setup')
            if category_ids:
                query_string = "&".join([f"c={cid}" for cid in category_ids])
                persist_url += f"?{query_string}"

            if not sub_name or not category_ids:
                messages.error(request, "Subject name and grade are required.")
                return redirect(persist_url)

            # Prevent adding a subject that already exists in the selected grade(s)
            existing_subject = Subject.objects.filter(
                name__iexact=sub_name, school=school, grade_categories__id__in=category_ids
            ).first()

            if existing_subject:
                selected_categories = GradeCategory.objects.filter(id__in=category_ids)
                existing_category_names = [c.name for c in selected_categories if c in existing_subject.grade_categories.all()]
                messages.error(request, f"Subject '{existing_subject.name}' already exists in {', '.join(existing_category_names)}.")
                return redirect(persist_url)

            # Robustly find or create subject
            subject = Subject.objects.filter(name__iexact=sub_name, school=school).first()
            if not subject:
                subject = Subject.objects.create(name=sub_name, school=school, system=system)
            elif not subject.is_active:
                subject.is_active = True
                subject.save(update_fields=['is_active'])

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

            return redirect(persist_url)
        
        elif action == 'configure_track':
            # Handle track subject configuration
            track_id = request.POST.get('track_id')
            compulsory_ids = request.POST.getlist('compulsory_subjects')
            available_ids = request.POST.getlist('available_subjects')
            
            try:
                track = Track.objects.get(id=track_id)
                # Combine all IDs into a single bulk query for validation
                valid_ids = set(
                    Subject.objects.filter(
                        id__in=[*compulsory_ids, *available_ids], school=school
                    ).values_list('id', flat=True)
                )
                available_subject_ids = [int(id_) for id_ in available_ids if int(id_) in valid_ids]
                compulsory_subject_ids = [int(id_) for id_ in compulsory_ids if int(id_) in valid_ids]
                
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
                # Prefetch tracks to avoid N+1 queries
                pathway = Pathway.objects.filter(id=pathway_id).prefetch_related('tracks').first()
                if not pathway:
                    raise Pathway.DoesNotExist
                
                # Process each track in the pathway
                all_compulsory = set()
                all_available = set()
                
                # Collect all subject IDs across all tracks for a single bulk validation query
                all_subject_ids_to_validate = []
                track_data = []
                for track in pathway.tracks.all():
                    compulsory_ids = request.POST.getlist(f'track_{track.id}_compulsory')
                    available_ids = request.POST.getlist(f'track_{track.id}_available')
                    all_subject_ids_to_validate.extend(compulsory_ids)
                    all_subject_ids_to_validate.extend(available_ids)
                    track_data.append((track, compulsory_ids, available_ids))
                
                # Single bulk query to validate all subject IDs at once
                valid_ids = set(
                    Subject.objects.filter(
                        id__in=all_subject_ids_to_validate, school=school
                    ).values_list('id', flat=True)
                )
                
                # Process each track using pre-validated set
                for track, compulsory_ids, available_ids in track_data:
                    # Use the pre-validated set for O(1) lookups
                    compulsory_subject_ids = [int(id_) for id_ in compulsory_ids if int(id_) in valid_ids]
                    available_subject_ids = [int(id_) for id_ in available_ids if int(id_) in valid_ids]
                    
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

    # Get subjects already offered grouped by category (optimized with single query)
    offered_subjects = {}
    offered_names = {}
    
    # Get all subjects for this school with their categories in one query
    all_school_subjects = Subject.objects.filter(
        school=school, is_active=True
    ).prefetch_related('grade_categories')
    
    # Group by category
    for cat in active_categories:
        cat_subjects = [s for s in all_school_subjects if cat in s.grade_categories.all()]
        offered_subjects[cat.id] = cat_subjects
        offered_names[cat.id] = [s.name for s in cat_subjects]

    # Find any school subjects that are not linked to an active category (orphaned / legacy data)
    shown_subject_ids = set()
    for subs in offered_subjects.values():
        shown_subject_ids.update(s.id for s in subs)
    uncategorized_subjects = all_school_subjects.exclude(id__in=shown_subject_ids).order_by('name')

    # Pathways and offered subjects list for pathway configuration
    from .models import SchoolEnabledPathway
    pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().prefetch_related("tracks", "subjects")

    all_offered_subjects = Subject.objects.filter(school=school, is_active=True).order_by('name')
    
    # Optimize pathway subject loading - avoid N+1 queries
    # Build a dict of subject name -> ID for O(1) lookups
    subject_ids_by_name = dict(all_offered_subjects.values_list('name', 'id'))
    
    pathway_subject_ids = {}
    for p in pathways:
        # Use the prefetched subjects and dict lookup instead of querying
        pathway_subject_ids[p.id] = [
            subject_ids_by_name[s.name] 
            for s in p.subjects.all() 
            if s.name in subject_ids_by_name
        ]
    pathway_subject_ids_json = _json.dumps(pathway_subject_ids)
    
    # Create JSON-serializable structure for pathways with their tracks and subject configuration
    # Tracks are already prefetched via the pathways queryset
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
    enabled_pathway_ids = set(
        SchoolEnabledPathway.objects.filter(school=school, enabled=True)
        .values_list('pathway_id', flat=True)
    )
    all_pathways = Pathway.objects.all().prefetch_related('tracks')
    school_pathways = []
    for p in all_pathways:
        school_pathways.append({
            'pathway': p,
            'enabled': p.id in enabled_pathway_ids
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
        'uncategorized_subjects': uncategorized_subjects,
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
        'subjects_added': request.GET.get('added') == '1',
    })

@login_required
@require_POST
def autosave_subject_selections(request):
    """
    AJAX endpoint for autosaving subject selections with debouncing.
    Uses local storage caching to reduce database hits.
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access Denied'}, status=403)

    try:
        import json
        data = json.loads(request.body)
        category_id = data.get('category_id')
        selected_subjects = data.get('selected_subjects', [])
        cache_key = data.get('cache_key')  # For cache validation

        if not category_id:
            return JsonResponse({'error': 'Category ID is required'}, status=400)

        school = request.user.school
        category = get_object_or_404(GradeCategory, id=category_id)

        # Validate cache key to avoid unnecessary DB writes
        # If the data hasn't changed based on cache key, skip the write
        current_cache_key = f"subject_selections_{school.id}_{category_id}"
        cached_data = cache.get(current_cache_key)
        
        if cached_data == str(selected_subjects):
            return JsonResponse({'success': True, 'cached': True, 'message': 'No changes detected'})

        # Get all subjects for this category and school
        all_subjects = Subject.objects.filter(
            school=school,
            grade_categories=category
        )

        # Process in bulk for efficiency
        subjects_to_add = []
        subjects_to_remove = []

        # Convert selected subject names to subject objects
        selected_subject_names = [name.strip() for name in selected_subjects if name.strip()]
        
        # Get existing subjects for this category
        existing_subject_names = set(all_subjects.values_list('name', flat=True))

        # Find subjects to add (selected but not existing)
        for subject_name in selected_subject_names:
            if subject_name.lower() not in [s.lower() for s in existing_subject_names]:
                # Find or create subject
                system = '844' if category.code == 'SS_844' else 'CBC'
                subject, created = Subject.objects.get_or_create(
                    name__iexact=subject_name,
                    school=school,
                    defaults={'name': subject_name, 'system': system}
                )
                if created or category not in subject.grade_categories.all():
                    subjects_to_add.append(subject)

            # Re-checking a previously removed (deactivated) subject restores it
            Subject.objects.filter(
                name__iexact=subject_name, school=school, is_active=False
            ).update(is_active=True)

        # Find subjects to remove (existing but not selected)
        for subject in all_subjects:
            if subject.name not in selected_subject_names:
                subjects_to_remove.append(subject)

        # Perform bulk operations
        with transaction.atomic():
            # Add new subjects to category
            for subject in subjects_to_add:
                subject.grade_categories.add(category)

            # Remove subjects from category
            for subject in subjects_to_remove:
                subject.grade_categories.remove(category)

        invalidate_grade_subject_map(school)

        # Update cache
        cache.set(current_cache_key, str(selected_subjects), timeout=3600)  # Cache for 1 hour

        return JsonResponse({
            'success': True,
            'cached': False,
            'added': len(subjects_to_add),
            'removed': len(subjects_to_remove),
            'message': f'Updated {len(subjects_to_add)} added, {len(subjects_to_remove)} removed'
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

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

    if name.strip().lower() in PREDEFINED_SUBJECT_NAMES:
        # Standard curriculum subject: don't destroy the record (its marks and
        # history must survive) — deactivate it so it shows unchecked in
        # Subject Setup and disappears from teaching tools.
        subject.is_active = False
        subject.save(update_fields=['is_active'])
        subject.grade_categories.clear()
        subject.grade_definitions.clear()
        SubjectAssignment.objects.filter(subject=subject, school=request.user.school).delete()
        messages.success(
            request,
            f"Subject '{name}' removed — it is now unchecked in Subject Setup. "
            "Its marks and history were kept; re-check it there to restore it."
        )
    else:
        # Custom school-created subject: remove it completely.
        subject.delete()
        messages.success(request, f"Custom subject '{name}' permanently deleted.")

    invalidate_grade_subject_map(request.user.school)

    next_url = request.POST.get('next', '')
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)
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
    log_activity(request, f"Deleted stream {stream.name} ({grade_name})", category='DELETE')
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
    log_activity(request, f"Deleted grade {name} and its streams", category='DELETE')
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
        deadline = request.POST.get('deadline')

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
            deadline=deadline if deadline else None,
            school=school
        )

        if eval_type == Assessment.Type.SPECIFIC_CLASSES:
            assessment.applicable_grades.set(selected_grades)

        notify_assessment_event(assessment, actor=request.user, event='created')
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
    mark_count = Mark.objects.filter(assessment=assessment).count()
    log_activity(request, f"Deleted assessment '{name}' and {mark_count} marks", category='DELETE')
    assessment.delete()
    messages.success(request, f"Assessment '{name}' deleted.")
    return redirect('portal:assessment_settings')

@login_required
def update_assessment_deadline(request, assessment_id):
    """
    RESTRICTED: Only administrators can update assessment deadlines.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: You do not have permission to update assessments.")
        return redirect('portal:dashboard')

    if request.method == 'POST':
        assessment = get_object_or_404(Assessment, id=assessment_id, school=request.user.school)
        deadline = request.POST.get('deadline')
        assessment.deadline = deadline if deadline else None
        assessment.save()
        notify_assessment_event(assessment, actor=request.user, event='deadline')
        messages.success(request, f"Deadline for '{assessment.name}' has been updated.")
    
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
        return JsonResponse({'students': [], 'max_score': 100})

    school = request.user.school
    sort_by = request.GET.get('sort', 'name')

    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school) if grade_id else None

    students = Student.objects.filter(school=school)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    elif grade:
        if grade.streams.exists():
            return JsonResponse({'students': [], 'max_score': 100})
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
    ).values('student_id', 'score', 'max_score', 'paper_scores')
    
    marks_map = {m['student_id']: m['score'] for m in marks}
    paper_scores_map = {m['student_id']: (m['paper_scores'] or {}) for m in marks}
    max_score_map = {m['student_id']: m['max_score'] for m in marks}

    assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
    subject = get_object_or_404(Subject, id=subject_id, school=school)
    desired_mode = request.GET.get('entry_mode')
    config = get_subject_assessment_config(school, assessment, subject, grade=grade, desired_mode=desired_mode)

    # Get subject teacher if available
    subject_teacher = None
    if stream_id:
        try:
            stream_grade_id = StreamDefinition.objects.filter(id=stream_id, school=school).values_list('grade_id', flat=True).first()
            assignment = SubjectAssignment.objects.filter(
                school=school,
                subject=subject,
            ).filter(
                Q(stream_id=stream_id) | Q(stream__isnull=True, grade_id=stream_grade_id)
            ).select_related('teacher').first()
            if assignment and assignment.teacher:
                subject_teacher = f"{assignment.teacher.first_name} {assignment.teacher.last_name}"
        except:
            pass
    elif grade_id:
        try:
            # For grade-level assignments, check if there's a teacher assigned to any stream
            assignment = SubjectAssignment.objects.filter(
                school=school,
                subject=subject,
                grade_id=grade_id
            ).select_related('teacher').first()
            if assignment and assignment.teacher:
                subject_teacher = f"{assignment.teacher.first_name} {assignment.teacher.last_name}"
        except:
            pass

    # Previous-assessment scores for this subject (drives the improvement
    # summary on the marks-entry page). Same-named subject rows share marks.
    prev_scores = {}
    prev_assessment_name = None
    prev_assessment = Assessment.objects.filter(
        school=school, id__lt=assessment.id
    ).order_by('-id').first()
    if prev_assessment:
        prev_assessment_name = prev_assessment.name
        same_name_ids = _subject_name_groups(school).get(subject.name.strip().casefold(), [subject.id])
        for pm in Mark.objects.filter(
            student__in=students,
            assessment=prev_assessment,
            subject_id__in=same_name_ids,
        ).values('student_id', 'score', 'max_score'):
            if pm['score'] is None or pm['score'] < 0:
                continue
            try:
                prev_scores[pm['student_id']] = normalize_score(float(pm['score']), pm['max_score'])
            except (TypeError, ValueError):
                continue

    data = []
    for student in students:
        data.append({
            'id': student.id,
            'name': f"{student.first_name} {student.last_name}",
            'adm': student.admission_number,
            'gender': student.get_gender_display() or student.gender or "N/A",
            'assessment_no': student.assessment_number,
            'score': marks_map.get(student.id, ""),
            'max_score': max_score_map.get(student.id, config['max_score']),
            'paper_scores': paper_scores_map.get(student.id, {}),
            'prev_score': prev_scores.get(student.id),
        })

    return JsonResponse({
        'students': data,
        'max_score': config['max_score'],
        'prev_assessment_name': prev_assessment_name,
        'subject_teacher': subject_teacher,
        'is_multi_paper': config['is_multi_paper'],
        'entry_mode': config['entry_mode'],
        'calculation_mode': config['calculation_mode'],
        'papers_config': config['papers_config'],
    })

@login_required
def marks_completion_view(request):
    school = request.user.school

    # Admin can nudge teachers about upcoming marks-entry deadlines on demand.
    if request.method == 'POST' and request.POST.get('action') == 'notify_teachers':
        if request.user.role != User.Role.ADMIN:
            messages.error(request, "Access Denied: Only administrators can send deadline reminders.")
            return redirect('portal:marks_completion')
        from portal.notifications import send_assessment_deadline_reminders
        days = int(request.POST.get('days') or 3)
        sent, seen = send_assessment_deadline_reminders(days_ahead=days)
        messages.success(
            request,
            f"Checked {seen} upcoming assessment deadline(s); sent {sent} reminder(s) "
            f"to teachers with incomplete marks."
        )
        return redirect('portal:marks_completion')

    grades = GradeDefinition.objects.filter(school=school)
    assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades')

    grade_id = request.GET.get('grade_id')
    assessment_id = request.GET.get('assessment_id')

    completion_data = []
    if assessment_id:
        selected_assessment = assessments.filter(id=assessment_id).first()
        # A "specific classes" assessment only applies to its target grades —
        # skip every other grade instead of showing misleading 0% cards.
        applicable_ids = set()
        if selected_assessment:
            applicable_ids = set(
                selected_assessment.applicable_grades.values_list('id', flat=True)
            )

        active_grades = grades.prefetch_related('streams')
        if applicable_ids:
            active_grades = active_grades.filter(id__in=applicable_ids)
        if grade_id:
            try:
                gid = int(grade_id)
            except (TypeError, ValueError):
                gid = None
            if gid:
                if applicable_ids and gid not in applicable_ids:
                    messages.warning(
                        request,
                        f"{selected_assessment.name} does not apply to the selected class."
                    )
                active_grades = active_grades.filter(id=gid)
            
        # Bulk fetch student counts per stream
        from django.db.models import Count
        student_counts = Student.objects.filter(school=school, is_alumni=False).values('stream_id').annotate(count=Count('id'))
        stream_student_map = {item['stream_id']: item['count'] for item in student_counts}

        # Bulk fetch subject assignments
        all_assignments = SubjectAssignment.objects.filter(school=school).select_related('subject', 'teacher', 'grade')\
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
            grade_assignments = [a for a in all_assignments if a.grade_id == grade.id]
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
    # RESTRICTED: Support staff cannot access marks entry
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access marks entry.")
        return redirect('portal:support_staff_home')
    
    # RESTRICTED: Parents cannot access marks entry
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access marks entry.")
        return redirect('portal:parent_dashboard')
    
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
    assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades')
    subjects = Subject.objects.filter(school=school).prefetch_related('grade_categories')\
        .exclude(name__icontains="test")

    # For Senior Secondary (Grade 10-12 / Form 3-4), only show subjects enabled via pathways.
    # Subjects that also belong to a non-senior category (e.g. JSS) must still be visible there.
    senior_codes = {'SS_CBC', 'SS_844'}
    senior_cat_ids = list(GradeCategory.objects.filter(code__in=senior_codes).values_list('id', flat=True))
    non_senior_cat_ids = list(GradeCategory.objects.exclude(code__in=senior_codes).values_list('id', flat=True))
    if senior_cat_ids:
        enabled_track_subject_ids = set()
        for track in Track.objects.filter(
            pathway__schoolenabledpathway__school=school,
            pathway__schoolenabledpathway__enabled=True
        ):
            enabled_track_subject_ids.update(track.compulsory_subjects or [])
            enabled_track_subject_ids.update(track.available_subjects or [])

        subjects = subjects.filter(
            Q(grade_categories__id__in=non_senior_cat_ids) |
            Q(id__in=enabled_track_subject_ids)
        ).distinct()

    # Security: Teachers only see their assigned subjects and grades
    no_subjects = False
    if request.user.role == User.Role.TEACHER:
        assignments = SubjectAssignment.objects.filter(teacher=request.user.teacher_profile)
        assigned_subject_ids = assignments.values_list('subject_id', flat=True)
        assigned_grade_ids = assignments.values_list('grade_id', flat=True)

        if not assignments.exists():
            no_subjects = True
            teacher_name = request.user.get_full_name() or request.user.username
            messages.error(
                request,
                f"{teacher_name}, you have not been assigned any subjects yet. "
                "Please tell your admin to assign you a subject first before entering marks."
            )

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
                    grade=first_student.grade,
                ).filter(Q(stream=first_student.stream) | Q(stream__isnull=True)).exists():
                    return HttpResponseForbidden("You are not authorized to enter marks for this stream.")

        try:
            max_score_val = int(max_score)
            if max_score_val <= 0:
                raise ValueError
        except (TypeError, ValueError):
            error_msg = "Please enter a valid 'Out Of' value for this subject."
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'status': 'error', 'message': error_msg})
            messages.error(request, error_msg)
            return redirect('portal:marks_entry')

        entry_mode = request.POST.get('entry_mode', 'single')
        is_multi = entry_mode == 'multi'
        grade = GradeDefinition.objects.filter(id=request.POST.get('grade_id'), school=school).first()
        config = get_subject_assessment_config(school, assessment, subject, grade=grade, desired_mode=entry_mode)

        # If multi-paper, allow the user to override per-paper max marks from the UI.
        if is_multi and config['papers_config']:
            paper_config_json = request.POST.get('papers_config')
            if paper_config_json:
                try:
                    posted_papers = json.loads(paper_config_json)
                except (ValueError, TypeError):
                    posted_papers = None

                if posted_papers and isinstance(posted_papers, list):
                    posted_map = {p.get('paper_code'): p for p in posted_papers if p.get('paper_code')}
                    merged = []
                    for p in config['papers_config']:
                        merged_p = dict(p)
                        posted = posted_map.get(p.get('paper_code'))
                        if posted:
                            try:
                                new_max = int(posted.get('max_marks', p.get('max_marks')))
                                if new_max > 0:
                                    merged_p['max_marks'] = new_max
                            except (ValueError, TypeError):
                                pass
                        merged.append(merged_p)
                    config['papers_config'] = merged

            # The subject's "out of" is always the sum of the per-paper maximums.
            max_score_val = sum(p.get('max_marks', 0) for p in config['papers_config'])

        # Persist the chosen configuration / max score
        save_subject_assessment_max_score(
            school, assessment, subject, max_score_val,
            is_multi_paper=is_multi,
            entry_mode=entry_mode,
            calculation_mode=config['calculation_mode'],
            papers_config=config['papers_config'] if is_multi else None
        )

        paper_scores_list = request.POST.getlist('paper_scores')

        for i, sid in enumerate(student_ids):
            student = get_object_or_404(Student, id=sid, school=school)
            score = scores[i] if i < len(scores) else ''
            ps_json = paper_scores_list[i] if i < len(paper_scores_list) else ''

            if is_multi:
                # Y marker (cancelled) always stored as -1
                if score == '-1' or score == -1:
                    Mark.objects.update_or_create(
                        student=student, assessment=assessment, subject=subject, school=school,
                        defaults={
                            'score': -1,
                            'max_score': 100,
                            'paper_scores': {},
                        }
                    )
                    continue

                if not ps_json or ps_json == '{}':
                    Mark.objects.filter(student=student, assessment=assessment, subject=subject).delete()
                    continue

                try:
                    ps = json.loads(ps_json)
                except (ValueError, TypeError):
                    continue

                calc = calculate_subject_score(ps, config['papers_config'], config['calculation_mode'])
                if calc is None or calc['entered_papers'] == 0:
                    Mark.objects.filter(student=student, assessment=assessment, subject=subject).delete()
                    continue

                numeric_score = calc['total_raw']
                max_for_mark = calc['total_max']

                # Validation: computed total cannot exceed its entered-paper max
                if numeric_score > max_for_mark:
                    continue

                Mark.objects.update_or_create(
                    student=student, assessment=assessment, subject=subject, school=school,
                    defaults={
                        'score': numeric_score,
                        'max_score': max_for_mark,
                        'paper_scores': ps,
                    }
                )
            else:
                if score == "":
                    # X (Missing mark) - Delete record if it exists
                    Mark.objects.filter(student=student, assessment=assessment, subject=subject).delete()
                    continue

                try:
                    # Handle Y marker (stored as -1 internally)
                    numeric_score = float(score)

                    # Validation: Score must be -1 (Y) or between 0 and max_score
                    if numeric_score != -1 and (numeric_score < 0 or numeric_score > max_score_val):
                        continue

                    Mark.objects.update_or_create(
                        student=student, assessment=assessment, subject=subject, school=school,
                        defaults={'score': numeric_score, 'max_score': max_score_val, 'paper_scores': {}}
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

    # Get school branding
    branding = SchoolBranding.objects.filter(school=school).first()

    return render(request, 'portal/marks_entry.html', {
        'grades': grades,
        'assessments': assessments,
        'subjects': subjects,
        'pathways': pathways,
        'grade_cat_map': grade_cat_map,
        'subject_cat_map': subject_cat_map,
        'students_exist': students_exist,
        'school': school,
        'branding': branding,
        'no_subjects': no_subjects,
        'teacher_name': request.user.get_full_name() or request.user.username,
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
        
        # Ensure the 4 compulsory senior subjects exist for this pathway
        from .pathway_selector import _ensure_compulsory_subjects
        _ensure_compulsory_subjects(school, pathway.code)
        
        # Define compulsory subjects based on pathway
        system_display = dict(Subject.SYSTEM_CHOICES)
        non_math_compulsory = ['English', 'Community Service Learning (CSL)']
        
        # Try to find Kiswahili or Kenyan Sign Language (CBC senior only)
        kiswahili = Subject.objects.filter(
            Q(name__icontains='Kiswahili') | Q(name__icontains='Kenyan Sign Language'),
            school=school,
            system='CBC',
            learning_stage='SENIOR_SCHOOL',
        ).first()
        
        if kiswahili:
            non_math_compulsory.append(kiswahili.name)
        else:
            # Fallback to common variations
            non_math_compulsory.extend(['Kiswahili', 'Kiswahili / Kenyan Sign Language (KSL)'])
        
        # Mathematics based on pathway
        math_name = 'Core Mathematics (STEM)' if pathway.name == 'STEM' else 'Essential Mathematics'
        compulsory_subject_names = non_math_compulsory + [math_name]
        
        # Get compulsory subject IDs from school (CBC senior only)
        compulsory_subject_ids = list(Subject.objects.filter(
            school=school,
            system='CBC',
            is_compulsory=True,
            learning_stage='SENIOR_SCHOOL',
        ).filter(
            Q(name__in=non_math_compulsory, pathway='NONE') |
            Q(name=math_name, pathway=pathway.code)
        ).values_list('id', flat=True))
        
        # Get tracks with their configurations
        tracks = []
        all_available_subject_ids = set()
        
        for track in pathway.tracks.all():
            track_data = {
                'id': track.id,
                'name': track.name,
                'code': track.code,
                'description': track.description,
                'suggested_subjects': track.suggested_subjects or [],
                'compulsory_subjects': track.compulsory_subjects or [],
                'available_subjects': track.available_subjects or []
            }
            tracks.append(track_data)
            
            # Collect all available subject IDs from this track
            if track.available_subjects:
                all_available_subject_ids.update(track.available_subjects)
        
        # Get subjects to return
        subjects_to_return = []
        
        # Always include compulsory subjects
        compulsory_subjects = Subject.objects.filter(
            id__in=compulsory_subject_ids,
            school=school
        ).values('id', 'name', 'system')
        
        for subj in compulsory_subjects:
            subjects_to_return.append({
                'id': subj['id'],
                'name': subj['name'],
                'system': subj['system'],
                'is_compulsory': True
            })
        
        # Helper to get elective subject IDs for a track, using saved JSON or the live DB records
        def get_track_elective_ids(track):
            if track and track.available_subjects:
                return set(int(i) for i in track.available_subjects if str(i).isdigit())
            return set(Subject.objects.filter(
                school=school,
                track=track,
                is_compulsory=False,
                system='CBC',
                learning_stage='SENIOR_SCHOOL',
            ).values_list('id', flat=True))

        if track_id:
            # Filter by specific track
            track = Track.objects.filter(id=track_id, pathway=pathway).first()
            if track:
                subject_ids = get_track_elective_ids(track)
                # Add track subjects (excluding compulsory to avoid duplicates)
                track_subjects = Subject.objects.filter(
                    id__in=subject_ids,
                    school=school,
                    system='CBC',
                    learning_stage='SENIOR_SCHOOL',
                ).exclude(id__in=compulsory_subject_ids
                ).values('id', 'name', 'system')
                
                for subj in track_subjects:
                    subjects_to_return.append({
                        'id': subj['id'],
                        'name': subj['name'],
                        'system': system_display.get(subj['system'], subj['system']),
                        'is_compulsory': False
                    })
        else:
            # Get all subjects from all tracks in this pathway
            if not all_available_subject_ids:
                all_available_subject_ids = set(Subject.objects.filter(
                    school=school,
                    track__pathway=pathway,
                    is_compulsory=False,
                    system='CBC',
                    learning_stage='SENIOR_SCHOOL',
                ).values_list('id', flat=True))

            if all_available_subject_ids:
                # Add all track subjects (excluding compulsory to avoid duplicates)
                track_subjects = Subject.objects.filter(
                    id__in=all_available_subject_ids,
                    school=school,
                    system='CBC',
                    learning_stage='SENIOR_SCHOOL',
                ).exclude(id__in=compulsory_subject_ids).values('id', 'name', 'system')
                
                for subj in track_subjects:
                    subjects_to_return.append({
                        'id': subj['id'],
                        'name': subj['name'],
                        'system': system_display.get(subj['system'], subj['system']),
                        'is_compulsory': False
                    })
        
        pathway_info = {
            'id': pathway.id,
            'name': pathway.name,
            'code': pathway.code,
            'compulsory_subjects': compulsory_subject_names,
            'tracks': tracks,
            'subjects': subjects_to_return
        }
    except Exception as e:
        import traceback
        print(f"Error in pathway_subjects: {str(e)}")
        print(traceback.format_exc())
        return JsonResponse({'error': str(e)}, status=400)
    
    return JsonResponse(pathway_info)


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
    invalidate_grade_subject_map(school)
    grade.save()

    return JsonResponse({
        'success': True,
        'message': 'Grade subject configuration saved successfully',
        'grade_id': grade.id,
        'selected_subject_ids': chosen_subject_ids
    })

@login_required
def bulk_upload_marks_lookup(request):
    """
    Lightweight lookup endpoint used by the client-side bulk uploader.
    Returns the students in the selected stream, all subjects for the school,
    and the current assessment/subject paper configuration for each subject.
    """
    school = request.user.school
    stream_id = request.GET.get('stream_id')
    grade_id = request.GET.get('grade_id')
    assessment_id = request.GET.get('assessment_id')

    if not assessment_id or (not stream_id and not grade_id):
        return JsonResponse({'error': 'stream_id or grade_id plus assessment_id are required'}, status=400)

    if stream_id:
        stream = get_object_or_404(StreamDefinition.objects.select_related('grade'), id=stream_id, school=school)
        grade = stream.grade
        students_qs = Student.objects.filter(stream=stream, school=school)
    else:
        grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
        if grade.streams.exists():
            return JsonResponse({'error': f'Grade {grade.name} has defined streams; select a stream.'}, status=400)
        stream = None
        students_qs = Student.objects.filter(grade=grade, school=school)

    assessment = get_object_or_404(Assessment, id=assessment_id, school=school)

    students = list(students_qs.values(
        'id', 'admission_number', 'first_name', 'last_name'
    ))
    # Only subjects configured for this grade in school setup are valid targets.
    valid_subject_ids = _get_grade_valid_subject_ids(grade)
    subjects = list(Subject.objects.filter(
        school=school, id__in=valid_subject_ids
    ).exclude(name__icontains="test").values(
        'id', 'name', 'code'
    ))

    # Wider pool used purely as a matching fallback — a column header that
    # clearly names a school subject should match even if the grade's subject
    # configuration doesn't include it.
    all_subjects = list(Subject.objects.filter(
        school=school
    ).exclude(name__icontains="test").exclude(
        id__in=valid_subject_ids
    ).values('id', 'name', 'code'))

    subject_configs = {}
    for subject in subjects + all_subjects:
        subj = Subject.objects.filter(id=subject['id'], school=school).first()
        if subj:
            cfg = get_subject_assessment_config(school, assessment, subj, grade=grade)
            subject_configs[str(subj.id)] = {
                'is_multi_paper': cfg['is_multi_paper'],
                'entry_mode': cfg['entry_mode'],
                'papers_config': cfg['papers_config'],
                'max_score': cfg['max_score'],
                'calculation_mode': cfg['calculation_mode'],
            }

    return JsonResponse({
        'students': students,
        'subjects': subjects,
        'all_subjects': all_subjects,
        'subject_configs': subject_configs,
        'stream_id': stream.id if stream else None,
        'grade_id': grade.id,
        'assessment_id': assessment.id,
    })


def _save_bulk_upload_marks(request, school):
    """
    Persist confirmed marks. All student/subject IDs are bulk-fetched and
    verified against the school before any Mark rows are touched.
    """
    assessment_id = request.POST.get('assessment_id')
    assessment = get_object_or_404(Assessment, id=assessment_id, school=school)

    student_ids_raw = request.POST.getlist('student_id')
    subject_ids_raw = request.POST.getlist('subject_id')
    scores = request.POST.getlist('score')
    max_scores = request.POST.getlist('max_score')
    paper_scores_raw = request.POST.getlist('paper_scores')

    # Ensure we have the same number of entries for each field
    row_count = min(len(student_ids_raw), len(subject_ids_raw), len(scores), len(max_scores), len(paper_scores_raw))

    pairs = []
    for i in range(row_count):
        sid = student_ids_raw[i]
        subid = subject_ids_raw[i]
        if not sid or not subid:
            continue
        try:
            sid_int = int(sid)
            subid_int = int(subid)
            max_val = int(max_scores[i]) if i < len(max_scores) and max_scores[i] else 100
            ps_json = paper_scores_raw[i] if i < len(paper_scores_raw) else ''
        except (ValueError, TypeError):
            continue
        pairs.append({
            'student_id': sid_int,
            'subject_id': subid_int,
            'score_raw': scores[i] if i < len(scores) else '',
            'max_score': max_val,
            'paper_scores_json': ps_json,
        })

    if not pairs:
        messages.error(request, "No valid marks to save.")
        return redirect('portal:bulk_upload_marks')

    student_ids = {p['student_id'] for p in pairs}
    subject_ids = {p['subject_id'] for p in pairs}

    students = Student.objects.filter(id__in=student_ids, school=school)
    subjects = Subject.objects.filter(id__in=subject_ids, school=school)

    if len(students) != len(student_ids) or len(subjects) != len(subject_ids):
        messages.error(request, "Some selected students or subjects are not valid for your school.")
        return redirect('portal:bulk_upload_marks')

    student_map = {s.id: s for s in students}
    subject_map = {s.id: s for s in subjects}

    created_count = 0
    single_subject_max_scores = {}
    subject_config_cache = {}

    with transaction.atomic():
        for p in pairs:
            sid = p['student_id']
            subid = p['subject_id']
            student = student_map[sid]
            subject = subject_map[subid]

            if subid not in subject_config_cache:
                subject_config_cache[subid] = get_subject_assessment_config(school, assessment, subject)

            cfg = subject_config_cache[subid]

            if cfg['is_multi_paper']:
                ps_json = (p['paper_scores_json'] or '').strip()
                if ps_json and ps_json != '{}':
                    try:
                        ps = json.loads(ps_json)
                    except (ValueError, TypeError):
                        continue
                    calc = calculate_subject_score(ps, cfg['papers_config'], cfg['calculation_mode'])
                    if calc and calc['entered_papers'] > 0:
                        # Cancellation / Y marks are not supported for multi-paper bulk uploads
                        Mark.objects.update_or_create(
                            student=student,
                            assessment=assessment,
                            subject=subject,
                            school=school,
                            defaults={
                                'score': calc['total_raw'],
                                'max_score': calc['total_max'],
                                'paper_scores': ps,
                            }
                        )
                        created_count += 1
                continue

            # Single-score mode (unchanged)
            score_str = str(p['score_raw']).strip().upper()
            if not score_str:
                continue
            if score_str == 'X':
                continue
            if score_str == 'Y':
                numeric_score = -1
            else:
                try:
                    numeric_score = float(score_str)
                except ValueError:
                    continue

            Mark.objects.update_or_create(
                student=student,
                assessment=assessment,
                subject=subject,
                school=school,
                defaults={'score': numeric_score, 'max_score': p['max_score'], 'paper_scores': {}}
            )
            created_count += 1
            single_subject_max_scores[subid] = p['max_score']

        for subid, max_val in single_subject_max_scores.items():
            save_subject_assessment_max_score(school, assessment, subject_map[subid], max_val)

    messages.success(request, f"Successfully uploaded {created_count} marks.")
    return redirect('portal:marks_entry')


@login_required
def bulk_upload_marks(request):
    """
    Handles bulk uploading of marks.
    The heavy CSV/JSON parsing and matching now happens client-side;
    this view only renders the confirmation screen from posted matched records
    and saves confirmed marks.
    """
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    assessments = Assessment.objects.filter(school=school, is_active=True).order_by('-created_at')
    subject_by_id = {
        s.id: s for s in Subject.objects.filter(school=school).exclude(name__icontains="test")
    }

    def grade_subject_rows(grade):
        """Subjects configured for a grade in school setup, deduped by name."""
        rows, seen = [], set()
        for sid in _get_grade_valid_subject_ids(grade):
            subj = subject_by_id.get(sid)
            if not subj:
                continue
            key = subj.name.strip().lower()
            if key in seen:
                continue
            seen.add(key)
            rows.append({'id': subj.id, 'name': subj.name, 'system': subj.get_system_display()})
        return sorted(rows, key=lambda r: r['name'])

    grade_subjects = {str(g.id): grade_subject_rows(g) for g in grades}

    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            return _save_bulk_upload_marks(request, school)

        records_json = request.POST.get('records')
        if records_json:
            try:
                payload = json.loads(records_json)
            except json.JSONDecodeError:
                messages.error(request, "Invalid data submitted. Please try uploading again.")
                return redirect('portal:bulk_upload_marks')

            assessment_id = payload.get('assessment_id')
            stream_id = payload.get('stream_id')
            grade_id = payload.get('grade_id')
            subject_mode = payload.get('subject_mode')
            single_subject_id = payload.get('single_subject_id')
            records = payload.get('records', [])

            if not assessment_id or (not stream_id and not grade_id):
                messages.error(request, "Please fill in all required fields.")
                return redirect('portal:bulk_upload_marks')

            assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
            stream = None
            if stream_id:
                stream = get_object_or_404(StreamDefinition.objects.select_related('grade'), id=stream_id, school=school)
                grade = stream.grade
            else:
                grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
                if grade.streams.exists():
                    messages.error(request, f"Grade {grade.name} has defined streams; select a stream.")
                    return redirect('portal:bulk_upload_marks')
            single_subject = None
            if subject_mode == 'single' and single_subject_id:
                single_subject = get_object_or_404(Subject, id=single_subject_id, school=school)

            # Authorize all student/subject IDs before rendering anything.
            student_ids = {int(r['student_id']) for r in records if r.get('status') == 'success' and r.get('student_id') is not None}
            subject_ids = {int(r['subject_id']) for r in records if r.get('status') == 'success' and r.get('subject_id') is not None}

            valid_students = Student.objects.filter(id__in=student_ids, school=school)
            valid_subjects = Subject.objects.filter(id__in=subject_ids, school=school)
            if len(valid_students) != len(student_ids) or len(valid_subjects) != len(subject_ids):
                messages.error(request, "Some selected students or subjects are not valid for your school.")
                return redirect('portal:bulk_upload_marks')

            student_map = {s.id: s for s in valid_students}
            subject_map = {s.id: s for s in valid_subjects}

            subject_config_cache = {}
            subject_configs = {}
            for subid in subject_ids:
                cfg = get_subject_assessment_config(school, assessment, subject_map[subid], grade=grade)
                subject_config_cache[subid] = cfg
                subject_configs[str(subid)] = {
                    'is_multi_paper': cfg['is_multi_paper'],
                    'entry_mode': cfg['entry_mode'],
                    'papers_config': cfg['papers_config'],
                    'max_score': cfg['max_score'],
                    'calculation_mode': cfg['calculation_mode'],
                }

            final_records = []
            for rec in records:
                if rec.get('status') == 'failed':
                    final_records.append(rec)
                    continue

                subid = rec.get('subject_id')
                if subid is None:
                    continue
                subid = int(subid)
                cfg = subject_config_cache.get(subid, {})

                if cfg.get('is_multi_paper'):
                    ps = rec.get('paper_scores')
                    if ps and isinstance(ps, dict) and ps:
                        calc = calculate_subject_score(ps, cfg['papers_config'], cfg['calculation_mode'])
                        if calc and calc['entered_papers'] > 0:
                            rec['score'] = calc['total_raw']
                            rec['max_score'] = calc['total_max']
                            rec['status'] = 'success'
                            final_records.append(rec)
                        else:
                            continue
                    elif rec.get('score') is not None:
                        rec['status'] = 'failed'
                        rec['error'] = 'This subject is configured for multi-paper mode; upload per-paper columns instead of a single score.'
                        final_records.append(rec)
                    else:
                        continue
                else:
                    score_raw = str(rec.get('score', '')).strip().upper()
                    if not score_raw:
                        continue

                    if score_raw == 'X':
                        continue
                    elif score_raw == 'Y':
                        rec['score'] = -1
                    else:
                        try:
                            rec['score'] = float(score_raw)
                        except ValueError:
                            rec['status'] = 'failed'
                            rec['error'] = f"Invalid score: {score_raw}"

                    rec['max_score'] = cfg.get('max_score', 100)
                    final_records.append(rec)

            if stream:
                class_students = stream.student_set.all()
            else:
                class_students = Student.objects.filter(grade=grade, school=school)

            return render(request, 'portal/marks/bulk_upload_confirm.html', {
                'records': final_records,
                'assessment': assessment,
                'subject_mode': subject_mode,
                'single_subject': single_subject,
                'stream': stream,
                'grade': grade,
                'stream_students': list(class_students.order_by('first_name', 'last_name').values('id', 'admission_number', 'first_name', 'last_name')),
                'all_subjects': grade_subject_rows(grade),
                'subject_configs': subject_configs,
            })

        # No-JS or legacy file/paste uploads are rejected instead of being parsed server-side.
        if request.FILES.get('file') or request.POST.get('paste_data'):
            messages.error(request, "Bulk upload requires JavaScript. If JavaScript is enabled, please use the Process Upload button.")
            return redirect('portal:bulk_upload_marks')

    return render(request, 'portal/marks/bulk_upload_form.html', {
        'grades': grades,
        'assessments': assessments,
        'grade_subjects': grade_subjects,
        'pre_grade_id': request.GET.get('grade_id'),
        'pre_stream_id': request.GET.get('stream_id'),
        'pre_assessment_id': request.GET.get('assessment_id'),
        'pre_subject_id': request.GET.get('subject_id'),
        'pre_subject_mode': request.GET.get('subject_mode', 'single'),
    })


@login_required
def reports_home(request):
    # RESTRICTED: Support staff cannot access reports
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access reports.")
        return redirect('portal:support_staff_home')
    
    # RESTRICTED: Parents cannot access reports
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access reports.")
        return redirect('portal:parent_dashboard')
    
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
def raw_marks(request):
    # RESTRICTED: Support staff cannot access raw marks
    if request.user.role == User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: Support staff cannot access raw marks.")
        return redirect('portal:support_staff_home')

    # RESTRICTED: Parents cannot access raw marks
    if request.user.role == User.Role.PARENT:
        messages.error(request, "Access Denied: Parents cannot access raw marks.")
        return redirect('portal:parent_dashboard')

    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).select_related('category')
    assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades')
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")

    # Teachers only see their assigned subjects and grades
    if request.user.role == User.Role.TEACHER:
        assignments = SubjectAssignment.objects.filter(teacher=request.user.teacher_profile)
        assigned_subject_ids = assignments.values_list('subject_id', flat=True)
        assigned_grade_ids = assignments.values_list('grade_id', flat=True)
        subjects = subjects.filter(id__in=assigned_subject_ids)
        grades = grades.filter(id__in=assigned_grade_ids)

    return render(request, 'portal/reports/raw_marks.html', {
        'grades': grades,
        'assessments': assessments,
        'streams': streams,
        'subjects': subjects,
        'school': school,
    })

def _assessment_chrono_key(a):
    """Chronological sort key for assessments: the academic period they belong
    to (year, then term), then creation order for same-term assessments."""
    return (
        a.academic_year or 0,
        a.term or '',
        a.created_at or timezone.now(),
        a.id or 0,
    )


def _trend_grading_system(request, marks):
    """Grading scale for the trend chart: ?system= override, else the
    dominant curriculum among the plotted subjects (defaults to CBC)."""
    override = (request.GET.get('system') or '').upper()
    if override in ('CBC', '844'):
        return override
    systems = [m.subject.system for m in marks if m.subject_id]
    return Counter(systems).most_common(1)[0][0] if systems else 'CBC'


def _trend_point(label, avg_pct, grading_system):
    """Convert an average percentage into grade points + grade code for
    the trend chart (e.g. 92% -> 8 EE1 on CBC, or 9 B on 8-4-4)."""
    if grading_system == '844':
        grade = get_844_grade(avg_pct)
        points = GRADE_POINTS_844.get(grade, 0)
    else:
        grade = get_cbc_grade(avg_pct)[0]
        points = GRADE_POINTS_CBC.get(grade, 0)
    return {'label': label, 'avg': round(avg_pct, 1), 'points': points, 'grade': grade}


@login_required
def progress_report_view(request):
    school = request.user.school
    report_type = request.GET.get('type', 'student')

    grades = GradeDefinition.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    all_subjects = Subject.objects.filter(school=school).exclude(name__icontains="test")
    years = Assessment.objects.filter(school=school).values_list('academic_year', flat=True).distinct().order_by('-academic_year')
    
    selected_grade_id = request.GET.get('grade_id')
    selected_subject_id = request.GET.get('subject_id')
    selected_year = request.GET.get('year')
    student_query = request.GET.get('student_query', '')
    
    data = []
    table_data = []
    error = None
    grading_system = 'CBC'
    pathway_recommendation = None
    student = None

    if report_type == 'student' and student_query:
        student = Student.objects.filter(
            Q(first_name__icontains=student_query) | 
            Q(last_name__icontains=student_query) | 
            Q(admission_number__icontains=student_query),
            school=school
        ).first()
        
        if student:
            marks = Mark.objects.filter(student=student).select_related('assessment', 'subject').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
            if selected_year:
                marks = marks.filter(assessment__academic_year=selected_year)
            grading_system = _trend_grading_system(request, marks)
            
            # Group marks by assessment
            assessment_groups = {}
            for m in marks:
                if not m.assessment: continue
                aid = m.assessment.id
                if aid not in assessment_groups:
                    assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name} ({m.assessment.academic_year})", 'created_at': m.assessment.created_at, 'ck': _assessment_chrono_key(m.assessment)}
                
                if m.score >= 0:
                    # Normalize to 100%
                    percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                    assessment_groups[aid]['sum'] += percentage
                    assessment_groups[aid]['count'] += 1
            
            # Oldest to newest by when the assessment was added.
            for aid, group in sorted(assessment_groups.items(), key=lambda x: x[1]['ck']):
                if group['count'] > 0:
                    avg = group['sum'] / group['count']
                    data.append(_trend_point(group['label'], avg, grading_system))
                    table_data.append({**data[-1], 'count': group['count']})

            # Grade 10 pathway recommendation for JSS students with marks.
            if (student.grade and
                    student.grade.learning_stage == LearningStage.JUNIOR_SCHOOL and
                    marks.exists()):
                from .pathway_recommender import recommend_pathway
                pathway_recommendation = recommend_pathway(school, marks)
        else:
            error = "Student not found."

    elif report_type == 'class' and selected_grade_id:
        marks = Mark.objects.filter(student__grade_id=selected_grade_id, school=school).select_related('assessment', 'subject').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
        if selected_year:
            marks = marks.filter(assessment__academic_year=selected_year)
        grading_system = _trend_grading_system(request, marks)
            
        assessment_groups = {}
        for m in marks:
            if not m.assessment: continue
            aid = m.assessment.id
            if aid not in assessment_groups:
                assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name}", 'created_at': m.assessment.created_at, 'ck': _assessment_chrono_key(m.assessment)}
            
            if m.score >= 0:
                percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                assessment_groups[aid]['sum'] += percentage
                assessment_groups[aid]['count'] += 1
        
        # Oldest to newest by when the assessment was added.
        for aid, group in sorted(assessment_groups.items(), key=lambda x: x[1]['ck']):
            if group['count'] > 0:
                avg = group['sum'] / group['count']
                data.append(_trend_point(group['label'], avg, grading_system))
                table_data.append({**data[-1], 'count': group['count']})

    elif report_type == 'subject' and selected_subject_id:
        marks = Mark.objects.filter(subject_id=selected_subject_id, school=school).select_related('assessment', 'subject').order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at')
        if selected_grade_id:
            marks = marks.filter(student__grade_id=selected_grade_id)
        if selected_year:
            marks = marks.filter(assessment__academic_year=selected_year)
        grading_system = _trend_grading_system(request, marks)
            
        assessment_groups = {}
        for m in marks:
            if not m.assessment: continue
            aid = m.assessment.id
            if aid not in assessment_groups:
                assessment_groups[aid] = {'sum': 0, 'count': 0, 'label': f"{m.assessment.name}", 'created_at': m.assessment.created_at, 'ck': _assessment_chrono_key(m.assessment)}
            
            if m.score >= 0:
                percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
                assessment_groups[aid]['sum'] += percentage
                assessment_groups[aid]['count'] += 1
        
        # Oldest to newest by when the assessment was added.
        for aid, group in sorted(assessment_groups.items(), key=lambda x: x[1]['ck']):
            if group['count'] > 0:
                avg = group['sum'] / group['count']
                data.append(_trend_point(group['label'], avg, grading_system))
                table_data.append({**data[-1], 'count': group['count']})

    context = {
        'report_type': report_type,
        'grades': grades,
        'streams': streams,
        'all_subjects': all_subjects,
        'grade_subject_map': _grade_subject_map(school),
        'years': years,
        'selected_grade_id': selected_grade_id,
        'selected_subject_id': selected_subject_id,
        'selected_year': selected_year,
        'student_query': student_query,
        'data': data,
        'table_data': table_data,
        'grading_system': grading_system,
        'points_max': 12 if grading_system == '844' else 8,
        'pathway_recommendation': pathway_recommendation,
        'error': error,
        'progress_student': student if report_type == 'student' else None,
    }
    return render(request, 'portal/reports/progress_report.html', context)


@login_required
def progress_student_options(request):
    """JSON learner list feeding the progress-report class picker —
    ?grade_id= or ?stream_id= scopes the returned students."""
    school = request.user.school
    qs = (Student.objects.filter(school=school, is_alumni=False)
          .select_related('grade', 'stream'))
    stream_id, grade_id = request.GET.get('stream_id'), request.GET.get('grade_id')
    if stream_id:
        qs = qs.filter(stream_id=stream_id)
    elif grade_id:
        qs = qs.filter(grade_id=grade_id)
    else:
        return JsonResponse({'students': []})
    students = [{
        'id': s.pk,
        'name': f'{s.first_name} {s.last_name}'.strip(),
        'adm': s.admission_number,
        'cls': f'{s.grade.name if s.grade else ""} {s.stream.name if s.stream else ""}'.strip(),
    } for s in qs.order_by('first_name', 'last_name')[:400]]
    return JsonResponse({'students': students})


@staff_required
def progress_report_pdf(request):
    """Official printable progress PDFs — student / class / subject
    (update2 blueprint §1.1). ?preview=1 shows scope + missing-branding
    warnings before download."""
    from .progress_pdf import (
        build_bulk_students_pdf, build_class_summary_pdf,
        build_student_progress_pdf, build_students_zip,
        build_subject_progress_pdf,
    )

    school = request.user.school
    branding = SchoolBranding.objects.filter(school=school).first()
    rtype = request.GET.get('type', '')
    year = request.GET.get('year') or None

    students = []
    subject = grade = None
    title = 'Progress Report'
    if rtype == 'student':
        students = [get_object_or_404(
            Student, pk=request.GET.get('student'), school=school)]
        title = 'Student Progress Report'
    elif rtype == 'class':
        grade = get_object_or_404(
            GradeDefinition, pk=request.GET.get('grade_id'), school=school)
        qs = Student.objects.filter(school=school, grade=grade, is_alumni=False)
        if request.GET.get('stream_id'):
            qs = qs.filter(stream_id=request.GET['stream_id'])
        students = list(qs.order_by('first_name', 'last_name'))
        title = 'Class Progress Report'
    elif rtype == 'subject':
        subject = get_object_or_404(
            Subject, pk=request.GET.get('subject_id'), school=school)
        if request.GET.get('grade_id'):
            grade = get_object_or_404(
                GradeDefinition, pk=request.GET['grade_id'], school=school)
        title = 'Subject Progress Report'
    else:
        messages.error(request, "Choose what to print first (student, class or subject).")
        return redirect('portal:progress_report')

    # Pro gate: student/class PDFs are per-learner (every learner in scope
    # must be covered); the subject aggregate is a school-level document.
    denied = (pdf_gate_students(request, students) if students
              else pdf_gate_school(request))
    if denied:
        return denied

    # Preview / confirmation step with missing-branding warning
    if request.GET.get('preview') == '1':
        return render(request, 'portal/reports/progress_pdf_confirm.html', {
            'rtype': rtype, 'students': students, 'subject': subject,
            'grade': grade, 'title': title,
            'missing_branding': not (branding and branding.logo),
            'missing_details': not (school.address or school.phone),
            'query': request.GET.urlencode().replace('preview=1', '').replace('&&', '&').strip('&'),
        })

    base_url = request.build_absolute_uri('/')
    if rtype == 'student':
        pdf = build_student_progress_pdf(school, branding, students[0], year, base_url=base_url)
        resp = HttpResponse(pdf, content_type='application/pdf')
        resp['Content-Disposition'] = (
            f'attachment; filename="progress-{students[0].admission_number}.pdf"')
        return resp

    if rtype == 'class':
        if not students:
            messages.error(request, "No learners found for that class.")
            return redirect('portal:progress_report')
        if request.GET.get('zip') == '1':
            blob = build_students_zip(school, branding, students, year, base_url=base_url)
            resp = HttpResponse(blob, content_type='application/zip')
            resp['Content-Disposition'] = (
                f'attachment; filename="progress-{grade.name}.zip"')
            log_activity(request, f"Downloaded class progress ZIP ({grade.name})",
                         category='OTHER')
            return resp
        if request.GET.get('bulk') == '1':
            pdf = build_bulk_students_pdf(school, branding, students, year)
            fname = f'progress-{grade.name}-all.pdf'
        else:
            pdf = build_class_summary_pdf(
                school, branding, students,
                f'{grade.name}' + (f" {students[0].stream.name}"
                                   if request.GET.get('stream_id') and students and students[0].stream else ''),
                year)
            fname = f'progress-class-{grade.name}.pdf'
        resp = HttpResponse(pdf, content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{fname}"'
        log_activity(request, f"Downloaded {title} ({grade.name})", category='OTHER')
        return resp

    pdf = build_subject_progress_pdf(school, branding, subject, grade, year, base_url=base_url)
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = (
        f'attachment; filename="progress-{subject.code or subject.name}.pdf"')
    log_activity(request, f"Downloaded Subject Progress PDF ({subject.name})",
                 category='OTHER')
    return resp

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
        timetabler_name = request.POST.get('timetabler_name')

        if report_card_name is not None:
            branding.report_card_name = report_card_name

        if head_designation:
            branding.head_designation = head_designation

        if head_name is not None:
            branding.head_name = head_name

        if timetabler_name is not None:
            branding.timetabler_name = timetabler_name

        # Removal Logic
        if request.POST.get('clear_logo') == 'true':
            if branding.logo: branding.logo.delete()
        if request.POST.get('clear_sig') == 'true':
            if branding.head_signature: branding.head_signature.delete()
        if request.POST.get('clear_stamp') == 'true':
            if branding.school_stamp: branding.school_stamp.delete()
        if request.POST.get('clear_tt_sig') == 'true':
            if branding.timetabler_signature: branding.timetabler_signature.delete()

        if 'logo' in request.FILES: branding.logo = request.FILES['logo']

        # Admin-role ribbon labels & colours (editable per school — blueprint §5)
        for role_key in AdminRole.values:
            label = (request.POST.get(f'ribbon_label_{role_key}') or '').strip()[:20]
            colour = (request.POST.get(f'ribbon_colour_{role_key}') or '').strip()[:9]
            if not label and not colour:
                continue
            default_label, default_colour = ADMIN_ROLE_RIBBON_DEFAULTS[role_key]
            style, _ = RoleRibbonStyle.objects.get_or_create(
                school=school, role=role_key,
                defaults={'short_label': default_label, 'colour': default_colour},
            )
            style.short_label = label or default_label
            style.colour = colour or default_colour
            style.save(update_fields=['short_label', 'colour'])
        if hasattr(school, '_ribbon_styles'):
            del school._ribbon_styles

        # Signature Handling (File or Base64)
        def _b64_to_file(data_url, prefix):
            from django.core.files.base import ContentFile
            import base64
            import uuid
            fmt, imgstr = data_url.split(';base64,')
            return ContentFile(base64.b64decode(imgstr), name=f"{prefix}_{uuid.uuid4()}.{fmt.split('/')[-1]}")

        sig_base64 = request.POST.get('signature_base64')
        if sig_base64 and ';base64,' in sig_base64:
            branding.head_signature = _b64_to_file(sig_base64, 'head_sig')
        elif 'head_signature' in request.FILES:
            branding.head_signature = request.FILES['head_signature']

        tt_sig_base64 = request.POST.get('tt_signature_base64')
        if tt_sig_base64 and ';base64,' in tt_sig_base64:
            branding.timetabler_signature = _b64_to_file(tt_sig_base64, 'tt_sig')
        elif 'timetabler_signature' in request.FILES:
            branding.timetabler_signature = request.FILES['timetabler_signature']

        if 'school_stamp' in request.FILES: branding.school_stamp = request.FILES['school_stamp']
        branding.save()

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'message': "Branding updated successfully!",
                'logo_url': branding.logo.url if branding.logo else '',
                'stamp_url': branding.school_stamp.url if branding.school_stamp else '',
                'sig_url': branding.head_signature.url if branding.head_signature else '',
                'tt_sig_url': branding.timetabler_signature.url if branding.timetabler_signature else '',
            })

        messages.success(request, "Branding updated successfully!")
        return redirect('portal:branding_setup')

    return render(request, 'portal/reports/branding_setup.html', {
        'branding': branding,
        'ribbon_styles': role_ribbon_styles(school),
        'admin_role_order': ADMIN_ROLE_ORDER,
    })

@login_required
def class_teachers_setup(request):
    """
    RESTRICTED: Only Administrators can assign teachers to specific classes.
    Handles both grades with streams and grades without streams.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can assign class teachers.")
        return redirect('portal:dashboard')

    school = request.user.school
    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    grades = GradeDefinition.objects.filter(school=school)

    # Clean up orphaned class teacher assignments
    # Case 1: Teacher assigned to a stream that no longer exists
    # Case 2: Teacher assigned to a grade with no streams but has a stream assignment
    for teacher in teachers:
        if teacher.is_class_teacher:
            # Check if assigned stream still exists
            if teacher.assigned_stream:
                try:
                    teacher.assigned_stream  # This will raise if stream was deleted
                except StreamDefinition.DoesNotExist:
                    teacher.assigned_stream = None
                    teacher.save()
                    messages.warning(request, f"Fixed orphaned stream assignment for {teacher.first_name} {teacher.last_name}")
            
            # Check if teacher is assigned to a grade that now has streams
            # but the teacher is not assigned to any specific stream
            if teacher.assigned_grade and not teacher.assigned_stream:
                grade_streams = streams.filter(grade=teacher.assigned_grade)
                if grade_streams.exists():
                    # Grade now has streams, clear the grade-level assignment
                    # to avoid confusion
                    teacher.assigned_grade = None
                    teacher.is_class_teacher = False
                    teacher.save()
                    messages.info(request, f"Updated {teacher.first_name} {teacher.last_name}: Grade now has streams, please assign to specific stream")

    if request.method == 'POST':
        teacher_id = request.POST.get('teacher_id')
        stream_id = request.POST.get('stream_id')
        grade_id = request.POST.get('grade_id')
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

        if is_ct:
            # Handle stream assignment if provided
            if stream_id:
                stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
                existing = TeacherProfile.objects.filter(
                    school=school, is_class_teacher=True, assigned_stream=stream
                ).exclude(id=teacher.id).first()
                if existing:
                    messages.error(request, f"{stream.grade.name} - {stream.name} already has a class teacher ({existing.first_name} {existing.last_name}). Unassign them first.")
                    return redirect('portal:class_teachers_setup')
                teacher.assigned_stream = stream
                teacher.assigned_grade = stream.grade
            # Handle grade-only assignment if no stream provided
            elif grade_id:
                grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
                # Check if grade has streams - if it does, require stream selection
                grade_streams = streams.filter(grade=grade)
                if grade_streams.exists():
                    messages.error(request, f"Grade {grade.name} has streams. Please select a specific stream.")
                    return redirect('portal:class_teachers_setup')
                else:
                    # Grade has no streams, allow grade-level assignment
                    existing = TeacherProfile.objects.filter(
                        school=school, is_class_teacher=True,
                        assigned_grade=grade, assigned_stream__isnull=True
                    ).exclude(id=teacher.id).first()
                    if existing:
                        messages.error(request, f"{grade.name} already has a class teacher ({existing.first_name} {existing.last_name}). Unassign them first.")
                        return redirect('portal:class_teachers_setup')
                    teacher.assigned_grade = grade
                    teacher.assigned_stream = None
            else:
                # No stream or grade selected, clear assignments
                teacher.assigned_stream = None
                teacher.assigned_grade = None
        else:
            # Not a class teacher, clear all assignments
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
def save_class_teacher_async(request):
    """
    AJAX endpoint for saving class teacher assignments asynchronously.
    """
    if request.user.role != User.Role.ADMIN:
        return JsonResponse({'error': 'Access Denied'}, status=403)

    try:
        school = request.user.school
        teacher_id = request.POST.get('teacher_id')
        stream_id = request.POST.get('stream_id')
        grade_id = request.POST.get('grade_id')
        is_ct = request.POST.get('is_class_teacher') == 'on'
        signature = request.FILES.get('signature')
        sig_base64 = request.POST.get('signature_base64')

        teacher = get_object_or_404(TeacherProfile, id=teacher_id, school=school)
        streams = StreamDefinition.objects.filter(school=school).select_related('grade')

        # Signature Handling (File or Base64)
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

        if is_ct:
            if stream_id:
                stream = get_object_or_404(StreamDefinition, id=stream_id, school=school)
                existing = TeacherProfile.objects.filter(
                    school=school, is_class_teacher=True, assigned_stream=stream
                ).exclude(id=teacher.id).first()
                if existing:
                    return JsonResponse({'success': False, 'error': f"{stream.grade.name} - {stream.name} already has a class teacher ({existing.first_name} {existing.last_name}). Unassign them first."}, status=400)
                teacher.assigned_stream = stream
                teacher.assigned_grade = stream.grade
            elif grade_id:
                grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
                grade_streams = streams.filter(grade=grade)
                if grade_streams.exists():
                    return JsonResponse({'success': False, 'error': f"Grade {grade.name} has streams. Please select a specific stream."}, status=400)
                else:
                    existing = TeacherProfile.objects.filter(
                        school=school, is_class_teacher=True,
                        assigned_grade=grade, assigned_stream__isnull=True
                    ).exclude(id=teacher.id).first()
                    if existing:
                        return JsonResponse({'success': False, 'error': f"{grade.name} already has a class teacher ({existing.first_name} {existing.last_name}). Unassign them first."}, status=400)
                    teacher.assigned_grade = grade
                    teacher.assigned_stream = None
            else:
                teacher.assigned_stream = None
                teacher.assigned_grade = None
        else:
            teacher.assigned_stream = None
            teacher.assigned_grade = None

        teacher.save()
        return JsonResponse({
            'success': True,
            'message': f"Updated assignment for {teacher.first_name}",
            'teacher_id': teacher.id,
            'is_class_teacher': teacher.is_class_teacher,
            'assigned_grade_id': teacher.assigned_grade_id,
            'assigned_stream_id': teacher.assigned_stream_id
        })

    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

def _rankings_computed(request):
    """Core merit-list computation shared by /reports/view-rankings/ and the
    mobile rankings endpoint. Reads grade/stream/pathway/assessments/weights/
    grading_system from request.GET. `weights_error` is set when the selected
    assessment weights exceed 100%."""
    school = request.user.school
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
    has_streams = False
    valid_assessment_ids = []
    selected_pathway_context = ''
    prev_assessment = None
    weights_error = None
    grade = get_object_or_404(GradeDefinition, id=grade_id, school=school)
    enabled_pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().order_by('name')

    has_streams = grade.streams.exists()
    all_students_in_grade = Student.objects.filter(grade=grade, school=school).select_related('stream')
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
    subjects = Subject.objects.filter(school=school).exclude(name__icontains="test").exclude(name__in=REPORT_EXCLUDED_SUBJECTS)
    if grade.category:
        subjects = subjects.filter(grade_categories=grade.category)
    subjects = _dedupe_subject_list([s for s in subjects if not _is_report_excluded(s.name)])
    _name_ids = _subject_name_groups(school)

    # Get weights as direct percentage contributions.
    weights, valid_assessment_ids = parse_assessment_weights(request, selected_assessment_ids)
    total_weight = sum(weights.values())
    if total_weight > 100.0:
        weights_error = "Total selected assessment weights cannot exceed 100%. Please adjust the weights."
        weights = {}
        valid_assessment_ids = []

    # PRE-FETCH: Get all marks for all students in the grade (to compute overall rank)
    all_marks = Mark.objects.filter(
        student__in=all_students_in_grade,
        assessment_id__in=valid_assessment_ids
    ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score', 'paper_scores')

    majority_modes = _majority_subject_assessment_modes(all_marks)

    marks_lookup = {}
    for m in all_marks:
        sid, sub_id, aid = m['student_id'], m['subject_id'], m['assessment_id']
        if majority_modes.get((sub_id, aid)) != _mark_mode(m['paper_scores']):
            continue
        if sid not in marks_lookup: marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id][aid] = normalize_score(float(m['score']), m['max_score'])

    # PREVIOUS POINTS LOGIC
    previous_avg_lookup = {}
    previous_pts_lookup = {}
    prev_subject_lookup = {}  # sid -> {subject_id: normalized score}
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
            prev_norm = normalize_score(pm['score'], pm['max_score'])
            temp_prev[sid].append(prev_norm)
            prev_subject_lookup.setdefault(sid, {})[pm['subject_id']] = prev_norm

        for sid, scores in temp_prev.items():
            if scores:
                previous_avg_lookup[sid] = round(sum(scores) / len(scores), 2)
                previous_pts_lookup[sid] = sum(
                    get_grade_points(float(s), 'CBC') for s in scores
                ) / len(scores)

    # Grade 1-9 (primary + JSS): every listed subject is compulsory, so a
    # missing mark makes the aggregate invalid — suppress avg/dev/grade.
    strict_complete = grade.learning_stage in (
        LearningStage.PRIMARY, LearningStage.JUNIOR_SCHOOL
    )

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
                # Merge marks recorded under duplicate same-named subject rows
                subject_marks = {}
                for mid in _name_ids.get(subject.name.strip().casefold(), [subject.id]):
                    for aid, v in student_marks.get(mid, {}).items():
                        if v is not None and aid not in subject_marks:
                            subject_marks[aid] = v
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
                    except Exception:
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
            prev_avg = previous_avg_lookup.get(student.id, None)

            missing_count = sum(1 for sub in ranking_subjects if subject_results.get(sub.id) is None)

            invalid_result = strict_complete and missing_count > 0

            # CBC (Grade 1-12): Prev/Dev/Avg columns are expressed in
            # grading-scale points — same maths as the report card
            # (per-subject points averaged). 8-4-4 keeps percentages.
            avg_points = prev_points = deviation_points = None
            if grading_system == 'CBC':
                pts = [get_grade_points(v, 'CBC') for v in subject_averages]
                avg_pts = sum(pts) / len(pts) if pts else 0
                prev_pts = previous_pts_lookup.get(student.id)
                avg_points = round(avg_pts, 1)
                prev_points = round(prev_pts, 1) if prev_pts is not None else None
                deviation_points = round(avg_pts - prev_pts, 2) if prev_pts is not None else None

            if invalid_result:
                avg_points = None
                deviation_points = None

            results.append({
                'student': student,
                'subject_results': subject_results,
                'subject_display': subject_display,
                'subject_score_map': subject_score_map,
                'subject_grade_map': subject_grade_map,
                'total_avg': round(avg, 2),
                'prev_avg': prev_avg,
                'deviation': round(float(avg) - float(prev_avg), 2) if prev_avg is not None else None,
                'avg_points': avg_points,
                'prev_points': prev_points,
                'deviation_points': deviation_points,
                'grade': None if invalid_result else (get_844_grade(avg) if grading_system == '844' else get_cbc_grade(avg)[0]),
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
                pathway_subjects = _dedupe_subject_list([s for s in get_pathway_enabled_subjects(school, p) if not _is_report_excluded(s.name)])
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
        subjects = _dedupe_subject_list([s for s in get_pathway_enabled_subjects(school, selected_pathway) if not _is_report_excluded(s.name)])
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
            grade=grade,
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

                # Most improved vs the previous assessment: for CBC the
                # grade-level jump (points) decides, with the % delta as
                # tie-break; 8-4-4 ranks by % delta.
                if prev_assessment:
                    best = None
                    for r in rankings:
                        cur_score = r['subject_results'].get(subject.id)
                        if cur_score is None:
                            continue
                        prev_score = None
                        for mid in _name_ids.get(subject.name.strip().casefold(), [subject.id]):
                            v = prev_subject_lookup.get(r['student'].id, {}).get(mid)
                            if v is not None:
                                prev_score = v
                                break
                        if prev_score is None:
                            continue
                        d_pct = float(cur_score) - float(prev_score)
                        d_pts = get_grade_points(cur_score, 'CBC') - get_grade_points(prev_score, 'CBC')
                        key = (d_pts, d_pct) if grading_system == 'CBC' else (d_pct,)
                        if best is None or key > best['key']:
                            best = {'key': key, 'student': r['student'], 'd_pct': d_pct, 'd_pts': d_pts}
                    if best is not None:
                        summary['subject_stats'][subject.id]['most_improved'] = {
                            'student': best['student'],
                            'delta_pct': round(best['d_pct'], 1),
                            'delta_pts': best['d_pts'],
                        }

        # Most improved student overall vs the previous assessment
        if prev_assessment:
            best_ov = None
            for r in rankings:
                if grading_system == 'CBC':
                    if r['deviation_points'] is None:
                        continue
                    key = (r['deviation_points'], r['deviation'] or 0)
                else:
                    if r['deviation'] is None:
                        continue
                    key = (r['deviation'],)
                if best_ov is None or key > best_ov['key']:
                    best_ov = {'key': key, 'r': r}
            if best_ov:
                r = best_ov['r']
                summary['most_improved_overall'] = {
                    'student': r['student'],
                    'delta_pct': r['deviation'],
                    'delta_pts': r['deviation_points'],
                    'prev_avg': r['prev_avg'],
                    'total_avg': r['total_avg'],
                    'prev_assessment_name': prev_assessment.name,
                }

        # Rank Subjects by Performance
        summary['ranked_subjects'] = sorted(
            [data for sid, data in summary['subject_stats'].items()],
            key=lambda x: x['avg'],
            reverse=True
        )
        for idx, item in enumerate(summary['ranked_subjects']):
            item['rank'] = idx + 1

        # 2. Grade Counts (invalid rows — missing subjects — have no grade)
        for r in rankings:
            g = r['grade']
            if g:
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


    return {
        'grade': grade,
        'has_streams': has_streams,
        'subjects': subjects,
        'rankings': rankings,
        'pathway_rankings': pathway_rankings,
        'summary': summary,
        'valid_assessment_ids': valid_assessment_ids,
        'selected_pathway_context': selected_pathway_context,
        'prev_assessment': prev_assessment,
        'weights_error': weights_error,
        'grading_system': grading_system,
    }


@login_required
def view_rankings(request):
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can view rankings.")
        return redirect('portal:dashboard')
    school = request.user.school
    grades = GradeDefinition.objects.filter(school=school).prefetch_related('streams')
    assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades').order_by('-id')
    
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
    has_streams = False
    valid_assessment_ids = []
    selected_pathway_context = ''
    enabled_pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().order_by('name')

    if grade_id and selected_assessment_ids:
        computed = _rankings_computed(request)
        if computed['weights_error']:
            messages.error(request, computed['weights_error'])
        grade = computed['grade']
        has_streams = computed['has_streams']
        subjects = computed['subjects']
        rankings = computed['rankings']
        pathway_rankings = computed['pathway_rankings']
        summary = computed['summary']
        valid_assessment_ids = computed['valid_assessment_ids']
        selected_pathway_context = computed['selected_pathway_context']
        grading_system = computed['grading_system']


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
        'active': 'rankings',
        'is_paid_account': school.is_paid if school else False,
        'school': school,
        'has_streams': has_streams
    })

@login_required
def generate_reports(request):
    school = request.user.school
    teacher = getattr(request.user, 'teacher_profile', None)
    is_admin = request.user.role == User.Role.ADMIN
    is_class_teacher = teacher and teacher.is_class_teacher and teacher.assigned_grade_id
    if not is_admin and not is_class_teacher:
        messages.error(request, "Access Denied: Only administrators or class teachers can generate reports.")
        return redirect('portal:dashboard')
    grades = GradeDefinition.objects.filter(school=school)
    streams = StreamDefinition.objects.filter(school=school).select_related('grade')
    academic_terms = AcademicTerm.objects.filter(school=school).order_by('-year', '-is_active', 'name')
    fee_structures = FeeStructure.objects.filter(school=school).select_related('category', 'grade').order_by('category__name', 'grade__name', 'term')
    enabled_pathways = Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True
    ).distinct().order_by('name')

    selected_grade = request.GET.get('grade_id')
    selected_stream = request.GET.get('stream_id')
    if not is_admin:
        grades = grades.filter(id=teacher.assigned_grade_id)
        streams = streams.filter(id=teacher.assigned_stream_id)
        selected_grade = str(teacher.assigned_grade_id)
        selected_stream = str(teacher.assigned_stream_id) if teacher.assigned_stream_id else ''
    
    selected_term_id = request.GET.get('term_id')
    assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades')
    
    if selected_term_id:
        assessments = assessments.filter(academic_term_id=selected_term_id)
    elif academic_terms.filter(is_active=True).exists():
        # Default to active term if no term selected
        active_term = academic_terms.filter(is_active=True).first()
        assessments = assessments.filter(Q(academic_term=active_term) | Q(academic_year=active_term.year))

    assessments = assessments.order_by('created_at', 'id')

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
        'selected_grade': selected_grade,
        'selected_stream': selected_stream,
        'selected_pathway': request.GET.get('pathway_id', ''),
        'selected_fee': request.GET.get('outstanding_fee_id', 'all'),
        'fee_structures': fee_structures,
        'selected_assessments': valid_aids,
        'system': request.GET.get('system', 'CBC'),
        'selected_include_ranking': request.GET.get('include_ranking', 'on'),
        'ranking_mode': request.GET.get('ranking_mode', 'rank'),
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

    assignments = SubjectAssignment.objects.filter(school=school, subject__in=subjects)\
        .filter(Q(stream__in=streams) | Q(stream__isnull=True, grade=selected_grade))
    assigned_map = {(a.stream_id, a.subject_id) for a in assignments if a.stream_id}
    # Grade-level assignments (no stream) cover every stream in the grade
    grade_assigned = {a.subject_id for a in assignments if a.stream_id is None}

    stream_columns = list(streams) or [None]
    for stream in stream_columns:
        for subject in subjects:
            covered = (
                subject.id in grade_assigned
                if stream is None
                else (stream.id, subject.id) in assigned_map or subject.id in grade_assigned
            )
            if not covered:
                missing_subjects.append({
                    'stream_name': f"{stream.grade.name} {stream.name}" if stream else selected_grade.name,
                    'subject_name': subject.name
                })

        if stream is not None:
            has_ct = TeacherProfile.objects.filter(school=school, is_class_teacher=True, assigned_stream=stream).exists()
            if not has_ct:
                missing_class_teachers.append({
                    'stream_name': f"{stream.grade.name} {stream.name}"
                })
        else:
            # Grade has no streams — class teacher is assigned at grade level
            has_ct = TeacherProfile.objects.filter(
                school=school, is_class_teacher=True,
                assigned_grade=selected_grade, assigned_stream__isnull=True
            ).exists()
            if not has_ct:
                missing_class_teachers.append({
                    'stream_name': selected_grade.name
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
    teacher = getattr(request.user, 'teacher_profile', None)
    is_admin = request.user.role == User.Role.ADMIN
    is_class_teacher = teacher and teacher.is_class_teacher and teacher.assigned_grade_id
    if not is_admin and not is_class_teacher:
        messages.error(request, "Access Denied: Only administrators or class teachers can download reports.")
        return redirect('portal:dashboard')
    selected_aid_strings = request.GET.getlist('assessment_id')
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    pathway_id = request.GET.get('pathway_id')
    system = request.GET.get('system', 'CBC')
    if not is_admin:
        grade_id = teacher.assigned_grade_id
        stream_id = teacher.assigned_stream_id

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
    elif not is_admin:
        # Grade-level class teacher: only stream-less students in their grade
        query = query.filter(stream__isnull=True)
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
    subjects = subjects.exclude(name__icontains="test").exclude(name__in=REPORT_EXCLUDED_SUBJECTS)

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

@login_required
def get_subject_max_score_ajax(request):
    """AJAX endpoint to fetch the saved max score for a subject+assessment combination."""
    school = request.user.school
    assessment_id = request.GET.get('assessment_id')
    subject_id = request.GET.get('subject_id')
    
    if not assessment_id or not subject_id:
        return JsonResponse({
            'max_score': 100,
            'is_multi_paper': False,
            'entry_mode': 'single',
            'calculation_mode': 'direct_sum',
            'papers_config': [],
        })
    
    try:
        assessment = get_object_or_404(Assessment, id=assessment_id, school=school)
        subject = get_object_or_404(Subject, id=subject_id, school=school)
        config = get_subject_assessment_config(school, assessment, subject)
        return JsonResponse(config)
    except Exception as e:
        return JsonResponse({
            'max_score': 100,
            'is_multi_paper': False,
            'entry_mode': 'single',
            'calculation_mode': 'direct_sum',
            'papers_config': [],
        })


def get_subject_assessment_max_score(school, assessment, subject, default=100):
    """Return the configured max score for a subject within an assessment."""
    config = AssessmentSubjectMaxScore.objects.filter(
        school=school, assessment=assessment, subject=subject
    ).first()
    if config:
        return config.max_score
    mark = Mark.objects.filter(
        school=school, assessment=assessment, subject=subject
    ).values('max_score').first()
    if mark:
        return mark['max_score']
    return default


def save_subject_assessment_max_score(school, assessment, subject, max_score,
                                      is_multi_paper=False, entry_mode='single',
                                      calculation_mode='direct_sum', papers_config=None):
    """Persist max score and paper config per subject+assessment."""
    AssessmentSubjectMaxScore.objects.update_or_create(
        school=school, assessment=assessment, subject=subject,
        defaults={
            'max_score': max_score,
            'is_multi_paper': is_multi_paper,
            'entry_mode': entry_mode,
            'calculation_mode': calculation_mode,
            'papers_config': papers_config if papers_config is not None else [],
        }
    )
    # Sync the single-score max on existing marks; multi marks carry their own per-student total
    if not is_multi_paper:
        Mark.objects.filter(
            school=school, assessment=assessment, subject=subject
        ).update(max_score=max_score)


def _mark_mode(paper_scores):
    """Return 'multi' if paper_scores contains per-paper data, else 'single'."""
    if not paper_scores:
        return 'single'
    if isinstance(paper_scores, dict) and not paper_scores:
        return 'single'
    return 'multi'


def _majority_subject_assessment_modes(marks):
    """For each (subject, assessment) pair, decide whether the majority of marks
    were entered in single or multi-paper mode."""
    counts = {}
    for m in marks:
        key = (m['subject_id'], m.get('assessment_id'))
        if key not in counts:
            counts[key] = {'single': 0, 'multi': 0}
        counts[key][_mark_mode(m.get('paper_scores'))] += 1
    return {key: 'multi' if c['multi'] > c['single'] else 'single' for key, c in counts.items()}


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


def short_assessment_name(name):
    """Return a compact header name for the score-column sub-columns.

    Rules:
      - 'CAT 1' / 'CAT 2' -> 'C1', 'C2'
      - 'Assessment 1'    -> 'A1'  (avoid 'Ass')
      - 'Test 1'          -> 'T1'
      - 'Mid term exam'   -> 'Mid'
      - 'End term exam'   -> 'End'
      - 'Opening exam'    -> 'Op'
      - Fallback to first three safe letters.
    """
    if not name:
        return ''
    n = name.lower()
    m = re.search(r'(?:^|\s)mid\s*(\d+)', n)
    if m:
        return f"Mid{m.group(1)}"
    if 'mid' in n:
        return 'Mid'
    m = re.search(r'(?:^|\s)end\s*(\d+)', n)
    if m:
        return f"End{m.group(1)}"
    if 'end' in n or 'final' in n:
        return 'End'
    m = re.search(r'(?:^|\s)open\s*(\d+)', n)
    if m:
        return f"Op{m.group(1)}"
    if 'open' in n:
        return 'Op'
    m = re.search(r'(?:^|\s)cat\s*(\d+)', n)
    if m:
        return f"C{m.group(1)}"
    m = re.search(r'(?:^|\s)assessment\s*(\d+)', n)
    if m:
        return f"A{m.group(1)}"
    m = re.search(r'(?:^|\s)test\s*(\d+)', n)
    if m:
        return f"T{m.group(1)}"
    m = re.search(r'(?:^|\s)exam\s*(\d+)', n)
    if m:
        return f"Ex{m.group(1)}"
    m = re.search(r'(?:^|\s)term\s*(\d+)', n)
    if m:
        return f"Tm{m.group(1)}"
    short = name[:3].strip()
    if short.lower().startswith('ass'):
        short = name[:4].strip() if len(name) >= 4 else 'A'
    return short.title()


def get_default_paper_config(subject, grade=None):
    """Return a default (papers_config, calculation_mode) for known multi-paper subjects."""
    name = subject.name.lower()
    stage = subject.learning_stage
    system = subject.system

    # Many subjects have the wrong learning_stage, so also look at linked grade categories
    grade_codes = set(subject.grade_categories.values_list('code', flat=True))
    grade_cat = grade.category.code if grade and grade.category else None
    is_jss = (stage == 'JUNIOR_SCHOOL' or grade_cat == 'JSS' or 'JSS' in grade_codes)
    is_senior = (stage == 'SENIOR_SCHOOL' or grade_cat in ('SS_CBC', 'SS_844') or 'SS_CBC' in grade_codes or 'SS_844' in grade_codes)

    # Junior School (JSS / KJSEA)
    if is_jss:
        if 'integrated science' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Theory)', 'max_marks': 70},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Practical)', 'max_marks': 30},
            ], 'direct_sum'
        if 'pre-technical' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Theory)', 'max_marks': 80},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Project)', 'max_marks': 40},
            ], 'direct_sum'
        if 'creative arts' in name or 'creative art' in name or 'sports' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Practical / Project)', 'max_marks': 100},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Theory)', 'max_marks': 100},
            ], 'direct_sum'
        if 'agriculture' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Theory)', 'max_marks': 70},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Project)', 'max_marks': 30},
            ], 'direct_sum'
        if 'english' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1', 'max_marks': 50},
                {'paper_code': 'p2', 'paper_name': 'Paper 2', 'max_marks': 50},
            ], 'direct_sum'
        if 'kiswahili' in name or 'sign language' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Lugha)', 'max_marks': 50},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Insha / Fasihi)', 'max_marks': 50},
            ], 'direct_sum'

    # Senior School (8-4-4 & CBE)
    if is_senior:
        if any(s in name for s in ['chemistry', 'physics', 'biology']):
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1', 'max_marks': 80},
                {'paper_code': 'p2', 'paper_name': 'Paper 2', 'max_marks': 80},
                {'paper_code': 'p3', 'paper_name': 'Paper 3 (Practical)', 'max_marks': 40},
            ], 'practical_weighted'
        if 'mathematics' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1', 'max_marks': 100},
                {'paper_code': 'p2', 'paper_name': 'Paper 2', 'max_marks': 100},
            ], 'direct_sum'
        if 'english' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1', 'max_marks': 60},
                {'paper_code': 'p2', 'paper_name': 'Paper 2', 'max_marks': 80},
                {'paper_code': 'p3', 'paper_name': 'Paper 3', 'max_marks': 60},
            ], 'direct_sum'
        if 'kiswahili' in name or 'sign language' in name:
            return [
                {'paper_code': 'p1', 'paper_name': 'Paper 1 (Insha)', 'max_marks': 40},
                {'paper_code': 'p2', 'paper_name': 'Paper 2 (Lugha)', 'max_marks': 80},
                {'paper_code': 'p3', 'paper_name': 'Paper 3 (Fasihi)', 'max_marks': 80},
            ], 'direct_sum'

    return [], 'direct_sum'


def get_subject_assessment_config(school, assessment, subject, grade=None, desired_mode=None):
    """Return the full assessment/subject paper configuration.

    Falls back to a default based on subject name/level if no saved config exists.
    ``desired_mode`` allows the UI to preview a mode before it is persisted.
    """
    config = AssessmentSubjectMaxScore.objects.filter(
        school=school, assessment=assessment, subject=subject
    ).first()

    default_papers, default_calc = get_default_paper_config(subject, grade=grade)

    # If the user explicitly wants multi and a default is known, honour that choice
    # even when a single-mode record was previously saved. Use any saved custom papers first.
    if desired_mode == 'multi' and default_papers:
        papers = (config.papers_config if config and config.papers_config else default_papers)
        calc = (config.calculation_mode if config and config.papers_config else default_calc)
        return {
            'max_score': sum(p.get('max_marks', 0) for p in papers),
            'is_multi_paper': True,
            'entry_mode': 'multi',
            'calculation_mode': calc,
            'papers_config': papers,
        }

    if desired_mode == 'single':
        if config:
            return {
                'max_score': config.max_score,
                'is_multi_paper': False,
                'entry_mode': 'single',
                'calculation_mode': config.calculation_mode,
                'papers_config': [],
            }
        return {
            'max_score': 100,
            'is_multi_paper': False,
            'entry_mode': 'single',
            'calculation_mode': 'direct_sum',
            'papers_config': [],
        }

    # A saved single-mode config wins over the defaults
    if config and not config.is_multi_paper:
        return {
            'max_score': config.max_score,
            'is_multi_paper': False,
            'entry_mode': 'single',
            'calculation_mode': config.calculation_mode,
            'papers_config': [],
        }

    # Multi-paper: use saved papers or fall back to the default
    if config and config.is_multi_paper:
        papers = config.papers_config if config.papers_config else default_papers
        if papers:
            return {
                'max_score': sum(p.get('max_marks', 0) for p in papers),
                'is_multi_paper': True,
                'entry_mode': 'multi',
                'calculation_mode': config.calculation_mode or default_calc,
                'papers_config': papers,
            }

    # No saved config, fall back to a default if available
    if default_papers:
        return {
            'max_score': sum(p.get('max_marks', 0) for p in default_papers),
            'is_multi_paper': True,
            'entry_mode': 'multi',
            'calculation_mode': default_calc,
            'papers_config': default_papers,
        }

    return {
        'max_score': 100,
        'is_multi_paper': False,
        'entry_mode': 'single',
        'calculation_mode': 'direct_sum',
        'papers_config': [],
    }


def calculate_subject_score(paper_scores, papers_config, calculation_mode='direct_sum'):
    """Calculate total raw, total max, and percentage from paper scores.

    paper_scores: dict {paper_code: value or '' / None}
    papers_config: list of {paper_code, max_marks}
    """
    if not papers_config:
        return None

    entered = {}
    total_raw = 0.0
    total_max = 0.0

    for p in papers_config:
        code = p.get('paper_code')
        max_marks = float(p.get('max_marks', 0))
        raw = paper_scores.get(code)
        if raw not in (None, '', -1, '-1'):
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            entered[code] = val
            total_raw += val
            total_max += max_marks

    if not entered:
        return {
            'total_raw': 0,
            'total_max': 0,
            'percentage': None,
            'entered_papers': 0,
            'total_papers': len(papers_config),
            'incomplete': True,
        }

    # Full practical-weighted formula only when all three science papers are present
    if calculation_mode == 'practical_weighted' and len(entered) == 3:
        p1 = float(entered.get('p1', 0))
        p2 = float(entered.get('p2', 0))
        p3 = float(entered.get('p3', 0))
        total_raw = (p1 + p2) / 2.0 + p3
        total_max = 120.0

    percentage = (total_raw / total_max * 100.0) if total_max > 0 else None
    return {
        'total_raw': round(total_raw, 2),
        'total_max': round(total_max, 2),
        'percentage': round(percentage, 2) if percentage is not None else None,
        'entered_papers': len(entered),
        'total_papers': len(papers_config),
        'incomplete': len(entered) < len(papers_config),
    }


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

GRADE_POINTS_CBC = {
    'EE1': 8, 'EE2': 7, 'ME1': 6, 'ME2': 5,
    'AE1': 4, 'AE2': 3, 'BE1': 2, 'BE2': 1,
}
GRADE_POINTS_844 = {
    'A': 12, 'A-': 11, 'B+': 10, 'B': 9, 'B-': 8, 'C+': 7,
    'C': 6, 'C-': 5, 'D+': 4, 'D': 3, 'D-': 2, 'E': 1,
}

def get_grade_points(score, system='CBC'):
    """Points a mark earns on the grading scale: EE1=8 … BE2=1 for CBC,
    A=12 … E=1 for 8-4-4."""
    try:
        s = float(score)
    except (TypeError, ValueError):
        return 0
    if system == 'CBC':
        return GRADE_POINTS_CBC.get(get_cbc_grade(s)[0], 0)
    return GRADE_POINTS_844.get(get_844_grade(s), 0)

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

    denied = pdf_gate_students(request, students)
    if denied:
        return denied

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
    ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score', 'paper_scores')

    majority_modes = _majority_subject_assessment_modes(all_marks)

    # Structure marks for O(1) lookup: marks_lookup[student_id][subject_id][assessment_id] = score
    marks_lookup = {}
    student_subject_ids = {}
    for m in all_marks:
        sid = m['student_id']
        sub_id = m['subject_id']
        aid = m['assessment_id']
        if majority_modes.get((sub_id, aid)) != _mark_mode(m['paper_scores']):
            continue
        if sid not in marks_lookup: marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id][aid] = normalize_score(m['score'], m['max_score'])
        if sub_id:
            if sid not in student_subject_ids: student_subject_ids[sid] = set()
            student_subject_ids[sid].add(sub_id)

    # PRE-FETCH: Get ALL subject assignments for the streams of these students
    # (plus grade-level assignments for students whose grades have no streams)
    stream_ids = students.values_list('stream_id', flat=True).distinct()
    grade_ids = students.values_list('grade_id', flat=True).distinct()
    all_assignments = SubjectAssignment.objects.filter(
        Q(stream_id__in=stream_ids) | Q(stream__isnull=True, grade_id__in=grade_ids, school=school)
    ).select_related('subject', 'teacher')

    assignments_lookup = {}
    for sa in all_assignments:
        if sa.stream_id not in assignments_lookup: assignments_lookup[sa.stream_id] = []
        assignments_lookup[sa.stream_id].append(sa)

    # PRE-FETCH: Get subjects configured for each student's grade category
    target_students = students
    ranking_students = students
    students = list(students)
    # Login-update blueprint: mint a public-verification token per learner so
    # every assessment report carries a scannable QR + lookup link.
    from .views_loginupdate import mint_verify_token
    _verify_urls = {}
    for _s in students:
        _tok = mint_verify_token(
            school, 'assessment-report', f'{_s.pk}',
            f'{_s.first_name} {_s.last_name} — {assessment_names}')
        _verify_urls[_s.pk] = request.build_absolute_uri(_tok.verify_path())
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
    class_teacher_map = {}
    grade_teacher_map = {}
    for ct in class_teachers:
        if ct.assigned_stream_id:
            class_teacher_map[ct.assigned_stream_id] = ct
        elif ct.assigned_grade_id:
            grade_teacher_map[ct.assigned_grade_id] = ct

    for student in students:
        # Drawing Header
        y = height - 0.5 * inch
        if branding and branding.logo:
            try: c.drawImage(branding.logo.path, 0.75 * inch, y - 0.7 * inch, width=0.9 * inch, preserveAspectRatio=True, mask='auto')
            except: pass
            y -= 0.8 * inch  # Add spacing after logo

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
            except:
                pass

        c.setFillColor(SLATE_900)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(1 * inch, y - 0.25 * inch, f"NAME: {student.first_name} {student.last_name}".upper())
        c.drawString(4.5 * inch, y - 0.25 * inch, f"ADM NO: {student.admission_number}")
        c.drawString(1 * inch, y - 0.5 * inch, f"GENDER: {student.get_gender_display() or 'N/A'}".upper())
        c.drawString(3 * inch, y - 0.5 * inch, f"GRADE: {student.grade.name if student.grade else 'N/A'}".upper())
        c.drawString(4.5 * inch, y - 0.5 * inch, f"STREAM: {student.stream.name if student.stream else 'N/A'}".upper())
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
        # Grade-level assignments (stream=None) apply to stream-less students of that grade
        for _ass in assignments_lookup.get(None, []):
            if _ass.grade_id == student.grade_id:
                stream_assignments.setdefault(_ass.subject_id, _ass)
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

        # Merge same-named duplicate subjects into one row; keep all ids for mark lookup
        class ExtraAssignment:
            def __init__(self, subject):
                self.subject = subject
                self.teacher = None
        assigned_subjects = []
        seen_names = {}
        for subject_id in ordered_subject_ids:
            subject = all_subjects_by_id.get(subject_id) or Subject.objects.filter(id=subject_id, school=school).first()
            if not subject:
                continue
            name_key = subject.name.strip().casefold()
            if name_key in seen_names:
                assigned_subjects[seen_names[name_key]].mark_ids.append(subject_id)
                continue
            assignment = stream_assignments.get(subject_id) or ExtraAssignment(subject)
            assignment.mark_ids = [subject_id]
            seen_names[name_key] = len(assigned_subjects)
            assigned_subjects.append(assignment)
        c.setFont("Helvetica", 9)
        total_score_acc = 0
        total_points_acc = 0
        subject_count = 0
        row_idx = 0
        marks_incomplete = False

        student_marks = marks_lookup.get(student.id, {})

        for assignment in assigned_subjects:
            sub = assignment.subject
            if _is_report_excluded(sub.name):
                continue
            # Alternating rows
            if row_idx % 2 == 1:
                c.setFillColor(SLATE_50)
                c.rect(0.75 * inch, y - 0.08 * inch, width - 1.5 * inch, 0.25 * inch, fill=1, stroke=0)
                c.setFillColor(SLATE_900)

            weighted_score = Decimal('0')
            has_marks = False
            for aid, weight in weights.items():
                mark_score = None
                for mid in getattr(assignment, 'mark_ids', [sub.id]):
                    v = student_marks.get(mid, {}).get(aid)
                    if v is not None:
                        mark_score = v
                        break
                if mark_score is not None:
                    weighted_score += (Decimal(str(mark_score)) * Decimal(str(weight / 100.0)))
                    has_marks = True

            teacher = f"{assignment.teacher.last_name[0]}. {assignment.teacher.first_name}" if assignment.teacher else "-"

            if has_marks:
                score_val = round(weighted_score, 1)
                total_score_acc += weighted_score
                total_points_acc += get_grade_points(score_val, system)
                subject_count += 1

                if system == 'CBC':
                    g_code, g_desc = get_cbc_grade(weighted_score)
                    grade_val, comment_val = g_code, g_desc
                else:
                    grade_val = get_844_grade(weighted_score)
                    comment_val = get_844_comment(grade_val)
            else:
                score_val, grade_val, comment_val = "-", "-", "-"
                marks_incomplete = True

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
                add_pdf_watermark_and_footer(c, school, student)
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
        avg_points = total_points_acc / subject_count if subject_count > 0 else 0
        c.drawString(1 * inch, y, f"AVG POINTS: {avg_points:.1f}")
        c.drawString(3 * inch, y, f"AVERAGE: {avg:.2f}%")
        
        m_grade = get_844_grade(avg) if system == '844' else get_cbc_grade(avg)[0]
        c.setFillColor(EMERALD)
        c.drawString(5 * inch, y, f"MEAN GRADE: {m_grade}")
        
        y -= 0.6 * inch

        # --- PERFORMANCE GRAPH (TRENDS) ---
        historical_marks = Mark.objects.filter(student=student, school=school).exclude(score=-1).values('assessment__name', 'assessment__created_at').annotate(avg_score=Avg(models.F('score') * 100 / models.F('max_score'))).order_by('assessment__academic_year', 'assessment__term', 'assessment__created_at', 'assessment__id')
        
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

        # --- GRADE 10 PATHWAY RECOMMENDATION (JSS learners) ---
        if not marks_incomplete and getattr(getattr(student, 'grade', None), 'learning_stage', None) == LearningStage.JUNIOR_SCHOOL:
            from .pathway_recommender import recommend_pathway
            pw_rec = recommend_pathway(
                school,
                Mark.objects.filter(student=student, school=school).select_related('subject')
            )
            if pw_rec:
                if y < 4.3 * inch:
                    add_pdf_watermark_and_footer(c, school, student)
                    c.showPage()
                    y = height - 1.5 * inch
                c.setFillColor(INDIGO)
                c.roundRect(0.75 * inch, y + 0.02 * inch, 2.9 * inch, 0.2 * inch, 4, fill=1, stroke=0)
                c.setFillColor(colors.white)
                c.setFont("Helvetica-Bold", 7)
                c.drawString(0.85 * inch, y + 0.07 * inch, "GRADE 10 PATHWAY RECOMMENDATION")

                y -= 0.18 * inch
                c.setFillColor(SLATE_900)
                c.setFont("Helvetica-Bold", 9)
                pw_line = pw_rec['pathway_name']
                if pw_rec.get('track'):
                    pw_line += f" — {pw_rec['track']}"
                c.drawString(0.78 * inch, y, pw_line)

                if pw_rec.get('combination'):
                    y -= 0.14 * inch
                    c.setFont("Helvetica", 7)
                    c.setFillColor(SLATE_500)
                    combo_txt = ", ".join(pw_rec['combination']['subjects'])
                    if pw_rec['combination'].get('code'):
                        combo_txt += f" ({pw_rec['combination']['code']})"
                    c.drawString(0.78 * inch, y, f"Suggested subjects: {combo_txt}")

                if pw_rec.get('reasons'):
                    y -= 0.13 * inch
                    c.setFont("Helvetica-Oblique", 6)
                    c.setFillColor(SLATE_500)
                    c.drawString(0.78 * inch, y, pw_rec['reasons'][0][:155])

                y -= 0.25 * inch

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
            add_pdf_watermark_and_footer(c, school, student)
            c.showPage()
            y = height - 1.5 * inch
            c.setFont("Helvetica", 9)

        # Remarks Sections
        class_teacher = class_teacher_map.get(student.stream_id) or grade_teacher_map.get(student.grade_id)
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
                except:
                    pass
            
            if not sig_drawn:
                c.setFont("Helvetica-Oblique", 7)
                c.setFillColor(SLATE_500)
                c.drawString(3 * inch, y - 0.1 * inch, "Signature: ...........................................")
            
            y -= 0.6 * inch
            
            # Safety check after each block
            if y < 1.5 * inch:
                add_pdf_watermark_and_footer(c, school, student)
                c.showPage()
                y = height - 1.5 * inch
                c.setFont("Helvetica", 9)

        # Stamp Placement (Offset to avoid text)
        if branding and branding.school_stamp:
            try:
                c.drawImage(branding.school_stamp.path, width - 2.5 * inch, y + 0.4 * inch, width=1.4 * inch, height=1.4 * inch, mask='auto', preserveAspectRatio=True)
            except: pass

        # Official Disclaimer Note
        c.setFont("Helvetica-BoldOblique", 7)
        c.setFillColor(SLATE_500)
        c.drawCentredString(width/2, 0.7 * inch, "This report has been issued without erasure, alteration and is only valid with official school stamp.")

        add_pdf_watermark_and_footer(c, school, student)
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
    include_ranking = request.GET.get('include_ranking', 'on') == 'on'
    ranking_mode = request.GET.get('ranking_mode', 'rank')
    if not include_ranking:
        ranking_mode = 'deviation'

    if not selected_assessment_ids:
        return HttpResponse("At least one Assessment ID required")

    branding = SchoolBranding.objects.filter(school=school).first()
    closing_date = request.GET.get('closing_date', '')
    opening_date = request.GET.get('opening_date', '')
    include_fee_balances = request.GET.get('include_fee_balances') == 'on'
    selected_fee_id = request.GET.get('outstanding_fee_id', 'all')
    
    # 1. Base Query for Students
    all_students = Student.objects.filter(school=school)
    teacher = getattr(request.user, 'teacher_profile', None)
    is_admin = request.user.role == User.Role.ADMIN
    is_class_teacher = teacher and teacher.is_class_teacher and teacher.assigned_grade_id
    if not is_admin and not is_class_teacher:
        return HttpResponseForbidden("Access Denied: Only administrators or class teachers can generate reports.")
    if not is_admin:
        if teacher.assigned_stream_id:
            all_students = all_students.filter(stream_id=teacher.assigned_stream_id)
        else:
            # Grade-level class teacher (grade has no streams)
            all_students = all_students.filter(grade_id=teacher.assigned_grade_id, stream__isnull=True)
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
    except Exception:
        # If target_students is already a list-like or cannot be iterated,
        # leave it as-is; subsequent code handles mock lists.
        pass

    denied = pdf_gate_students(request, target_students)
    if denied:
        return denied

    # Assessments targeted at specific grades must never be considered for
    # students outside those grades — for selected columns, weights, history
    # and the trend chart alike.
    target_grade_ids = set()
    if grade_id:
        try:
            target_grade_ids.add(int(grade_id))
        except (TypeError, ValueError):
            pass
    else:
        target_grade_ids = {getattr(s, 'grade_id', None) for s in target_students}
        target_grade_ids.discard(None)

    def _grade_relevant_q():
        if not target_grade_ids:
            return Q()
        return Q(applicable_grades__isnull=True) | Q(applicable_grades__in=target_grade_ids)

    if target_grade_ids:
        selected_assessment_ids = [
            str(aid) for aid in Assessment.objects.filter(
                school=school,
                id__in=[int(a) for a in selected_assessment_ids if a],
            ).filter(_grade_relevant_q()).values_list('id', flat=True)
        ]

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
    ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score', 'paper_scores')

    majority_modes = _majority_subject_assessment_modes(all_marks_raw)

    marks_lookup = {}
    student_subject_ids = {}
    for m in all_marks_raw:
        sid = m['student_id']
        sub_id = m['subject_id']
        aid = m['assessment_id']
        if majority_modes.get((sub_id, aid)) != _mark_mode(m['paper_scores']):
            continue
        if sid not in marks_lookup: marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]: marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id][aid] = normalize_score(m['score'], m['max_score'])
        if sub_id:
            if sid not in student_subject_ids:
                student_subject_ids[sid] = set()
            student_subject_ids[sid].add(sub_id)

    stream_ids = ranking_students.values_list('stream_id', flat=True).distinct()
    rank_grade_ids = ranking_students.values_list('grade_id', flat=True).distinct()
    all_assignments = SubjectAssignment.objects.filter(
        Q(stream_id__in=stream_ids) | Q(stream__isnull=True, grade_id__in=rank_grade_ids, school=school)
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
     .filter(_grade_relevant_q()).distinct()
     .order_by('-created_at', '-id')[:5])
    # Display oldest -> newest by when the assessment was added.
    _added_key = lambda a: (a.created_at or timezone.now(), a.id or 0)
    history_assessments.sort(key=_added_key)

    history_marks_lookup = {}
    history_subject_lookup = {}
    latest_previous_score = {}
    if history_assessments:
        history_marks = Mark.objects.filter(
            student__in=target_students,
            assessment__in=history_assessments
        ).values('student_id', 'assessment_id', 'score', 'max_score')
        for hm in history_marks:
            sid = hm['student_id']
            aid = hm['assessment_id']
            history_marks_lookup.setdefault(sid, {}).setdefault(aid, []).append(
                normalize_score(hm['score'], hm['max_score'])
            )

        # Per-subject previous scores for the deviation column and score sub-columns
        history_subject_marks = Mark.objects.filter(
            student__in=target_students,
            subject__in=list(all_subjects_by_id.keys()),
            assessment__in=history_assessments
        ).values('student_id', 'subject_id', 'assessment_id', 'score', 'max_score')
        for hm in history_subject_marks:
            sid = hm['student_id']
            sub_id = hm['subject_id']
            aid = hm['assessment_id']
            norm_score = normalize_score(hm['score'], hm['max_score'])
            history_subject_lookup.setdefault(sid, {}).setdefault(sub_id, {})[aid] = norm_score

        history_assessment_ids = [ha.id for ha in history_assessments]
        assessment_recency = {aid: i for i, aid in enumerate(history_assessment_ids)}
        for sid, sub_dict in history_subject_lookup.items():
            for sub_id, aid_scores in sub_dict.items():
                if aid_scores:
                    latest_aid = max(aid_scores, key=lambda aid: assessment_recency.get(aid, -1))
                    latest_previous_score[(sid, sub_id)] = aid_scores[latest_aid]

    # 4b. Score sub-columns: every selected assessment gets a column, and the
    # most recent history assessments fill the remaining slots (3 minimum).
    # Reprinting an old assessment still shows its own column.
    selected_assessments = list(Assessment.objects.filter(
        school=school, id__in=selected_assessment_ints
    ).filter(_grade_relevant_q()).distinct())
    selected_assessments.sort(key=_added_key)
    history_count = max(0, 3 - len(selected_assessments))
    column_assessments = history_assessments[-history_count:] + selected_assessments
    column_assessments.sort(key=_added_key)
    score_assessments = [
        {'id': a.id, 'name': a.name, 'short_name': short_assessment_name(a.name)}
        for a in column_assessments
    ]

    # 5. Pre-calculate Subject Rankings and Averages for the Grade/School
    # subject_ranks[subject_id][student_id] = rank
    # subject_averages[subject_id] = average score across all ranked students
    subject_ranks = {}
    subject_averages = {}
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

        # Compute average for deviation column
        if student_scores:
            avg_score = sum(item['score'] for item in student_scores) / len(student_scores)
            subject_averages[sub.id] = round(float(avg_score), 1)
        else:
            subject_averages[sub.id] = None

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
    remarks_844 = REMARKS_844
    remarks_cbc = REMARKS_CBC
    swahili_remarks = SWAHILI_REMARKS

    # Pre-calculate class teacher map to avoid N+1
    class_teachers = TeacherProfile.objects.filter(is_class_teacher=True, school=school).select_related('assigned_stream')
    class_teacher_map = {}
    grade_teacher_map = {}
    for ct in class_teachers:
        if ct.assigned_stream_id:
            class_teacher_map[ct.assigned_stream_id] = ct
        elif ct.assigned_grade_id:
            grade_teacher_map[ct.assigned_grade_id] = ct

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

    # Grade 10 pathway recommendations for JSS students in this batch.
    jss_recommendations = {}
    jss_student_ids = [
        s.id for s in target_students
        if getattr(getattr(s, 'grade', None), 'learning_stage', None) == LearningStage.JUNIOR_SCHOOL
        and getattr(s, 'id', None)
    ]
    if jss_student_ids:
        from .pathway_recommender import recommend_from_averages, _norm as _pw_norm
        jss_buckets = {}
        for row in Mark.objects.filter(
            school=school, student_id__in=jss_student_ids, score__gte=0
        ).values('student_id', 'subject__name', 'score', 'max_score'):
            subj_name = row['subject__name']
            if not subj_name or not row['max_score']:
                continue
            key = _pw_norm(subj_name)
            bucket = jss_buckets.setdefault(row['student_id'], {}).setdefault(
                key, {'name': subj_name, 'sum': 0.0, 'count': 0}
            )
            bucket['sum'] += float(row['score']) / row['max_score'] * 100
            bucket['count'] += 1
        for sid, subjects_map in jss_buckets.items():
            avgs = {
                k: {'name': v['name'], 'avg': v['sum'] / v['count']}
                for k, v in subjects_map.items()
            }
            rec = recommend_from_averages(school, avgs)
            if rec:
                jss_recommendations[sid] = rec

    for student in target_students:
        student_pathway = getattr(student, 'pathway', None)
        
        # Check if student has an activated parent account
        has_activated_parent = ParentStudentLink.objects.filter(
            student=student,
            is_verified=True
        ).exists()
        
        # Get activation code if no parent has activated yet
        parent_code = None
        if not has_activated_parent and not is_sample:
            parent_code = ParentAccessCode.get_or_create_active(student).code
        
        report = {
            'student': student, 'marks': [], 'total_score': 0, 'total_points': 0, 'subject_count': 0,
            'grade_rank': grade_ranks.get(student.id, "-"),
            'stream_rank': stream_final_ranks.get(student.stream_id, {}).get(student.id, "-"),
            'closing_date': closing_date,
            'opening_date': opening_date,
            'pathway': student_pathway,
            'include_fee_balances': include_fee_balances,
            'fee_balance': fee_balance_lookup.get(student.id, Decimal('0')),
            'fee_balance_label': selected_fee_label,
            'has_activated_parent': has_activated_parent,
            'parent_code': parent_code,
            'marks_incomplete': False,
            'school_code': school.code if school else '',
            'pathway_recommendation': jss_recommendations.get(student.id),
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
        # Grade-level assignments (stream=None) apply to stream-less students of that grade
        for _ass in assignments_lookup.get(None, []):
            if _ass.grade_id == student.grade_id:
                stream_assignments.setdefault(_ass.subject_id, _ass)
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

        # Merge same-named duplicate subjects into one row; keep all ids for mark lookup
        class ExtraAssignment:
            def __init__(self, subject):
                self.subject = subject
                self.teacher = None
        assigned_subjects = []
        seen_names = {}
        for subject_id in ordered_subject_ids:
            subject = all_subjects_by_id.get(subject_id)
            if not subject:
                continue
            name_key = subject.name.strip().casefold()
            if name_key in seen_names:
                assigned_subjects[seen_names[name_key]].mark_ids.append(subject_id)
                continue
            assignment = stream_assignments.get(subject_id) or ExtraAssignment(subject)
            assignment.mark_ids = [subject_id]
            seen_names[name_key] = len(assigned_subjects)
            assigned_subjects.append(assignment)
        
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
            if _is_report_excluded(sub.name):
                continue
            mark_ids = getattr(ass, 'mark_ids', [sub.id])

            def _mark_for(source, aid):
                for mid in mark_ids:
                    v = source.get(mid, {}).get(aid)
                    if v is not None:
                        return v
                return None

            weighted_score = Decimal('0')
            has_marks = False
            is_cancelled = False

            student_marks_here = marks_lookup.get(student.id, {})
            for aid, weight in weights.items():
                score = _mark_for(student_marks_here, aid)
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
            
            rank_val = next(
                (subject_ranks[mid][student.id] for mid in mark_ids
                 if student.id in subject_ranks.get(mid, {})), "-")
            deviation = "-"

            if is_cancelled:
                score_display, grade_val, comment_val = "Y", "Y", "Mark Cancelled"
                report['marks_incomplete'] = True
            elif has_marks:
                score_val = round(weighted_score, 1)
                report['total_score'] += weighted_score
                report['total_points'] += get_grade_points(score_val, system)
                report['subject_count'] += 1
                score_display = str(score_val)

                # Deviation from the most recent previous assessment for this
                # subject, expressed in grading-scale points (EE1=8 … BE2=1).
                prev_score = next(
                    (latest_previous_score[(student.id, mid)] for mid in mark_ids
                     if (student.id, mid) in latest_previous_score), None)
                if prev_score is not None:
                    dev = get_grade_points(score_val, system) - get_grade_points(prev_score, system)
                    deviation = f"{dev:+d}"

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
                score_display, grade_val, comment_val = "X", "X", "Awaiting Marks"
                report['marks_incomplete'] = True

            # Collect the 3 most recent per-assessment scores for this subject
            assessment_scores = []
            for a in score_assessments:
                if a['id'] in weights:
                    raw = _mark_for(student_marks_here, a['id'])
                else:
                    raw = _mark_for(history_subject_lookup.get(student.id, {}), a['id'])
                if raw is None:
                    assessment_scores.append(None)
                elif raw == -1:
                    assessment_scores.append(-1)
                else:
                    assessment_scores.append(round(float(raw), 1))

            if any(s is None for s, a in zip(assessment_scores, score_assessments) if a['id'] in weights):
                report['marks_incomplete'] = True

            report['marks'].append({
                'subject': sub, 'score': score_display, 'grade': grade_val,
                'comment': comment_val, 'teacher': ass.teacher, 'rank': rank_val,
                'deviation': deviation, 'assessment_scores': assessment_scores
            })

        if report['marks_incomplete']:
            report['pathway_recommendation'] = None

        avg = report['total_score'] / report['subject_count'] if report['subject_count'] > 0 else 0
        report['avg'] = avg
        report['avg_points'] = (
            report['total_points'] / report['subject_count']
            if report['subject_count'] > 0 else 0
        )
        # Points shown as "points + grade" e.g. "8 EE1" (CBC) or "12 A" (8-4-4)
        pts_map = GRADE_POINTS_844 if system == '844' else GRADE_POINTS_CBC
        inv_pts = {v: k for k, v in pts_map.items()}
        pts_int = int(float(report['avg_points']) + 0.5)
        report['avg_points_display'] = f"{pts_int} {inv_pts.get(pts_int, '')}".strip()

        report['trend_stats'] = []
        if history_assessments:
            for assessment in sorted(history_assessments, key=_added_key):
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

        # Map each point to x/y percentages for the line chart (0-100 box).
        # x is inset 4%..96% so first/last labels don't clip at the edges;
        # y maps 0..100 -> 96%..6% so dots stay inside the axis box.
        n_stats = len(report['trend_stats'])
        for i, item in enumerate(report['trend_stats']):
            item['x'] = round(4 + (92 * i / (n_stats - 1)) if n_stats > 1 else 50, 2)
            clamped = min(max(float(item['value']), 0), 100)
            item['y'] = round(96 - clamped * 0.9, 2)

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
            
        report['class_teacher'] = class_teacher_map.get(student.stream_id) or grade_teacher_map.get(getattr(student, 'grade_id', None))
        reports_data.append(report)

    trend_axis_ticks = [
        {'label': t, 'y': round(96 - t * 0.9, 2)} for t in (100, 80, 60, 40, 20, 0)
    ]

    return render(request, 'portal/reports/report_card_print.html', {
        'reports': reports_data, 'school': school, 'branding': branding,
        'assessment_names': assessment_names, 'system': system,
        'trend_axis_ticks': trend_axis_ticks,
        'is_paid_account': school.is_paid if school else False,
        'include_ranking': include_ranking,
        'ranking_mode': ranking_mode,
        'score_assessments': score_assessments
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

        # The broadsheet page is retired — the raw marks report covers it.
        # JSON consumers (raw marks table, scoresheet download, mobile API)
        # still hit this view with ?format=json and are unaffected.
        if not is_json:
            url = reverse('portal:raw_marks')
            query = request.GET.urlencode()
            return redirect(f'{url}?{query}' if query else url)

        grades = GradeDefinition.objects.filter(school=school)
        assessments = Assessment.objects.filter(school=school).prefetch_related('applicable_grades').distinct().order_by('-created_at')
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

        def _compulsory_subject_ids(pathway_name=None):
            """Return IDs for the compulsory subjects for a given pathway."""
            compulsory_names = ['English', 'Community Service Learning (CSL)']
            if pathway_name == 'STEM':
                compulsory_names.append('Core Mathematics')
            else:
                compulsory_names.append('Essential Mathematics')

            kiswahili = Subject.objects.filter(
                Q(name__icontains='Kiswahili') | Q(name__icontains='Kenyan Sign Language'),
                school=school
            ).first()
            if kiswahili:
                compulsory_names.append(kiswahili.name)
            else:
                compulsory_names.extend(['Kiswahili', 'Kiswahili / Kenyan Sign Language (KSL)'])

            return list(Subject.objects.filter(
                name__in=compulsory_names,
                school=school
            ).values_list('id', flat=True))

        def _subject_ids_for_grade(grade, pathway=None):
            """Return the set of relevant subject IDs for a grade/pathway."""
            # Priority 1: explicit per-grade subject selection
            if grade.available_subjects.exists():
                return set(grade.available_subjects.values_list('id', flat=True))

            # Priority 2: senior/pathway grades
            if grade.requires_pathway:
                ids = set()
                if pathway:
                    for track in pathway.tracks.all():
                        if track.available_subjects:
                            ids.update(int(s) for s in track.available_subjects if str(s).isdigit())
                    ids.update(_compulsory_subject_ids(pathway.name))
                else:
                    for p in enabled_pathway_queryset:
                        for track in p.tracks.all():
                            if track.available_subjects:
                                ids.update(int(s) for s in track.available_subjects if str(s).isdigit())
                        ids.update(_compulsory_subject_ids(p.name))
                if ids:
                    return ids

            # Priority 3: grade category
            if grade.category:
                return set(Subject.objects.filter(
                    grade_categories=grade.category, school=school
                ).values_list('id', flat=True))

            # Fallback: learning stage
            return set(Subject.objects.filter(
                learning_stage=grade.learning_stage, school=school
            ).values_list('id', flat=True))

        def _subjects_for_grade(grade, pathway=None):
            ids = _subject_ids_for_grade(grade, pathway)
            if not ids:
                return Subject.objects.none()
            return _dedupe_subject_list([s for s in Subject.objects.filter(id__in=ids, school=school).exclude(name__icontains="test").exclude(name__in=REPORT_EXCLUDED_SUBJECTS).distinct() if not _is_report_excluded(s.name)])
        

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
                'assessments': [{'id': a.id, 'name': a.name, 'type': a.type,
                                 'grade_ids': [g.id for g in a.applicable_grades.all()]} for a in assessments],  # already distinct now
                'streams': [{'id': s.id, 'name': s.name} for s in available_streams],
                'pathways': serialize_unique_pathways(available_pathways)
            })

        data = []
        subjects = []
        pathway = None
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

            # Determine subjects list: use the relevant subjects configured for this grade/pathway
            if grade.requires_pathway and pathway_id and pathway_id != 'all' and pathway:
                subjects = _subjects_for_grade(grade, pathway)
            else:
                subjects = _subjects_for_grade(grade, None)

            # Expand the mark fetch to duplicate same-named subject rows, then fold
            # them into the displayed (canonical) subject id
            _bs_groups = _subject_name_groups(school)
            _display_id_for = {}
            for _s in subjects:
                for _i in _bs_groups.get(_s.name.strip().casefold(), [_s.id]):
                    _display_id_for[_i] = _s.id

            # PRE-FETCH: Bulk fetch all relevant marks for this assessment and these students
            all_marks = Mark.objects.filter(
                student__in=students,
                assessment=assessment,
                subject_id__in=list(_display_id_for.keys())
            ).values('student_id', 'subject_id', 'score', 'max_score', 'paper_scores')

            majority_modes = _majority_subject_assessment_modes(all_marks)

            # Structure marks for O(1) lookup: {student_id: {subject_id: normalized_score}}
            marks_lookup = {}
            raw_marks_lookup = {}
            for m in all_marks:
                sid, sub_id = m['student_id'], m['subject_id']
                mode = _mark_mode(m['paper_scores'])
                if majority_modes.get((sub_id, m.get('assessment_id'))) != mode:
                    continue
                if sid not in marks_lookup: marks_lookup[sid] = {}
                if sid not in raw_marks_lookup: raw_marks_lookup[sid] = {}
                marks_lookup[sid][_display_id_for.get(sub_id, sub_id)] = normalize_score(m['score'], m['max_score'])
                raw_marks_lookup[sid][_display_id_for.get(sub_id, sub_id)] = m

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

                    # Use configured relevant subjects for this pathway
                    p_subjects = _subjects_for_grade(grade, p)

                    # Fetch marks across duplicate same-named subject rows, folded
                    # into the displayed subject id
                    _p_display_id_for = {}
                    for _s in p_subjects:
                        for _i in _bs_groups.get(_s.name.strip().casefold(), [_s.id]):
                            _p_display_id_for[_i] = _s.id
                    p_marks = Mark.objects.filter(student__in=p_students, assessment=assessment, subject_id__in=list(_p_display_id_for.keys())).values('student_id', 'subject_id', 'score', 'max_score')
                    p_marks_lookup = {}
                    for m in p_marks:
                        sid, sub_id = m['student_id'], m['subject_id']
                        if sid not in p_marks_lookup: p_marks_lookup[sid] = {}
                        p_marks_lookup[sid][_p_display_id_for.get(sub_id, sub_id)] = normalize_score(m['score'], m['max_score'])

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
            is_scoresheet = request.GET.get('type') == 'scoresheet'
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

            # Get subject teachers for the subjects
            subject_teachers = {}
            for subject in subjects:
                teacher_name = None
                if stream_id:
                    try:
                        stream_grade_id = StreamDefinition.objects.filter(id=stream_id, school=school).values_list('grade_id', flat=True).first()
                        assignment = SubjectAssignment.objects.filter(
                            school=school,
                            subject=subject,
                        ).filter(
                            Q(stream_id=stream_id) | Q(stream__isnull=True, grade_id=stream_grade_id)
                        ).select_related('teacher').first()
                        if assignment and assignment.teacher:
                            teacher_name = f"{assignment.teacher.first_name} {assignment.teacher.last_name}"
                    except:
                        pass
                elif grade_id:
                    try:
                        assignment = SubjectAssignment.objects.filter(
                            school=school,
                            subject=subject,
                            grade_id=grade_id
                        ).select_related('teacher').first()
                        if assignment and assignment.teacher:
                            teacher_name = f"{assignment.teacher.first_name} {assignment.teacher.last_name}"
                    except:
                        pass
                subject_teachers[subject.name] = teacher_name

            # Build per-subject paper configuration for multi-paper scoresheets
            asm_lookup = {
                a.subject_id: a
                for a in AssessmentSubjectMaxScore.objects.filter(
                    school=school, assessment=assessment, subject__in=subjects
                )
            }
            subject_meta = []
            for sub in subjects:
                ams = asm_lookup.get(sub.id)
                is_multi = (ams and ams.entry_mode == 'multi' and ams.papers_config)
                papers = [{'code': p['paper_code'], 'name': p['paper_name']} for p in ams.papers_config] if is_multi else []
                subject_meta.append({
                    'name': sub.name,
                    'is_multi_paper': is_multi,
                    'papers': papers,
                })

            json_data = {
                'school_name': branding.report_card_name if branding and branding.report_card_name else school.name,
                'logo_url': logo_url,
                'school_motto': school.motto if school.motto else None,
                'school_address': school.address if school.address else None,
                'school_phone': school.phone if school.phone else None,
                'grade_name': selected_grade_name,
                'stream_name': selected_stream_name,
                'pathway_name': selected_pathway_name,
                'assessment_name': selected_assessment_name,
                'subjects': subject_meta if is_scoresheet else [sub.name for sub in subjects],
                'subject_teachers': subject_teachers,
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
                if is_scoresheet:
                    for idx, sub in enumerate(subjects):
                        meta = subject_meta[idx]
                        mark = row['marks'][idx]
                        mark_obj = {'display': '-', 'raw_score': '-', 'max_score': 100, 'paper_scores': {}}
                        m = raw_marks_lookup.get(row['student'].id, {}).get(sub.id)
                        if mark == "-" or mark is None:
                            display_marks.append(mark_obj)
                            continue
                        try:
                            mark_val = Decimal(str(mark))
                            score_int = int(round(mark_val))
                            if cbc_system:
                                subject_grade = get_cbc_grade(score_int)[0]
                            else:
                                subject_grade = get_844_grade(score_int)
                            mark_obj['display'] = f"{score_int} {subject_grade}"
                            mark_obj['raw_score'] = float(m['score'])
                            mark_obj['max_score'] = m['max_score']
                            if meta['is_multi_paper'] and m and m.get('paper_scores'):
                                mark_obj['paper_scores'] = m['paper_scores']
                        except (InvalidOperation, ValueError, TypeError):
                            mark_obj['display'] = str(mark)
                        display_marks.append(mark_obj)
                else:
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
            'school': school,
            'is_paid_account': school.is_paid if school else False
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
    paginate_by = 10

    def get_queryset(self):
        return BlogPost.objects.filter(status=BlogPost.Status.PUBLISHED)\
            .select_related('category')\
            .order_by('-created_at')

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

        # Lead story + index split — lead treatment only on the first page.
        posts = context['posts']
        first_page = not context['is_paginated'] or context['page_obj'].number == 1
        context['lead_post'] = posts[0] if first_page and posts else None
        context['index_posts'] = posts[1:] if first_page else posts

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
        context['categories'] = BlogCategory.objects.annotate(
            published_count=Count('posts', filter=Q(posts__status=BlogPost.Status.PUBLISHED))
        ).filter(published_count__gt=0)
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
            'portal:support', 'portal:contact', 'portal:terms', 'portal:privacy',
            'portal:pricing', 'portal:upgrade',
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


# ----------------------------------------------------------------------
# 13. Support Staff Management Views
# ----------------------------------------------------------------------

@login_required
def support_staff_home(request):
    """
    Dashboard for support staff - Shows their specific school's data
    """
    if request.user.role != User.Role.SUPPORT_STAFF:
        messages.error(request, "Access Denied: This page is for support staff only.")
        return redirect('portal:dashboard')
    
    school = request.user.school
    if not school:
        messages.error(request, "Access Denied: Your account is not linked to any school.")
        return redirect('portal:logout')
    
    # Get support staff profile
    try:
        support_staff_profile = SupportStaffProfile.objects.get(user=request.user, school=school)
    except SupportStaffProfile.DoesNotExist:
        messages.error(request, "Profile not found. Please contact administrator.")
        return redirect('portal:logout')

    # Staff with an operations role land on their dedicated dashboard
    if support_staff_profile.ops_role and not support_staff_profile.is_revoked:
        return redirect('staffops:dashboard')

    # Get announcements for this school
    announcements = Announcement.objects.filter(school=school, is_active=True).order_by('-created_at')
    
    # Get messages where user is recipient and not read
    unread_messages_count = StaffMessage.objects.filter(
        recipient=request.user,
        is_read=False
    ).count()
    
    active_announcements_count = announcements.count()
    
    context = {
        'school': school,
        'support_staff_profile': support_staff_profile,
        'announcements': announcements,
        'unread_messages_count': unread_messages_count,
        'active_announcements_count': active_announcements_count,
        'active': 'support_staff'
    }
    
    return render(request, 'portal/support_staff/staff_dashboard.html', context)


@login_required
def support_staff_dashboard(request):
    """
    RESTRICTED: Only administrators can access support staff management.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage support staff.")
        return redirect('portal:dashboard')

    school = request.user.school
    support_staff = SupportStaffProfile.objects.filter(school=school).select_related('user')
    announcements = Announcement.objects.filter(school=school, is_active=True).order_by('-created_at')
    
    # Get message counts
    sent_messages = StaffMessage.objects.filter(school=school, sender=request.user).count()
    received_messages = StaffMessage.objects.filter(school=school, recipient=request.user).count()
    unread_messages = StaffMessage.objects.filter(school=school, recipient=request.user, is_read=False).count()

    context = {
        'support_staff': support_staff,
        'announcements': announcements,
        'sent_messages_count': sent_messages,
        'received_messages_count': received_messages,
        'unread_messages_count': unread_messages,
        'active': 'support_staff',
    }
    return render(request, 'portal/support_staff/dashboard.html', context)


@login_required
def add_support_staff(request):
    """
    RESTRICTED: Only administrators can add support staff.
    Generates login credentials and shows them with copy functionality.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can add support staff.")
        return redirect('portal:support_staff_dashboard')

    school = request.user.school

    if request.method == 'POST':
        full_name = request.POST.get('full_name')
        role = request.POST.get('role')
        phone_number = request.POST.get('phone_number')
        ops_role = request.POST.get('ops_role', '')
        if ops_role not in OpsRole.values:
            ops_role = ''
        conflict = _ops_role_conflict(school, ops_role)
        if conflict:
            messages.error(request, conflict)
            return render(request, 'portal/support_staff/add_staff.html', {
                'ops_roles': OpsRole.choices, 'active': 'support_staff',
            })

        # Generate username and password
        username_base = full_name.lower().replace(' ', '.')
        base_username = f"{username_base}@{school.code.lower()}"
        
        # Handle username collisions
        unique_username = base_username
        counter = 1
        while User.objects.filter(username=unique_username).exists():
            unique_username = f"{username_base}{counter}@{school.code.lower()}"
            counter += 1

        # Generate random password
        password = ''.join(random.choices(string.ascii_letters + string.digits, k=10))

        # Create user
        user = User.objects.create_user(
            username=unique_username,
            password=password,
            role=User.Role.SUPPORT_STAFF,
            school=school
        )

        # Create support staff profile
        support_staff = SupportStaffProfile.objects.create(
            school=school,
            user=user,
            full_name=full_name,
            role=role,
            ops_role=ops_role,
            phone_number=phone_number
        )

        messages.success(request, f"Support staff '{full_name}' added successfully.")
        
        # Generate credential image for download
        credential_image = generate_credential_image(support_staff, unique_username, password)
        
        # Convert image to base64 for display and download
        import base64
        image_base64 = base64.b64encode(credential_image).decode()

        return render(request, 'portal/support_staff/add_success.html', {
            'support_staff': support_staff,
            'username': unique_username,
            'password': password,
            'credential_image': image_base64,
            'active': 'support_staff'
        })

    return render(request, 'portal/support_staff/add_staff.html', {
        'ops_roles': OpsRole.choices, 'active': 'support_staff',
    })


@login_required
def list_support_staff(request):
    """
    RESTRICTED: Only administrators can view support staff list.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can view support staff.")
        return redirect('portal:dashboard')

    school = request.user.school
    support_staff = SupportStaffProfile.objects.filter(school=school).select_related('user').order_by('-created_at')

    return render(request, 'portal/support_staff/staff_list.html', {
        'support_staff': support_staff,
        'active': 'support_staff'
    })


@login_required
def delete_support_staff(request, pk):
    """
    RESTRICTED: Only administrators can delete support staff.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can delete support staff.")
        return redirect('portal:dashboard')

    staff = get_object_or_404(SupportStaffProfile, pk=pk, school=request.user.school)
    name = staff.full_name
    user = staff.user
    staff.delete()
    user.delete()
    log_activity(request, f"Deleted support staff {name}", category='DELETE')
    messages.success(request, f"Support staff '{name}' deleted successfully.")
    return redirect('portal:support_staff_list')


@login_required
def edit_support_staff(request, pk):
    """
    RESTRICTED: Only administrators can edit support staff.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can edit support staff.")
        return redirect('portal:dashboard')

    staff = get_object_or_404(SupportStaffProfile, pk=pk, school=request.user.school)

    if request.method == 'POST':
        full_name = request.POST.get('full_name')
        role = request.POST.get('role')
        phone_number = request.POST.get('phone_number')
        ops_role = request.POST.get('ops_role', '')

        staff.full_name = full_name
        staff.role = role
        staff.phone_number = phone_number
        if ops_role in OpsRole.values or ops_role == '':
            err = _ops_role_conflict(request.user.school, ops_role, exclude_pk=staff.pk)
            if err:
                messages.error(request, err)
                return render(request, 'portal/support_staff/edit_staff.html', {
                    'staff': staff, 'ops_roles': OpsRole.choices,
                    'active': 'support_staff',
                })
            if staff.ops_role != ops_role:
                log_activity(request, f"Changed ops role for {staff.full_name}: {staff.ops_role or '—'} → {ops_role or '—'}", category='UPDATE')
            staff.ops_role = ops_role
        staff.save()

        messages.success(request, f"Support staff '{full_name}' updated successfully.")
        return redirect('portal:support_staff_list')

    return render(request, 'portal/support_staff/edit_staff.html', {
        'staff': staff,
        'ops_roles': OpsRole.choices,
        'active': 'support_staff'
    })


def _ops_role_conflict(school, ops_role, exclude_pk=None):
    """Single-designated roles (e.g. Secretary) can only have one holder."""
    if ops_role not in OPS_SINGLE_ROLES:
        return None
    qs = SupportStaffProfile.objects.filter(
        school=school, ops_role=ops_role, revoked_at__isnull=True)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    holder = qs.first()
    if holder:
        return (f"{OpsRole(ops_role).label} is already assigned to "
                f"{holder.full_name}. Reassign it from their account first.")
    return None


@login_required
@require_POST
def toggle_support_staff_access(request, pk):
    """Revoke (or restore) a support staff member's system access."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage staff access.")
        return redirect('portal:dashboard')

    staff = get_object_or_404(SupportStaffProfile, pk=pk, school=request.user.school)
    if staff.is_revoked:
        staff.revoked_at = None
        staff.user.is_active = True
        staff.user.save(update_fields=['is_active'])
        staff.save(update_fields=['revoked_at'])
        log_activity(request, f"Restored access for support staff {staff.full_name}", category='UPDATE')
        messages.success(request, f"Access restored for {staff.full_name}.")
    else:
        staff.revoked_at = timezone.now()
        staff.user.is_active = False
        staff.user.save(update_fields=['is_active'])
        staff.save(update_fields=['revoked_at'])
        log_activity(request, f"Revoked access for support staff {staff.full_name}", category='UPDATE')
        messages.success(request, f"Access revoked for {staff.full_name}.")
    return redirect('portal:support_staff_list')


@login_required
def download_support_staff_template(request):
    """
    Download Excel template for bulk support staff upload.
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Support Staff Template"
    
    headers = ["Full Name", "Role", "Phone Number"]
    ws.append(headers)
    
    # Add example data
    ws.append(["John Doe", "Security", "+254 712 345 678"])
    ws.append(["Jane Smith", "Nurse", "+254 723 456 789"])
    ws.append(["Michael Johnson", "Accountant", "+254 734 567 890"])
    
    # Set column widths
    for i, width in enumerate([25, 20, 20], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    
    # Freeze header
    ws.freeze_panes = "A2"
    
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="support_staff_upload_template.xlsx"'
    return response


@login_required
def bulk_upload_support_staff(request):
    """
    RESTRICTED: Only administrators can perform bulk support staff uploads.
    Supports XLSX, XLS, CSV, and JSON formats.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can perform bulk uploads.")
        return redirect('portal:support_staff_dashboard')

    school = request.user.school

    if request.method == 'POST':
        if 'confirm_save' in request.POST:
            # Process confirmed bulk upload
            full_names = request.POST.getlist('full_name')
            roles = request.POST.getlist('role')
            phone_numbers = request.POST.getlist('phone_number')
            
            created_staff = []
            failed_rows = []
            
            for i in range(len(full_names)):
                if not full_names[i] or not roles[i] or not phone_numbers[i]:
                    failed_rows.append(f"Row {i+1}: Missing required fields.")
                    continue
                
                try:
                    # Generate username and password
                    username_base = full_names[i].lower().replace(' ', '.')
                    base_username = f"{username_base}@{school.code.lower()}"
                    
                    # Handle username collisions
                    unique_username = base_username
                    counter = 1
                    while User.objects.filter(username=unique_username).exists():
                        unique_username = f"{username_base}{counter}@{school.code.lower()}"
                        counter += 1
                    
                    # Generate random password
                    password = ''.join(random.choices(string.ascii_letters + string.digits, k=10))
                    
                    # Create user
                    user = User.objects.create_user(
                        username=unique_username,
                        password=password,
                        role=User.Role.SUPPORT_STAFF,
                        school=school
                    )
                    
                    # Create support staff profile
                    support_staff = SupportStaffProfile.objects.create(
                        school=school,
                        user=user,
                        full_name=full_names[i],
                        role=roles[i],
                        phone_number=phone_numbers[i]
                    )
                    
                    created_staff.append({
                        'staff': support_staff,
                        'username': unique_username,
                        'password': password
                    })
                except Exception as e:
                    failed_rows.append(f"Row {i+1} ({full_names[i]}): {str(e)}")
            
            if created_staff:
                messages.success(request, f"Successfully uploaded {len(created_staff)} support staff members.")
            
            if failed_rows:
                for error in failed_rows[:10]:
                    messages.error(request, error)
                if len(failed_rows) > 10:
                    messages.error(request, f"...and {len(failed_rows) - 10} more errors.")
            
            # Render success page with credentials download
            return render(request, 'portal/support_staff/bulk_upload_success.html', {
                'created_staff': created_staff,
                'active': 'support_staff'
            })
        
        # Handle file upload or paste data
        excel_file = request.FILES.get('file')
        paste_data = request.POST.get('paste_data', '').strip()
        
        if not paste_data and not excel_file:
            messages.error(request, "Please upload a file or paste CSV/JSON text.")
            return redirect('portal:bulk_upload_support_staff')
        
        try:
            raw_data = []
            headers = []
            parsed_type = ""
            
            if paste_data:
                # Try JSON first, then fallback to CSV
                try:
                    parsed = json.loads(paste_data)
                    if not isinstance(parsed, list):
                        raise ValueError("JSON text must be a list of staff records.")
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
                            raw_data = raw_data[1:]  # Remove header
                            parsed_type = "csv"
                    except Exception as e:
                        messages.error(request, f"Error parsing CSV: {str(e)}")
                        return redirect('portal:bulk_upload_support_staff')
            else:
                # Handle file upload
                file_ext = excel_file.name.split('.')[-1].lower()
                
                if file_ext in ['xlsx', 'xls']:
                    try:
                        if file_ext == 'xls':
                            wb = xlrd.open_workbook(file_contents=excel_file.read())
                            sheet = wb.sheet_by_index(0)
                            headers = [sheet.cell_value(0, col).strip().lower() for col in range(sheet.ncols)]
                            raw_data = []
                            for row_idx in range(1, sheet.nrows):
                                row = [str(sheet.cell_value(row_idx, col)).strip() for col in range(sheet.ncols)]
                                if any(cell for cell in row):
                                    raw_data.append(row)
                            parsed_type = "xls"
                        else:
                            wb = openpyxl.load_workbook(excel_file)
                            ws = wb.active
                            headers = [str(cell.value).strip().lower() if cell.value else "" for cell in ws[1]]
                            raw_data = []
                            for row in ws.iter_rows(min_row=2, values_only=True):
                                row = [str(cell).strip() if cell else "" for cell in row]
                                if any(cell for cell in row):
                                    raw_data.append(row)
                            parsed_type = "xlsx"
                    except Exception as e:
                        messages.error(request, f"Error reading Excel file: {str(e)}")
                        return redirect('portal:bulk_upload_support_staff')
                elif file_ext == 'csv':
                    try:
                        decoded_file = excel_file.read().decode('utf-8')
                        reader = csv.reader(io.StringIO(decoded_file))
                        for row in reader:
                            if any(cell.strip() for cell in row):
                                raw_data.append(row)
                        if raw_data:
                            headers = [str(h).strip().lower() if h else "" for h in raw_data[0]]
                            raw_data = raw_data[1:]
                            parsed_type = "csv"
                    except Exception as e:
                        messages.error(request, f"Error reading CSV file: {str(e)}")
                        return redirect('portal:bulk_upload_support_staff')
                elif file_ext == 'json':
                    try:
                        parsed = json.loads(excel_file.read().decode('utf-8'))
                        if not isinstance(parsed, list):
                            raise ValueError("JSON file must contain a list of staff records.")
                        raw_data = parsed
                        parsed_type = "json"
                    except Exception as e:
                        messages.error(request, f"Error reading JSON file: {str(e)}")
                        return redirect('portal:bulk_upload_support_staff')
                else:
                    messages.error(request, "Unsupported file format. Please use XLSX, XLS, CSV, or JSON.")
                    return redirect('portal:bulk_upload_support_staff')
            
            # Parse data based on type
            parsed_staff = []
            
            if parsed_type == "json":
                for record in raw_data:
                    parsed_staff.append({
                        'full_name': record.get('full_name', record.get('Full Name', '')),
                        'role': record.get('role', record.get('Role', '')),
                        'phone_number': record.get('phone_number', record.get('Phone Number', ''))
                    })
            else:
                # CSV/Excel - map headers to fields
                header_map = {}
                for idx, header in enumerate(headers):
                    if 'name' in header:
                        header_map['full_name'] = idx
                    elif 'role' in header:
                        header_map['role'] = idx
                    elif 'phone' in header:
                        header_map['phone_number'] = idx
                
                for row in raw_data:
                    parsed_staff.append({
                        'full_name': row[header_map.get('full_name', 0)] if len(row) > 0 else '',
                        'role': row[header_map.get('role', 1)] if len(row) > 1 else '',
                        'phone_number': row[header_map.get('phone_number', 2)] if len(row) > 2 else ''
                    })
            
            # Validate parsed data
            valid_staff = []
            validation_errors = []
            
            for idx, staff_data in enumerate(parsed_staff, 1):
                if not staff_data['full_name'] or not staff_data['role'] or not staff_data['phone_number']:
                    validation_errors.append(f"Row {idx}: Missing required fields (Full Name, Role, Phone Number)")
                    continue
                
                # Validate phone number format
                phone_pattern = re.match(r"^\+?[0-9 \-]{7,20}$", staff_data['phone_number'])
                if not phone_pattern:
                    validation_errors.append(f"Row {idx}: Invalid phone number format for '{staff_data['phone_number']}'")
                    continue
                
                valid_staff.append(staff_data)
            
            if validation_errors:
                for error in validation_errors[:10]:
                    messages.error(request, error)
                if len(validation_errors) > 10:
                    messages.error(request, f"...and {len(validation_errors) - 10} more validation errors.")
                if not valid_staff:
                    return redirect('portal:bulk_upload_support_staff')
            
            # Show confirmation page
            return render(request, 'portal/support_staff/bulk_upload_confirm.html', {
                'staff_data': valid_staff,
                'active': 'support_staff'
            })
            
        except Exception as e:
            messages.error(request, f"Error processing file: {str(e)}")
            return redirect('portal:bulk_upload_support_staff')
    
    return render(request, 'portal/support_staff/bulk_upload_form.html', {'active': 'support_staff'})


@login_required
def download_support_staff_list_excel(request):
    """Download support staff list as Excel file."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can download the staff list.")
        return redirect('portal:support_staff_dashboard')
    
    school = request.user.school
    support_staff = SupportStaffProfile.objects.filter(school=school).select_related('user')
    
    # Create workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Support Staff List"
    
    # Add headers
    headers = ['ID', 'Full Name', 'Role', 'Phone Number', 'Username', 'Date Added', 'Must Change Password']
    ws.append(headers)
    
    # Style the header row
    header_fill = openpyxl.styles.PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
    header_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
    
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")
    
    # Add staff data
    for staff in support_staff:
        row_data = [
            staff.id,
            staff.full_name,
            staff.role,
            staff.phone_number,
            staff.user.username,
            staff.created_at.strftime('%Y-%m-%d %H:%M:%S') if staff.created_at else '',
            'Yes' if staff.must_change_password else 'No'
        ]
        ws.append(row_data)
    
    # Auto-adjust column widths
    for column in ws.columns:
        max_length = 0
        column_letter = column[0].column_letter
        for cell in column:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column_letter].width = adjusted_width
    
    # Prepare response
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="support_staff_list_{school.name}_{timezone.now().date()}.xlsx"'
    
    # Save workbook to response
    wb.save(response)
    
    return response


@login_required
def manage_announcements(request):
    """
    RESTRICTED: Only administrators can manage announcements.
    """
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can manage announcements.")
        return redirect('portal:dashboard')

    school = request.user.school
    announcements = Announcement.objects.filter(school=school).order_by('-created_at')

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'create':
            title = request.POST.get('title')
            content = request.POST.get('content')
            priority = request.POST.get('priority', 'MEDIUM')
            
            Announcement.objects.create(
                school=school,
                title=title,
                content=content,
                created_by=request.user,
                priority=priority
            )
            messages.success(request, f"Announcement '{title}' created.")
            
        elif action == 'delete':
            announcement_id = request.POST.get('announcement_id')
            announcement = get_object_or_404(Announcement, id=announcement_id, school=school)
            title = announcement.title
            announcement.delete()
            messages.success(request, f"Announcement '{title}' deleted.")
            
        elif action == 'toggle_active':
            announcement_id = request.POST.get('announcement_id')
            announcement = get_object_or_404(Announcement, id=announcement_id, school=school)
            announcement.is_active = not announcement.is_active
            announcement.save()
            status = "activated" if announcement.is_active else "deactivated"
            messages.success(request, f"Announcement '{announcement.title}' {status}.")

        return redirect('portal:manage_announcements')

    return render(request, 'portal/support_staff/announcements.html', {
        'announcements': announcements,
        'active': 'support_staff'
    })


@login_required
def staff_messages(request):
    """
    RESTRICTED: Only administrators and support staff can access messages.
    """
    if request.user.role not in [User.Role.ADMIN, User.Role.SUPPORT_STAFF]:
        messages.error(request, "Access Denied: Only administrators and support staff can access messages.")
        return redirect('portal:dashboard')

    school = request.user.school
    admins = User.objects.filter(school=school, role=User.Role.ADMIN)
    
    if request.user.role == User.Role.ADMIN:
        # Admin sees all conversations with support staff
        conversations = StaffMessage.objects.filter(
            school=school
        ).select_related('sender', 'recipient', 'support_staff').order_by('-created_at')
        
        # Get unique support staff members for filtering
        staff_members = SupportStaffProfile.objects.filter(school=school)
    else:
        # Support staff sees only their conversations
        try:
            staff_profile = request.user.support_staff_profile
            conversations = StaffMessage.objects.filter(
                school=school,
                support_staff=staff_profile
            ).select_related('sender', 'recipient').order_by('-created_at')
            staff_members = [staff_profile]
        except SupportStaffProfile.DoesNotExist:
            conversations = StaffMessage.objects.none()
            staff_members = []

    # Mark messages as read
    if request.user.role == User.Role.SUPPORT_STAFF:
        StaffMessage.objects.filter(
            school=school,
            recipient=request.user,
            is_read=False
        ).update(is_read=True)

    return render(request, 'portal/support_staff/messages.html', {
        'conversations': conversations,
        'staff_members': staff_members,
        'admins': admins,
        'school': school,
        'active': 'messages' if request.user.role == User.Role.SUPPORT_STAFF else 'support_staff'
    })


@login_required
def send_staff_message(request):
    """
    RESTRICTED: Only administrators and support staff can send messages.
    """
    if request.user.role not in [User.Role.ADMIN, User.Role.SUPPORT_STAFF]:
        messages.error(request, "Access Denied: Only administrators and support staff can send messages.")
        return redirect('portal:dashboard')

    school = request.user.school

    if request.method == 'POST':
        recipient_id = request.POST.get('recipient_id')
        subject = request.POST.get('subject')
        content = request.POST.get('content')

        recipient = get_object_or_404(User, id=recipient_id, school=school)

        # Determine message type and support staff
        if request.user.role == User.Role.ADMIN:
            message_type = StaffMessage.MessageType.ADMIN_TO_STAFF
            try:
                support_staff = recipient.support_staff_profile
            except SupportStaffProfile.DoesNotExist:
                messages.error(request, "Recipient must be a support staff member.")
                return redirect('portal:staff_messages')
        else:
            message_type = StaffMessage.MessageType.STAFF_TO_ADMIN
            support_staff = request.user.support_staff_profile

        StaffMessage.objects.create(
            school=school,
            sender=request.user,
            recipient=recipient,
            support_staff=support_staff,
            message_type=message_type,
            subject=subject,
            content=content
        )

        messages.success(request, "Message sent successfully.")
        return redirect('portal:staff_messages')

    return redirect('portal:staff_messages')


def generate_credential_image(support_staff, username, password):
    """
    Generate a credential image with login details.
    """
    # Create image
    img_width = 600
    img_height = 400
    image = Image.new('RGB', (img_width, img_height), color='white')
    draw = ImageDraw.Draw(image)

    # Try to use a default font, fallback to basic if not available
    try:
        font_large = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
        font_medium = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
        font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 14)
    except:
        font_large = ImageFont.load_default()
        font_medium = ImageFont.load_default()
        font_small = ImageFont.load_default()

    # Draw header
    draw.rectangle([0, 0, img_width, 60], fill='#2c3e50')
    draw.text((20, 20), "Support Staff Login Credentials", fill='white', font=font_large)

    # Draw content
    y_position = 100
    line_height = 40

    draw.text((20, y_position), f"Name: {support_staff.full_name}", fill='black', font=font_medium)
    y_position += line_height

    draw.text((20, y_position), f"Role: {support_staff.role}", fill='black', font=font_medium)
    y_position += line_height

    draw.text((20, y_position), f"Phone: {support_staff.phone_number}", fill='black', font=font_medium)
    y_position += line_height * 1.5

    draw.text((20, y_position), "Login Details:", fill='#2c3e50', font=font_large)
    y_position += line_height

    draw.text((20, y_position), f"Username: {username}", fill='#e74c3c', font=font_medium)
    y_position += line_height

    draw.text((20, y_position), f"Password: {password}", fill='#e74c3c', font=font_medium)
    y_position += line_height * 1.5

    draw.text((20, y_position), "Please change your password after first login.", fill='#7f8c8d', font=font_small)

    # Save to bytes
    img_bytes = BytesIO()
    image.save(img_bytes, format='PNG')
    img_bytes.seek(0)

    return img_bytes.getvalue()


# ----------------------------------------------------------------------
# 21. Affiliate / Refer & Earn
# ----------------------------------------------------------------------
def _generate_referral_code(user):
    """Create a unique 8-character referral code for a user."""
    while True:
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
        if not User.objects.filter(referral_code=code).exists():
            return code


@login_required
def refer_and_earn(request):
    """
    The Refer & Earn dashboard. Admins see their link, balance, referred
    schools and a calculator. Non-admins are redirected.
    """
    user = request.user
    if user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only school administrators can access the referral program.")
        return redirect('portal:dashboard')

    if user.accepted_affiliate_terms and not user.referral_code:
        user.referral_code = _generate_referral_code(user)
        user.save(update_fields=['referral_code'])

    referral_link = None
    if user.referral_code:
        referral_link = request.build_absolute_uri(reverse('portal:landing')) + f"?ref={user.referral_code}"

    referrals = Referral.objects.filter(referrer=user).select_related('referred_school').order_by('-created_at')

    # Build WhatsApp payout link only if there is a balance
    from urllib.parse import quote
    balance = user.affiliate_balance
    if balance > 0 and user.payout_phone:
        payout_message = (
            f"Hello Mwalimu Ease, I am {user.get_full_name() or user.username} and I would like to withdraw "
            f"my affiliate balance of KES {balance:,.2f}. My referral code is {user.referral_code}, "
            f"my email is {user.email or 'not provided'}, and my payout phone is {user.payout_phone}."
        )
        whatsapp_link = f"https://wa.me/+254746677888?text={quote(payout_message)}"
    else:
        whatsapp_link = None

    context = {
        'active': 'refer_and_earn',
        'accepted': user.accepted_affiliate_terms,
        'payout_phone': user.payout_phone,
        'referral_code': user.referral_code,
        'referral_link': referral_link,
        'balance': balance,
        'whatsapp_link': whatsapp_link,
        'referrals': referrals,
    }
    return render(request, 'portal/refer_and_earn.html', context)


@login_required
@require_POST
def accept_affiliate_terms(request):
    """Mark the current admin as having accepted the affiliate terms and set payout phone."""
    user = request.user
    if user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    phone = request.POST.get('payout_phone', '').strip()
    phone_confirm = request.POST.get('payout_phone_confirm', '').strip()

    if not user.payout_phone:
        if not phone:
            messages.error(request, "Please enter a valid mobile number for payouts.")
            return redirect('portal:refer_and_earn')
        if phone != phone_confirm:
            messages.error(request, "The mobile numbers you entered do not match. Please try again.")
            return redirect('portal:refer_and_earn')
        try:
            from django.core.validators import RegexValidator
            RegexValidator(r"^\+?[0-9 \-]{7,20}$", message="Enter a valid phone number.")(phone)
        except Exception:
            messages.error(request, "Please enter a valid mobile number.")
            return redirect('portal:refer_and_earn')
        user.payout_phone = phone

    if not user.referral_code:
        user.referral_code = _generate_referral_code(user)
    user.accepted_affiliate_terms = True
    user.save(update_fields=['accepted_affiliate_terms', 'referral_code', 'payout_phone'])
    messages.success(request, "You're in! Your unique referral link is now active and payouts are locked to your number.")
    return redirect('portal:refer_and_earn')


@login_required
@require_POST
def record_referral_payment(request):
    """Admins record how much a referred school paid; 10% commission is credited."""
    user = request.user
    if user.role != User.Role.ADMIN:
        return redirect('portal:dashboard')

    referral_id = request.POST.get('referral_id')
    amount_raw = request.POST.get('amount_paid', '0')
    try:
        amount = Decimal(amount_raw)
    except Exception:
        messages.error(request, "Please enter a valid payment amount.")
        return redirect('portal:refer_and_earn')

    referral = get_object_or_404(Referral, pk=referral_id, referrer=user)
    referral.amount_paid = amount
    referral.has_paid = True
    referral.save()
    referral.credit_commission()

    messages.success(request, f"Payment recorded. KES {referral.commission_earned:,.2f} commission credited.")
    return redirect('portal:refer_and_earn')


def affiliate_terms_page(request):
    """Public affiliate terms and conditions page (SEO-friendly)."""
    return render(request, 'portal/public/affiliate_terms.html')


# ----------------------------------------------------------------------
# Transcripts
# ----------------------------------------------------------------------

@login_required
def transcripts_view(request):
    """Form for selecting transcript generation criteria."""
    school = request.user.school
    context = {
        'grades': GradeDefinition.objects.filter(school=school).order_by('name'),
        'streams': StreamDefinition.objects.filter(school=school).order_by('name'),
        'students': Student.objects.filter(school=school, is_alumni=False).order_by('first_name', 'last_name'),
        'years': sorted(
            set(AcademicTerm.objects.filter(school=school).values_list('year', flat=True)),
            reverse=True
        ) or [2026],
    }
    return render(request, 'portal/reports/transcripts_form.html', context)


# Shared remark banks (report card + transcript both pull comments from here)
REMARKS_844 = {
    'A': ["Exceptional results. A brilliant performance.", "Top-tier performance. Outstanding dedication.", "Superb academic prowess shown.", "Highly impressive work across all subjects.", "A stellar performance. Keep the flame burning."],
    'B': ["Very strong academic performance. Keep it up.", "Good grasp of concepts. Significant progress noted.", "Commendable results. Aim for the top.", "Consistent effort leading to solid marks.", "Vibrant academic potential being realized."],
    'C': ["Good performance, though there is room for growth.", "A steady effort. Aim for more consistency.", "Fairly good results. Push harder in weak areas.", "Satisfactory performance with potential for more.", "Decent work. Focus on improvement next term."],
    'D': ["Average performance. More effort is needed.", "Fair results. Consistent study is required.", "Strive for better grades through hard work.", "Potential is there, but application is lacking.", "Marginal improvement noted. More study required."],
    'E': ["Results are below expectations. Intensive revision is needed.", "Poor performance. Please seek academic guidance.", "Urgent intervention required. Academic focus is low.", "Struggling in core areas. Extra tuition recommended.", "Weak foundation. More time should be spent on studies."]
}
REMARKS_CBC = {
    'EE': ["Exceeding expectations in all learning areas.", "Displaying exceptional competency levels.", "An outstanding learner with creative insights.", "Consistently demonstrates advanced skills.", "Brilliant application of learned concepts."],
    'ME': ["Meeting expectations consistently. Well done.", "A solid understanding of core competencies.", "Good progress in most learning areas.", "Demonstrating required skills effectively.", "On the right track. Maintain the focus."],
    'AE': ["Approaching expectations. More practice is advised.", "Needs more support in specific learning areas.", "Working towards meeting the targets.", "Developing skills at a steady pace.", "Requires consistent guidance to excel."],
    'BE': ["Below expectations. Significant support is needed.", "Intensive remedial work is required.", "Lacking in basic competency levels.", "Parental support needed for academic growth.", "Struggling to meet basic expectations."]
}
SWAHILI_REMARKS = {
    'EE': "Ametimiza na kupita malengo ya somo hili vyema.", 'ME': "Anatimiza malengo ya somo hili vizuri.", 'AE': "Anakaribia kutimiza malengo. Bidii inahitajika.", 'BE': "Bado hajafikia malengo. Msaada zaidi unahitajika.",
    'A': "Matokeo bora sana. Endelea hivi hivi.", 'B': "Kazi nzuri. Una uwezo wa kufanya vyema zaidi.", 'C': "Jaribio zuri lakini unaweza kuboresha matokeo yako.", 'D': "Matokeo ya wastani. Tia bidii zaidi muhula ujao.", 'E': "Matokeo si ya kuridhisha. Rejelea kazi yako kwa makini."
}


def _normalize_score(score, max_score):
    """Normalize a score to a 0-100 percentage."""
    try:
        if max_score and max_score > 0:
            return (float(score) / float(max_score)) * 100
    except (ValueError, TypeError):
        pass
    return 0


def _term_grade_letter(score, system):
    if score is None:
        return '-'
    if system == '844':
        return get_844_grade(score) or '-'
    else:
        grade, _ = get_cbc_grade(score)
        return grade or '-'


def _subject_name(sub):
    return getattr(sub, 'name', str(sub))


def _transcript_verify(request, school, student, year):
    """Mint a VerifyToken + QR data-URI for this transcript page (blueprint:
    every official document carries a public link/QR check)."""
    from .views_loginupdate import mint_verify_token
    from .verifyqr import qr_data_uri
    tok = mint_verify_token(
        school, 'transcript', f'{student.pk}-{year}',
        f'{student.first_name} {student.last_name} — Transcript {year}')
    url = request.build_absolute_uri(tok.verify_path())
    return {'url': url, 'qr': qr_data_uri(url + '?m=qr')}


@login_required
def transcripts_html_view(request):
    """Generate branded transcripts for a grade / stream / student for a selected year."""
    school = request.user.school
    year = request.GET.get('year')
    grade_id = request.GET.get('grade_id')
    stream_id = request.GET.get('stream_id')
    student_id = request.GET.get('student_id')
    system = request.GET.get('system', 'CBC')

    if not year:
        return HttpResponse("Please select an academic year.", status=400)
    try:
        year = int(year)
    except ValueError:
        return HttpResponse("Invalid academic year.", status=400)

    if not grade_id and not stream_id and not student_id:
        return HttpResponse("Please select at least a grade, stream, or student.", status=400)

    # Filter students
    students = Student.objects.filter(school=school, is_alumni=False)
    if student_id:
        students = students.filter(id=student_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    if grade_id:
        students = students.filter(grade_id=grade_id)

    if not students.exists():
        return HttpResponse("No students found for the selected filters.", status=404)

    denied = pdf_gate_students(request, students)
    if denied:
        return denied

    terms = ['TERM_1', 'TERM_2', 'TERM_3']

    # Pick the 3 most recent assessments per term for this school year,
    # displayed oldest -> newest (order they were initiated). Assessments
    # scoped to specific grades only count when they cover the selected
    # students' grade(s) — otherwise unrelated columns appear on the
    # transcript (same rule as the report-card grade filter).
    student_grade_ids = set(students.values_list('grade_id', flat=True).distinct())
    student_grade_ids.discard(None)

    term_assessments = {}
    for term in terms:
        candidates = (
            Assessment.objects.filter(
                school=school, academic_year=year, term=term
            ).prefetch_related('applicable_grades').order_by('-created_at', '-id')
        )
        picked = []
        for a in candidates:
            applicable_ids = {g.id for g in a.applicable_grades.all()}
            if not applicable_ids or (applicable_ids & student_grade_ids):
                picked.append(a)
            if len(picked) == 3:
                break
        term_assessments[term] = picked
        term_assessments[term].reverse()

    all_assessment_ids = [
        a.id for term in terms for a in term_assessments[term]
    ]
    if not all_assessment_ids:
        return HttpResponse(f"No assessments found for {year}.", status=404)

    # All term names for the headers
    term_label_map = {term: f"Term {i+1}" for i, term in enumerate(terms)}

    # Subjects: union of grade subjects and any subjects that have marks
    grade_subjects = []
    grade_categories = set()
    for s in students:
        if getattr(s.grade, 'category', None):
            grade_categories.add(s.grade.category_id)
    if grade_categories:
        grade_subjects = Subject.objects.filter(
            school=school,
            grade_categories__id__in=grade_categories
        ).distinct()
    else:
        grade_subjects = Subject.objects.filter(school=school)

    # Subject lookup
    all_subject_ids = set(grade_subjects.values_list('id', flat=True))
    all_subject_ids.update(
        Mark.objects.filter(
            assessment_id__in=all_assessment_ids,
            student__in=students
        ).values_list('subject_id', flat=True)
    )
    all_subjects = {s.id: s for s in Subject.objects.filter(id__in=all_subject_ids).exclude(name__icontains='test').exclude(name__in=REPORT_EXCLUDED_SUBJECTS) if not _is_report_excluded(s.name)}

    # Fold duplicate same-named subject rows into a single canonical id
    _name_canon = {}
    _id_alias = {}
    for _sid, _sub in sorted(all_subjects.items(), key=lambda kv: kv[0]):
        _key = _sub.name.strip().casefold()
        if _key not in _name_canon:
            _name_canon[_key] = _sid
        _id_alias[_sid] = _name_canon[_key]

    # Fetch all relevant marks in one query
    all_student_ids = list(students.values_list('id', flat=True))
    marks_qs = Mark.objects.filter(
        student_id__in=all_student_ids,
        assessment_id__in=all_assessment_ids
    ).select_related('subject', 'assessment')

    if not marks_qs.exists():
        return HttpResponse("No marks found for the selected year and filters.", status=404)

    # Build lookup: student -> subject -> assessment_id -> score
    # (canonicalized so marks on duplicate same-named subjects fold together)
    marks_lookup = {}
    for m in marks_qs:
        sid = m.student_id
        sub_id = _id_alias.get(m.subject_id, m.subject_id)
        aid = m.assessment_id
        score = _normalize_score(m.score, m.max_score)
        if sid not in marks_lookup:
            marks_lookup[sid] = {}
        if sub_id not in marks_lookup[sid]:
            marks_lookup[sid][sub_id] = {}
        marks_lookup[sid][sub_id].setdefault(aid, score)

    # Branding and authorities
    branding = SchoolBranding.objects.filter(school=school).first()
    class_teachers = {}
    grade_class_teachers = {}
    for t in TeacherProfile.objects.filter(is_class_teacher=True, school=school):
        if t.assigned_stream_id:
            class_teachers[t.assigned_stream_id] = t
        elif t.assigned_grade_id:
            grade_class_teachers[t.assigned_grade_id] = t

    # Subject-teacher lookup per stream (or grade for stream-less schools),
    # keyed by canonical subject name — same source the report card uses.
    teacher_map = {}
    for a in SubjectAssignment.objects.filter(
            school=school).select_related('subject', 'teacher'):
        key = a.stream_id if a.stream_id else f'g{a.grade_id}'
        teacher_map.setdefault(key, {})[a.subject.name.strip().casefold()] = a.teacher

    def _points_display(mean, system):
        """Average points shown as "8 EE1" (CBC) or "12 A" (8-4-4)."""
        pts_map = GRADE_POINTS_844 if system == '844' else GRADE_POINTS_CBC
        inv_pts = {v: k for k, v in pts_map.items()}
        pts_int = int(float(get_grade_points(mean, system)) + 0.5)
        return f"{pts_int} {inv_pts.get(pts_int, '')}".strip()

    def _subject_comment(mean, system, subject_name, seed):
        if system == '844':
            rem_key = (get_844_grade(mean) or 'E')[0]
            choices = REMARKS_844.get(rem_key, ["Satisfactory"])
        else:
            cbc_key = (get_cbc_grade(mean)[0] or 'BE')[:2]
            choices = REMARKS_CBC.get(cbc_key, [get_cbc_grade(mean)[1]])
        if 'kiswahili' in subject_name.lower():
            if system == '844':
                return SWAHILI_REMARKS.get(rem_key, choices[0])
            return SWAHILI_REMARKS.get(cbc_key, choices[0])
        return choices[seed % len(choices)]

    # Table column width helpers for the template
    total_assessment_cols = sum(len(term_assessments[t]) for t in terms)
    if total_assessment_cols:
        subject_width = 22
        assessment_width = round(56 / total_assessment_cols, 2)
    else:
        subject_width = 100
        assessment_width = 0

    # Build reports
    reports = []
    for student in students.select_related('grade', 'stream'):
        # Determine system from grade if available
        student_system = system
        if student.grade and getattr(student.grade, 'system', None):
            student_system = student.grade.system

        # Collect ordered subject rows — one row per subject name (canonical id)
        ordered_subject_ids = [s.id for s in grade_subjects if s.id in all_subjects]
        for sub_id in all_subjects:
            if sub_id not in ordered_subject_ids:
                ordered_subject_ids.append(sub_id)
        ordered_subject_ids = [sid for sid in ordered_subject_ids if _id_alias.get(sid, sid) == sid]

        subject_rows = []
        term_totals = {term: {'count': 0, 'sum': 0.0} for term in terms}
        t_key = student.stream_id if student.stream_id else f'g{student.grade_id}'
        teachers_here = teacher_map.get(t_key, {})

        for sub_id in ordered_subject_ids:
            subject = all_subjects.get(sub_id)
            if not subject:
                continue
            assessment_scores = {}
            valid_scores = []
            all_cancelled = True
            for term in terms:
                for assessment in term_assessments[term]:
                    score = marks_lookup.get(student.id, {}).get(sub_id, {}).get(assessment.id)
                    if score is None:
                        assessment_scores[assessment.id] = {'score': None, 'cancelled': False}
                    elif score < 0:
                        assessment_scores[assessment.id] = {'score': 'Y', 'cancelled': True}
                    else:
                        assessment_scores[assessment.id] = {'score': round(score, 1), 'cancelled': False}
                        valid_scores.append(score)
                        all_cancelled = False
                        term_totals[term]['count'] += 1
                        term_totals[term]['sum'] += score

            # Report-card-style row: subject mean -> grade + remarks + teacher
            if valid_scores:
                s_mean = round(sum(valid_scores) / len(valid_scores), 1)
                s_grade = _term_grade_letter(s_mean, student_system)
                s_comment = _subject_comment(
                    s_mean, student_system, subject.name,
                    hash((student.id, sub_id)) & 0x7fffffff)
            elif all_cancelled and assessment_scores:
                s_mean, s_grade, s_comment = None, 'Y', 'Mark Cancelled'
            else:
                s_mean, s_grade, s_comment = None, 'X', 'Awaiting Marks'

            subject_rows.append({
                'subject': subject,
                'assessment_scores': assessment_scores,
                'mean': s_mean,
                'grade': s_grade,
                'comment': s_comment,
                'teacher': teachers_here.get(subject.name.strip().casefold()),
            })

        # Term summaries
        term_summaries = {}
        for term in terms:
            if term_totals[term]['count']:
                mean = round(term_totals[term]['sum'] / term_totals[term]['count'], 1)
                term_summaries[term] = {
                    'mean': mean,
                    'grade': _term_grade_letter(mean, student_system),
                    'points_display': _points_display(mean, student_system),
                }
            else:
                term_summaries[term] = {'mean': None, 'grade': '-', 'points_display': '-'}

        # Overall summary across the year
        total_count = sum(t['count'] for t in term_totals.values())
        total_sum = sum(t['sum'] for t in term_totals.values())
        overall_mean = round(total_sum / total_count, 1) if total_count else None
        overall_grade = _term_grade_letter(overall_mean, student_system)
        overall_points = _points_display(overall_mean, student_system) if overall_mean is not None else '-'

        class_teacher = class_teachers.get(student.stream_id) or grade_class_teachers.get(student.grade_id)

        # Report-card-style closing remarks from the overall band
        seed = abs(hash(student.id))
        if overall_mean is not None:
            if student_system == '844':
                band = (get_844_grade(overall_mean) or 'E')[0]
                ct_remarks = REMARKS_844.get(band, ["Satisfactory"])[seed % len(REMARKS_844.get(band, ["Satisfactory"]))]
                ht_remarks = REMARKS_844.get(band, ["Satisfactory"])[(seed // 3) % len(REMARKS_844.get(band, ["Satisfactory"]))]
            else:
                band = (get_cbc_grade(overall_mean)[0] or 'BE')[:2]
                ct_remarks = REMARKS_CBC.get(band, ["Reviewed."])[seed % len(REMARKS_CBC.get(band, ["Reviewed."]))]
                ht_remarks = REMARKS_CBC.get(band, ["Reviewed."])[(seed // 3) % len(REMARKS_CBC.get(band, ["Reviewed."]))]
        else:
            ct_remarks = ht_remarks = ''

        reports.append({
            'student': student,
            'subject_rows': subject_rows,
            'term_summaries': term_summaries,
            'overall_mean': overall_mean,
            'overall_grade': overall_grade,
            'overall_points': overall_points,
            'ct_remarks': ct_remarks,
            'ht_remarks': ht_remarks,
            'class_teacher': class_teacher,
            'year': year,
            'system': student_system,
            'verify': _transcript_verify(request, school, student, year),
        })

    context = {
        'reports': reports,
        'school': school,
        'branding': branding,
        'term_labels': term_label_map,
        'terms': terms,
        'term_assessments': term_assessments,
        'subject_width': subject_width,
        'assessment_width': assessment_width,
        'is_paid_account': school.is_paid if school else False,
    }
    return render(request, 'portal/reports/transcript_print.html', context)


def _newsletter_role_audience(role):
    """Map a user's role to the newsletter audience group they belong to."""
    if role in (User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF):
        return 'TEACHERS'
    if role == User.Role.PARENT:
        return 'PARENTS'
    if role == User.Role.STUDENT:
        return 'STUDENTS'
    return None


@login_required
def newsletter_list(request):
    school = request.user.school
    is_editor = _newsletter_editor(request.user)
    show_archived = request.GET.get('archived') == '1'

    if is_editor:
        qs = Newsletter.objects.filter(school=school, is_archived=show_archived)
    else:
        audience = _newsletter_role_audience(request.user.role)
        q = Q(target_audience='ALL')
        if audience:
            q |= Q(target_audience=audience)
        qs = Newsletter.live_qs(school).filter(q)

    return render(request, 'portal/reports/newsletter_list.html', {
        'newsletters': qs.prefetch_related('target_grades'),
        'is_editor': is_editor,
        'school': school,
        'show_archived': show_archived,
    })


def _newsletter_form_data(request, newsletter=None):
    """Validate + collect the newsletter form; returns (data_dict, errors)."""
    title = request.POST.get('title', '').strip()
    content = sanitize_html(request.POST.get('content', ''))
    target_audience = request.POST.get('target_audience', 'ALL')
    if target_audience not in Newsletter.Audience.values:
        target_audience = Newsletter.Audience.ALL
    grade_ids = request.POST.getlist('target_grades')
    scheduled_raw = request.POST.get('scheduled_for', '').strip()
    action = request.POST.get('action', 'draft')

    scheduled_for = None
    errors = []
    if scheduled_raw:
        from django.utils.dateparse import parse_datetime
        scheduled_for = parse_datetime(scheduled_raw)
        if scheduled_for is None:
            errors.append('Invalid schedule date/time.')
        elif timezone.is_naive(scheduled_for):
            scheduled_for = timezone.make_aware(scheduled_for)
    if not title:
        errors.append('Title is required.')
    if not content:
        errors.append('Content is required.')
    if action == 'schedule' and not scheduled_for:
        errors.append('Pick a publication date & time to schedule.')

    data = {
        'title': title, 'content': content, 'target_audience': target_audience,
        'grade_ids': grade_ids, 'scheduled_for': scheduled_for, 'action': action,
    }
    return data, errors


def _newsletter_apply(data, newsletter, request):
    newsletter.title = data['title']
    newsletter.content = data['content']
    newsletter.target_audience = data['target_audience']
    newsletter.scheduled_for = data['scheduled_for']
    if data['action'] in ('publish', 'schedule'):
        if not newsletter.is_published:
            newsletter.published_at = timezone.now()
        newsletter.is_published = True
        newsletter.is_archived = False
    else:
        newsletter.is_published = False
    if request.FILES.get('image'):
        newsletter.image = request.FILES['image']
    if request.POST.get('remove_image') == '1':
        newsletter.image = None
    if request.FILES.get('attachment'):
        newsletter.attachment = request.FILES['attachment']
    if request.POST.get('remove_attachment') == '1':
        newsletter.attachment = None
    newsletter.save()
    newsletter.target_grades.set(
        GradeDefinition.objects.filter(school=newsletter.school, pk__in=data['grade_ids']))


@login_required
def newsletter_create(request):
    if not _newsletter_editor(request.user):
        return redirect('portal:newsletter_list')
    school = request.user.school
    branding = SchoolBranding.objects.filter(school=school).first()

    if request.method == 'POST':
        data, errors = _newsletter_form_data(request)
        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            newsletter = Newsletter(school=school, author=request.user)
            _newsletter_apply(data, newsletter, request)
            log_activity(request, f"Created newsletter '{newsletter.title}' ({newsletter.status_label})",
                         category='CREATE')
            messages.success(request, f"Newsletter saved as {newsletter.status_label.lower()}.")
            return redirect('portal:newsletter_list')

    return render(request, 'portal/reports/newsletter_form.html', {
        'newsletter': None,
        'audience_choices': Newsletter.Audience.choices,
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'branding': branding,
    })


@login_required
def newsletter_edit(request, pk):
    if not _newsletter_editor(request.user):
        return redirect('portal:newsletter_list')
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)
    branding = SchoolBranding.objects.filter(school=school).first()

    if request.method == 'POST':
        data, errors = _newsletter_form_data(request, newsletter)
        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            _newsletter_apply(data, newsletter, request)
            log_activity(request, f"Updated newsletter '{newsletter.title}' ({newsletter.status_label})",
                         category='UPDATE')
            messages.success(request, 'Newsletter updated.')
            return redirect('portal:newsletter_list')

    return render(request, 'portal/reports/newsletter_form.html', {
        'newsletter': newsletter,
        'audience_choices': Newsletter.Audience.choices,
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'selected_grade_ids': set(newsletter.target_grades.values_list('id', flat=True)),
        'branding': branding,
    })


@login_required
@require_POST
def newsletter_publish(request, pk):
    if not _newsletter_editor(request.user):
        return redirect('portal:newsletter_list')
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)
    newsletter.is_published = not newsletter.is_published
    if newsletter.is_published and not newsletter.published_at:
        newsletter.published_at = timezone.now()
    if newsletter.is_published:
        newsletter.is_archived = False
    newsletter.save()
    log_activity(request, f"{'Published' if newsletter.is_published else 'Unpublished'} newsletter '{newsletter.title}'",
                 category='UPDATE')
    messages.success(request, f"Newsletter {'published' if newsletter.is_published else 'returned to drafts'}.")
    return redirect('portal:newsletter_list')


@login_required
@require_POST
def newsletter_archive(request, pk):
    if not _newsletter_editor(request.user):
        return redirect('portal:newsletter_list')
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)
    newsletter.is_archived = not newsletter.is_archived
    newsletter.save(update_fields=['is_archived', 'updated_at'])
    log_activity(request, f"{'Archived' if newsletter.is_archived else 'Restored'} newsletter '{newsletter.title}'",
                 category='UPDATE')
    messages.success(request, f"Newsletter {'archived' if newsletter.is_archived else 'restored'}.")
    return redirect('portal:newsletter_list')


@login_required
@require_POST
def newsletter_delete(request, pk):
    if not _newsletter_editor(request.user):
        return redirect('portal:newsletter_list')
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)
    log_activity(request, f"Deleted newsletter '{newsletter.title}'", category='DELETE')
    newsletter.delete()
    messages.success(request, 'Newsletter deleted.')
    return redirect('portal:newsletter_list')


def _newsletter_readable(request, newsletter):
    """Readers may only view live newsletters meant for their audience."""
    if _newsletter_editor(request.user):
        return True
    if not newsletter.is_live:
        return False
    audience = _newsletter_role_audience(request.user.role)
    return newsletter.target_audience == 'ALL' or newsletter.target_audience == audience


@login_required
def newsletter_detail(request, pk):
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)

    if not _newsletter_readable(request, newsletter):
        messages.error(request, 'You do not have permission to view this newsletter.')
        return redirect('portal:newsletter_list')

    branding = SchoolBranding.objects.filter(school=school).first()
    return render(request, 'portal/reports/newsletter_detail.html', {
        'newsletter': newsletter,
        'branding': branding,
        'is_editor': _newsletter_editor(request.user),
        'school': school,
    })


@login_required
def newsletter_preview(request, pk):
    school = request.user.school
    newsletter = get_object_or_404(Newsletter, pk=pk, school=school)

    if not _newsletter_readable(request, newsletter):
        return HttpResponseForbidden("You do not have permission to view this newsletter.")

    branding = SchoolBranding.objects.filter(school=school).first()
    auto_print = request.GET.get('print') == '1'
    return render(request, 'portal/reports/newsletter_preview.html', {
        'newsletter': newsletter,
        'branding': branding,
        'school': school,
        'auto_print': auto_print,
    })



@admin_required
@require_http_methods(["GET"])
def suggest_elective_config(request):
    """
    Suggest possible room/teacher splits for an elective subject in selected streams.
    Query params:
      - subject_id
      - stream_ids (repeatable)
      - students (estimated total for the subject)
    """
    school = request.user.school
    subject_id = request.GET.get('subject_id')
    students = int(request.GET.get('students', 0) or 0)
    stream_ids = request.GET.getlist('stream_ids')

    if not subject_id or not stream_ids or students <= 0:
        return JsonResponse({'success': False, 'error': 'Subject, streams and a positive student count are required.'}, status=400)

    subject = get_object_or_404(Subject, id=subject_id, school=school)
    streams = StreamDefinition.objects.filter(id__in=stream_ids, school=school)
    if streams.count() != len(stream_ids):
        return JsonResponse({'success': False, 'error': 'One or more selected streams are invalid.'}, status=400)

    grade = streams.first().grade
    if subject.id not in _get_grade_valid_subject_ids(grade):
        return JsonResponse({'success': False, 'error': f'{subject.name} is not a valid subject for {grade.name}.'}, status=400)

    # Teachers assigned to this subject in the selected streams
    teacher_ids = list(SubjectAssignment.objects.filter(
        subject=subject,
        stream_id__in=stream_ids,
        school=school
    ).order_by('teacher__first_name', 'teacher__last_name').values_list('teacher_id', flat=True).distinct())

    exclude_teacher_ids = {int(x) for x in request.GET.getlist('exclude_teachers') if x.isdigit()}
    exclude_room_ids = {int(x) for x in request.GET.getlist('exclude_rooms') if x.isdigit()}

    teachers = list(TeacherProfile.objects.filter(id__in=teacher_ids).exclude(id__in=exclude_teacher_ids).order_by('first_name', 'last_name'))
    if not teachers:
        return JsonResponse({'success': False, 'error': f'No remaining teacher is available for {subject.name} in the selected streams. Please set up subject teachers or remove a conflicting subject.'})

    # All rooms ordered by capacity
    rooms = list(Room.objects.filter(school=school).exclude(id__in=exclude_room_ids).order_by('capacity', 'name'))
    if not rooms:
        return JsonResponse({'success': False, 'error': 'No remaining rooms are available after considering other subjects.'})

    # Do not cap by the number of available rooms because schools may have many
    # students and not enough rooms. Allow cycling through available rooms/teachers.
    max_classes = min(len(teachers), students)
    if max_classes < 1:
        return JsonResponse({'success': False, 'error': 'No valid configuration found with the remaining teachers and rooms.'})

    configs = []

    # Always offer a single-room option (even if it exceeds capacity)
    single_room = rooms[-1]
    single_double_room = rooms[-2] if len(rooms) > 1 else single_room
    configs.append({
        'classes': 1,
        'students_per_class': students,
        'teachers': [{'id': teachers[0].id, 'name': f'{teachers[0].first_name} {teachers[0].last_name}'}],
        'rooms': [{'id': single_room.id, 'name': f'{single_room.name} (cap {single_room.capacity})'}],
        'double_rooms': [{'id': single_double_room.id, 'name': f'{single_double_room.name} (cap {single_double_room.capacity})'}],
        'over_capacity': students > single_room.capacity,
        'unassigned_students': 0,
    })

    for n in range(2, max_classes + 1):
        students_per_class = (students + n - 1) // n
        # Cycle through the available rooms, even if there are fewer rooms than classes,
        # so large schools with room shortages can still see split options.
        chosen_teachers = teachers[:n]
        chosen_rooms = [rooms[i % len(rooms)] for i in range(n)]
        chosen_double_rooms = [rooms[(i + 1) % len(rooms)] for i in range(n)]
        over_capacity = any(r.capacity < students_per_class for r in chosen_rooms)

        configs.append({
            'classes': n,
            'students_per_class': students_per_class,
            'teachers': [{'id': t.id, 'name': f'{t.first_name} {t.last_name}'} for t in chosen_teachers],
            'rooms': [{'id': r.id, 'name': f'{r.name} (cap {r.capacity})'} for r in chosen_rooms],
            'double_rooms': [{'id': r.id, 'name': f'{r.name} (cap {r.capacity})'} for r in chosen_double_rooms],
            'over_capacity': over_capacity,
            'unassigned_students': students - (students_per_class * (n - 1)) if n > 1 and students % n != 0 else 0,
        })

    if not configs:
        return JsonResponse({'success': False, 'error': 'No valid room/teacher configuration found for the given student count.'})

    return JsonResponse({'success': True, 'subject_id': subject.id, 'students': students, 'configs': configs})


def _stream_divisors(n):
    """Return sorted valid class counts for a given number of streams."""
    divs = set([1, n])
    for i in range(2, int(n ** 0.5) + 1):
        if n % i == 0:
            divs.add(i)
            divs.add(n // i)
    return sorted(divs)


@admin_required
@require_http_methods(["POST"])
def suggest_elective_all(request):
    """
    Suggest room/teacher configs for all subjects in an elective group at once.
    JSON body:
      - subjects: [{ subject_id, students }, ...]
      - stream_ids: [1, 2, ...]
    Higher-estimate subjects are allocated first and get a proportional share
    of the available stream/room budget.
    """
    school = request.user.school
    data = json.loads(request.body)
    subject_items = data.get('subjects', [])
    stream_ids = data.get('stream_ids', [])

    if not subject_items or not stream_ids:
        return JsonResponse({'success': False, 'error': 'Subjects and streams are required.'}, status=400)

    streams = list(StreamDefinition.objects.filter(id__in=stream_ids, school=school).select_related('grade'))
    if len(streams) != len(stream_ids):
        return JsonResponse({'success': False, 'error': 'One or more selected streams are invalid.'}, status=400)

    grade = streams[0].grade
    total_students = sum(int(item.get('students', 0) or 0) for item in subject_items)
    if total_students <= 0:
        return JsonResponse({'success': False, 'error': 'Total estimated students must be greater than 0.'}, status=400)

    stream_count = len(streams)
    allowed_ns = _stream_divisors(stream_count)
    rooms = list(Room.objects.filter(school=school).order_by('capacity', 'name'))
    if not rooms:
        return JsonResponse({'success': False, 'error': 'No rooms are configured for this school.'})

    # Validate and collect subjects/teachers, sorted by estimate descending
    entries = []
    for item in subject_items:
        subject = get_object_or_404(Subject, id=item.get('subject_id'), school=school)
        students = int(item.get('students', 0) or 0)
        if students <= 0:
            return JsonResponse({'success': False, 'error': f'{subject.name} must have a positive student estimate.'}, status=400)
        if subject.id not in _get_grade_valid_subject_ids(grade):
            return JsonResponse({'success': False, 'error': f'{subject.name} is not a valid subject for {grade.name}.'}, status=400)

        teacher_ids = list(SubjectAssignment.objects.filter(
            subject=subject,
            stream_id__in=stream_ids,
            school=school
        ).values_list('teacher_id', flat=True).distinct())
        teachers = list(TeacherProfile.objects.filter(id__in=teacher_ids).order_by('first_name', 'last_name'))
        if not teachers:
            return JsonResponse({'success': False, 'error': f'No teacher is configured for {subject.name} in the selected streams.'})

        entries.append({
            'subject_id': subject.id,
            'name': subject.name,
            'students': students,
            'teachers': teachers,
        })

    # Higher-estimate subjects first
    entries.sort(key=lambda x: x['students'], reverse=True)

    used_teacher_ids = set()
    used_room_ids = set()
    result = []

    for entry in entries:
        available_rooms = [r for r in rooms if r.id not in used_room_ids]
        # Proportional share of the stream budget, at least one class
        share = (entry['students'] / total_students) * stream_count
        target = max(1, round(share))

        # Pick the valid class count closest to the target (but not above the target to avoid starving others)
        candidates = [n for n in allowed_ns if n <= target and n <= len(entry['teachers']) and n <= entry['students']]
        if not candidates:
            # If nothing fits below the target, take the smallest allowed
            candidates = [n for n in allowed_ns if n <= len(entry['teachers']) and n <= entry['students']]
        if not candidates:
            return JsonResponse({'success': False, 'error': f'No valid class count for {entry["name"]}.'})

        # Choose the one closest to the target; if the largest estimate gets more, it wins
        n = max(candidates, key=lambda n: (n, -abs(n - target)))

        available_teachers = [t for t in entry['teachers'] if t.id not in used_teacher_ids][:n]
        if len(available_teachers) < n:
            # Allow fallback to any teacher for this subject if already used teachers are not enough
            for t in entry['teachers']:
                if t.id not in used_teacher_ids and t not in available_teachers:
                    available_teachers.append(t)
                if len(available_teachers) >= n:
                    break

        if len(available_teachers) < n:
            return JsonResponse({'success': False, 'error': f'Not enough teachers for {entry["name"]}.'})

        # Pick distinct available rooms first; cycle if the budget exceeds them
        if not available_rooms:
            return JsonResponse({'success': False, 'error': f'No remaining rooms for {entry["name"]}.'})
        chosen_rooms = [available_rooms[i % len(available_rooms)] for i in range(n)]
        chosen_double_rooms = [available_rooms[(i + 1) % len(available_rooms)] for i in range(n)]

        used_teacher_ids.update(t.id for t in available_teachers)
        used_room_ids.update(r.id for r in chosen_rooms)

        students_per_class = (entry['students'] + n - 1) // n
        over_capacity = any(r.capacity < students_per_class for r in chosen_rooms)

        result.append({
            'subject_id': entry['subject_id'],
            'subject_name': entry['name'],
            'students': entry['students'],
            'classes': n,
            'students_per_class': students_per_class,
            'teachers': [{'id': t.id, 'name': f'{t.first_name} {t.last_name}'} for t in available_teachers],
            'rooms': [{'id': r.id, 'name': f'{r.name} (cap {r.capacity})'} for r in chosen_rooms],
            'double_rooms': [{'id': r.id, 'name': f'{r.name} (cap {r.capacity})'} for r in chosen_double_rooms],
            'over_capacity': over_capacity,
            'unassigned_students': entry['students'] - (students_per_class * (n - 1)) if n > 1 and entry['students'] % n != 0 else 0,
        })

    return JsonResponse({'success': True, 'stream_count': stream_count, 'subjects': result})


@admin_required
def elective_group_settings(request):
    school = request.user.school
    conflicts = []
    elective_grade_q = Q(name__iexact='Grade 10') | Q(name__iexact='Grade 11') | Q(name__iexact='Grade 12') | Q(name__iexact='Form 3') | Q(name__iexact='Form 4')
    elective_stream_q = Q(grade__name__iexact='Grade 10') | Q(grade__name__iexact='Grade 11') | Q(grade__name__iexact='Grade 12') | Q(grade__name__iexact='Form 3') | Q(grade__name__iexact='Form 4')
    has_elective_grades = GradeDefinition.objects.filter(school=school).filter(elective_grade_q).exists()
    if not has_elective_grades:
        messages.error(request, "Elective groups are only available for schools with Grade 10, 11, 12 or Form 3, 4.")
        return redirect('portal:timetable_settings')
    group_id = request.GET.get('group_id')
    delete = request.GET.get('delete')
    delete_subject = request.GET.get('delete_subject')

    if request.method == 'POST' and delete:
        group = get_object_or_404(ElectiveGroup, id=delete, school=school)
        name = group.name
        group.delete()
        messages.success(request, f"Elective group '{name}' deleted.")
        return redirect('portal:elective_group_settings')

    if request.method == 'POST' and delete_subject:
        eg_subject = get_object_or_404(ElectiveGroupSubject, id=delete_subject, group__school=school)
        name = eg_subject.subject.name
        eg_subject.delete()
        messages.success(request, f"Subject '{name}' removed from group.")
        return redirect('portal:elective_group_settings')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        learning_stage = LearningStage.SENIOR_SCHOOL
        try:
            sessions = int(request.POST.get('sessions_per_week', 1) or 0)
            double = int(request.POST.get('double_sessions_per_week', 0) or 0)
            grade_id = int(request.POST.get('grade', 0) or 0)
        except ValueError:
            sessions, double, grade_id = 1, 0, 0
        stream_ids = request.POST.getlist('streams')

        errors = []
        if double > sessions:
            errors.append("Double sessions per week cannot exceed sessions per week.")
        if not name:
            errors.append("Group name is required.")
        if grade_id <= 0:
            errors.append("Select a grade.")
        if not stream_ids:
            errors.append("Select at least one stream.")
        else:
            valid_streams = set(StreamDefinition.objects.filter(school=school, id__in=stream_ids).filter(elective_stream_q).values_list('id', flat=True))
            if len(valid_streams) != len(stream_ids):
                errors.append("One or more selected streams are invalid.")

        class_data = []
        seen_room_ids = set()
        if not errors:
            i = 0
            while f'class_subject_{i}' in request.POST:
                sid = request.POST.get(f'class_subject_{i}', '').strip()
                tid = request.POST.get(f'class_teacher_{i}', '').strip()
                rid = request.POST.get(f'class_room_{i}', '').strip()
                drid = request.POST.get(f'class_double_room_{i}', '').strip() or None

                if not sid or not tid or not rid:
                    errors.append(f"Class row {i + 1} is missing a subject, teacher or room.")
                    break

                try:
                    sid_int = int(sid)
                    tid_int = int(tid)
                    room_id = int(rid)
                    double_room_id = int(drid) if drid else None

                    if not Subject.objects.filter(school=school, id=sid_int).exists():
                        errors.append("Selected subject does not exist.")
                        break
                    if not TeacherProfile.objects.filter(school=school, id=tid_int).exists():
                        errors.append("Selected teacher does not exist.")
                        break
                    if not Room.objects.filter(school=school, id=room_id).exists():
                        errors.append("Selected room does not exist.")
                        break
                    if room_id in seen_room_ids:
                        errors.append(f"Room is used more than once (row {i + 1}). Each class must have a unique main room.")
                        break
                    seen_room_ids.add(room_id)
                    if double_room_id and not Room.objects.filter(school=school, id=double_room_id).exists():
                        errors.append("Selected double room does not exist.")
                        break

                    class_data.append({
                        'subject_id': sid_int,
                        'teacher_id': tid_int,
                        'room_id': room_id,
                        'double_room_id': double_room_id,
                    })
                except ValueError:
                    errors.append(f"Invalid value in class row {i + 1}.")
                    break
                i += 1

        if not errors and not class_data:
            errors.append("Add at least one subject class to the group.")

        if not errors:
            distinct_subjects = {d['subject_id'] for d in class_data}
            if len(distinct_subjects) < 2:
                errors.append("An elective group must contain at least 2 different subjects.")

        # Check for subjects already in another elective group for these streams
        conflicts = []
        if not errors:
            subject_ids = [d['subject_id'] for d in class_data]
            conflict_q = ElectiveGroupSubject.objects.filter(
                school=school,
                subject_id__in=subject_ids,
                group__streams__id__in=stream_ids,
            ).select_related('group', 'subject')
            if group_id:
                conflict_q = conflict_q.exclude(group_id=group_id)
            seen = set()
            for cs in conflict_q:
                key = (cs.subject_id, cs.group_id)
                if key not in seen:
                    seen.add(key)
                    conflicts.append({'subject': cs.subject.name, 'group': cs.group.name})

            if conflicts and not request.POST.get('confirm_replace'):
                conflict_names = ', '.join(f"{c['subject']} is in {c['group']}" for c in conflicts)
                errors.append(f"{conflict_names}. Check 'Replace existing groups' to remove them from the old groups and save here.")

        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            try:
                with transaction.atomic():
                    if group_id:
                        group = get_object_or_404(ElectiveGroup, id=group_id, school=school)
                        group.name = name
                        group.learning_stage = learning_stage
                        group.sessions_per_week = sessions
                        group.double_sessions_per_week = double
                    else:
                        group = ElectiveGroup(
                            school=school,
                            name=name,
                            learning_stage=learning_stage,
                            sessions_per_week=sessions,
                            double_sessions_per_week=double,
                        )
                    group.save()
                    group.streams.set(valid_streams)
                    if group_id:
                        ElectiveGroupSubject.objects.filter(group=group).delete()
                    if conflicts:
                        # Remove these subjects from their old groups before assigning to the new one
                        old_group_ids = set(c['group'] for c in conflicts)
                        ElectiveGroupSubject.objects.filter(
                            school=school,
                            subject_id__in=subject_ids,
                            group__streams__id__in=stream_ids,
                        ).exclude(group=group).delete()
                        # Clean up old groups that no longer have enough subjects
                        for og in ElectiveGroup.objects.filter(id__in=old_group_ids, school=school):
                            if og.subjects.count() < 2:
                                og.delete()
                    for d in class_data:
                        ElectiveGroupSubject.objects.create(
                            school=school,
                            group=group,
                            subject_id=d['subject_id'],
                            teacher_id=d['teacher_id'],
                            room_id=d['room_id'],
                            double_room_id=d['double_room_id'],
                        )
                messages.success(request, f"Elective group '{group.name}' saved.")
                return redirect('portal:elective_group_settings')
            except Exception as exc:
                messages.error(request, f"Error saving elective group: {exc}")

    groups = ElectiveGroup.objects.filter(school=school).prefetch_related(
        'streams', 'subjects__subject', 'subjects__teacher', 'subjects__room', 'subjects__double_room'
    ).order_by('name')
    edit_group = None
    class_rows = []
    selected_stream_ids = []
    selected_grade_id = ''
    if group_id:
        edit_group = get_object_or_404(ElectiveGroup, id=group_id, school=school)
        selected_stream_ids = list(edit_group.streams.values_list('id', flat=True))
        if edit_group.streams.exists():
            selected_grade_id = edit_group.streams.first().grade.id
        for s in edit_group.subjects.all():
            class_rows.append({
                'subject_id': s.subject_id,
                'teacher_id': s.teacher_id,
                'room_id': s.room_id or '',
                'double_room_id': s.double_room_id or '',
            })

    subjects = Subject.objects.filter(
        school=school,
        grade_categories__code__in=['SS_CBC', 'SS_844']
    ).distinct().order_by('name')
    teachers = TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
    rooms = Room.objects.filter(school=school).order_by('name')
    streams = StreamDefinition.objects.filter(school=school).filter(elective_stream_q).select_related('grade', 'grade__category').order_by('grade__name', 'name')
    grades = GradeDefinition.objects.filter(school=school).filter(elective_grade_q).order_by('name')
    grade_valid_subjects = {g.id: list(_get_grade_valid_subject_ids(g)) for g in grades}
    return render(request, 'portal/elective_group_settings.html', {
        'groups': groups,
        'edit_group': edit_group,
        'class_rows': class_rows,
        'selected_stream_ids': selected_stream_ids,
        'selected_grade_id': selected_grade_id,
        'subjects': subjects,
        'teachers': teachers,
        'rooms': rooms,
        'streams': streams,
        'grades': grades,
        'conflicts': conflicts,
        'confirm_replace': bool(request.POST.get('confirm_replace')) if request.method == 'POST' else False,
        'grade_valid_subjects': json.dumps(grade_valid_subjects),
    })

# ----------------------------------------------------------------------
# 24. Academic Calendar & Sessions
# ----------------------------------------------------------------------
EVENT_TYPE_COLORS = {
    'HOLIDAY':    {'bg': '#ffe4e6', 'text': '#be123c', 'dot': '#f43f5e'},
    'ACADEMIC':   {'bg': '#dbeafe', 'text': '#1d4ed8', 'dot': '#3b82f6'},
    'EXAM':       {'bg': '#ede9fe', 'text': '#6d28d9', 'dot': '#8b5cf6'},
    'SPORTS':     {'bg': '#d1fae5', 'text': '#047857', 'dot': '#10b981'},
    'CULTURAL':   {'bg': '#fef3c7', 'text': '#b45309', 'dot': '#f59e0b'},
    'MEETING':    {'bg': '#e0e7ff', 'text': '#4338ca', 'dot': '#6366f1'},
    'TRIP':       {'bg': '#ccfbf1', 'text': '#0f766e', 'dot': '#14b8a6'},
    'CLOSURE':    {'bg': '#fee2e2', 'text': '#b91c1c', 'dot': '#ef4444'},
    'PARENT_DAY': {'bg': '#fce7f3', 'text': '#be185d', 'dot': '#ec4899'},
    'GRADUATION': {'bg': '#fae8ff', 'text': '#a21caf', 'dot': '#d946ef'},
    'OTHER':      {'bg': '#f1f5f9', 'text': '#475569', 'dot': '#64748b'},
}


def _easter_date(year):
    """Anonymous Gregorian computus — returns Easter Sunday as a date."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day)


def _kenya_public_holidays(year):
    """Kenyan public holidays for a given year (fixed-date + Easter-based)."""
    easter = _easter_date(year)
    return [
        ("New Year's Day", date(year, 1, 1)),
        ("Good Friday", easter - timedelta(days=2)),
        ("Easter Monday", easter + timedelta(days=1)),
        ("Labour Day", date(year, 5, 1)),
        ("Madaraka Day", date(year, 6, 1)),
        ("Mazingira Day", date(year, 10, 10)),
        ("Mashujaa Day", date(year, 10, 20)),
        ("Jamhuri Day", date(year, 12, 12)),
        ("Christmas Day", date(year, 12, 25)),
        ("Boxing Day", date(year, 12, 26)),
    ]


def _events_overlapping(school, window_start, window_end):
    """All school events intersecting [window_start, window_end]."""
    return SchoolEvent.objects.filter(
        school=school, start_date__lte=window_end
    ).filter(
        Q(end_date__gte=window_start) |
        Q(end_date__isnull=True, start_date__gte=window_start)
    ).order_by('start_date', 'title')


@staff_required
def academic_calendar(request):
    """Calendar & Sessions hub: school calendar, sessions, events, holidays."""
    import calendar as pycal

    school = request.user.school
    today = timezone.now().date()
    is_admin = request.user.role == User.Role.ADMIN

    tab = request.GET.get('tab', 'calendar')
    if tab not in ('calendar', 'sessions', 'events', 'holidays'):
        tab = 'calendar'
    view_mode = request.GET.get('view', 'month')
    if view_mode not in ('month', 'agenda'):
        view_mode = 'month'

    try:
        year = int(request.GET.get('year', today.year))
        month = int(request.GET.get('month', today.month))
        if not 1 <= month <= 12:
            raise ValueError
    except (TypeError, ValueError):
        year, month = today.year, today.month

    active_term = AcademicTerm.objects.filter(school=school, is_active=True).first()

    # --- Month grid (weeks start Monday) ---
    cal = pycal.Calendar(firstweekday=0)
    weeks_dates = cal.monthdatescalendar(year, month)
    window_start, window_end = weeks_dates[0][0], weeks_dates[-1][-1]

    events_by_day = defaultdict(list)
    for ev in _events_overlapping(school, window_start, window_end):
        d = max(ev.start_date, window_start)
        end = min(ev.effective_end_date, window_end)
        while d <= end:
            events_by_day[d].append(ev)
            d += timedelta(days=1)

    weeks = [
        [
            {
                'date': d,
                'in_month': d.month == month,
                'is_today': d == today,
                'events': events_by_day.get(d, []),
            }
            for d in week
        ]
        for week in weeks_dates
    ]

    month_name = pycal.month_name[month]
    prev_month = date(year, month, 1) - timedelta(days=1)
    next_month = date(year, month, 28) + timedelta(days=10)

    # --- Sidebar stats ---
    month_event_ids = {
        ev.id for day in weeks for d in day for ev in d['events'] if d['in_month']
    }
    month_events = _events_overlapping(
        school, date(year, month, 1), date(year, month, pycal.monthrange(year, month)[1])
    )
    upcoming_events = _events_overlapping(school, today, today + timedelta(days=7))

    days_remaining = None
    if active_term and active_term.end_date:
        days_remaining = max((active_term.end_date - today).days, 0)

    # --- Other tabs ---
    terms = AcademicTerm.objects.filter(school=school).order_by('-year', 'start_date', 'name')
    sessions_by_year = []
    for t in terms:
        if sessions_by_year and sessions_by_year[-1]['year'] == t.year:
            sessions_by_year[-1]['terms'].append(t)
        else:
            sessions_by_year.append({'year': t.year, 'terms': [t]})

    all_events = SchoolEvent.objects.filter(school=school)
    holiday_events = all_events.filter(event_type=SchoolEvent.EventType.HOLIDAY)

    return render(request, 'portal/academic_calendar.html', {
        'active_tab': tab,
        'view_mode': view_mode,
        'year': year, 'month': month, 'month_name': month_name,
        'prev_year': prev_month.year, 'prev_month': prev_month.month,
        'next_year': next_month.year, 'next_month': next_month.month,
        'today': today,
        'weeks': weeks,
        'active_term': active_term,
        'month_events': month_events,
        'month_event_count': len(month_event_ids),
        'upcoming_events': upcoming_events,
        'days_remaining': days_remaining,
        'sessions_by_year': sessions_by_year,
        'all_events': all_events,
        'holiday_events': holiday_events,
        'event_types': SchoolEvent.EventType.choices,
        'event_colors': EVENT_TYPE_COLORS,
        'is_admin': is_admin,
        'agenda_events': month_events,
    })


@admin_required
def calendar_event_save(request):
    """Create or update a school calendar event."""
    if request.method != 'POST':
        return redirect('portal:academic_calendar')

    school = request.user.school
    event_id = request.POST.get('event_id')
    title = (request.POST.get('title') or '').strip()
    event_type = request.POST.get('event_type', SchoolEvent.EventType.OTHER)
    start_date = parse_date(request.POST.get('start_date') or '')
    end_date = parse_date(request.POST.get('end_date') or '')
    description = (request.POST.get('description') or '').strip()

    if event_type not in SchoolEvent.EventType.values:
        event_type = SchoolEvent.EventType.OTHER

    if not title or not start_date:
        messages.error(request, "Event title and a valid start date are required.")
        return redirect(request.POST.get('next') or 'portal:academic_calendar')

    schedule_changed = False
    if event_id:
        event = get_object_or_404(SchoolEvent, id=event_id, school=school)
        schedule_changed = (
            event.start_date != start_date or event.end_date != end_date
            or event.event_type != event_type
        )
        verb = "updated"
    else:
        event = SchoolEvent(school=school)
        verb = "added"

    event.title = title
    event.event_type = event_type
    event.start_date = start_date
    event.end_date = end_date
    event.description = description
    if end_date and end_date < start_date:
        event.end_date = start_date
    event.save()

    if event_id:
        if schedule_changed:
            notify_calendar_event(event, actor=request.user, updated=True)
    else:
        notify_calendar_event(event, actor=request.user)

    messages.success(request, f"Event '{title}' {verb}.")
    return redirect(request.POST.get('next') or 'portal:academic_calendar')


@admin_required
def calendar_event_delete(request, pk):
    """Delete a school calendar event."""
    if request.method != 'POST':
        return redirect('portal:academic_calendar')
    event = get_object_or_404(SchoolEvent, id=pk, school=request.user.school)
    title = event.title
    notify_calendar_event(event, actor=request.user, deleted=True)
    event.delete()
    messages.success(request, f"Event '{title}' removed.")
    return redirect(request.POST.get('next') or 'portal:academic_calendar')


@admin_required
def calendar_seed_holidays(request):
    """Seed Kenyan public holidays for a given year."""
    if request.method != 'POST':
        return redirect('portal:academic_calendar')
    school = request.user.school
    try:
        year = int(request.POST.get('year', timezone.now().year))
    except (TypeError, ValueError):
        year = timezone.now().year

    created = 0
    for name, day in _kenya_public_holidays(year):
        _, was_created = SchoolEvent.objects.get_or_create(
            school=school, title=name, start_date=day,
            defaults={'event_type': SchoolEvent.EventType.HOLIDAY}
        )
        created += int(was_created)

    if created:
        messages.success(request, f"Added {created} Kenyan public holidays for {year}.")
    else:
        messages.info(request, f"Kenyan public holidays for {year} already exist.")
    return redirect(reverse('portal:academic_calendar') + '?tab=holidays')


@staff_required
def calendar_export_pdf(request):
    """Export whichever calendar tab is being viewed as a branded PDF."""
    import calendar as pycal

    school = request.user.school
    denied = pdf_gate_school(request)
    if denied:
        return denied

    today = timezone.now().date()
    tab = request.GET.get('tab', 'calendar')
    if tab not in ('calendar', 'sessions', 'events', 'holidays'):
        tab = 'calendar'

    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    branding = SchoolBranding.objects.filter(school=school).first()
    styles = getSampleStyleSheet()
    story = []

    table_style = TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#10b981')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#e2e8f0')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ])

    def events_rows(ev_qs):
        rows = []
        for ev in ev_qs:
            span = ev.start_date.strftime('%d %b %Y')
            if ev.end_date and ev.end_date != ev.start_date:
                span += f" – {ev.end_date.strftime('%d %b %Y')}"
            rows.append([span, ev.title, ev.get_event_type_display(),
                         Paragraph(ev.description or '—', styles['Normal'])])
        return rows

    if tab == 'sessions':
        title, filename = "Academic Years & Sessions", "Academic_Sessions"
        terms = AcademicTerm.objects.filter(school=school).order_by('-year', 'start_date', 'name')
        story += [Paragraph(title, styles['Title']),
                  Paragraph(f"Generated {today:%d %b %Y}", styles['Heading2']),
                  Spacer(1, 0.2 * inch)]
        if terms:
            data = [['Year', 'Session', 'Start Date', 'End Date', 'Status']]
            for t in terms:
                data.append([
                    str(t.year), t.name,
                    t.start_date.strftime('%d %b %Y') if t.start_date else '—',
                    t.end_date.strftime('%d %b %Y') if t.end_date else '—',
                    'Active' if t.is_active else '—',
                ])
            table = Table(data, colWidths=[0.9 * inch, 1.8 * inch, 1.5 * inch, 1.5 * inch, 1.2 * inch])
            table.setStyle(table_style)
            story.append(table)
        else:
            story.append(Paragraph("No academic sessions defined yet.", styles['Normal']))

    elif tab == 'holidays':
        title, filename = "Public Holidays", "Public_Holidays"
        holidays = SchoolEvent.objects.filter(
            school=school, event_type=SchoolEvent.EventType.HOLIDAY
        ).order_by('start_date')
        story += [Paragraph(title, styles['Title']),
                  Paragraph(f"Generated {today:%d %b %Y}", styles['Heading2']),
                  Spacer(1, 0.2 * inch)]
        if holidays:
            data = [['Date', 'Day', 'Holiday']]
            for ev in holidays:
                data.append([ev.start_date.strftime('%d %b %Y'),
                             ev.start_date.strftime('%A'), ev.title])
            table = Table(data, colWidths=[1.6 * inch, 1.5 * inch, 3.8 * inch])
            table.setStyle(table_style)
            story.append(table)
        else:
            story.append(Paragraph("No public holidays on record.", styles['Normal']))

    else:
        if tab == 'events':
            title = "Events & Activities"
            filename = "School_Events"
            subtitle = f"Generated {today:%d %b %Y}"
            events = SchoolEvent.objects.filter(school=school).order_by('start_date')
            empty_msg = "No events created yet."
        else:
            try:
                year = int(request.GET.get('year', today.year))
                month = int(request.GET.get('month', today.month))
                if not 1 <= month <= 12:
                    raise ValueError
            except (TypeError, ValueError):
                year, month = today.year, today.month
            title = "School Calendar"
            if request.GET.get('scope') == 'year':
                filename = f"Calendar_{year}_Full_Year"
                subtitle = f"Academic Year {year} — Full Year"
                events = _events_overlapping(school, date(year, 1, 1), date(year, 12, 31))
                empty_msg = "No events scheduled for this year."
            else:
                month_label = f"{pycal.month_name[month]} {year}"
                filename = f"Calendar_{month_label.replace(' ', '_')}"
                subtitle = month_label
                events = _events_overlapping(school, date(year, month, 1),
                                             date(year, month, pycal.monthrange(year, month)[1]))
                empty_msg = "No events scheduled for this month."

        story += [Paragraph(title, styles['Title']),
                  Paragraph(subtitle, styles['Heading2']),
                  Spacer(1, 0.2 * inch)]
        rows = events_rows(events)
        if rows:
            table = Table([['Date', 'Event', 'Type', 'Details']] + rows,
                          colWidths=[1.6 * inch, 2.0 * inch, 1.0 * inch, 2.3 * inch])
            table.setStyle(table_style)
            story.append(table)
        else:
            story.append(Paragraph(empty_msg, styles['Normal']))

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}.pdf"'
    doc = SimpleDocTemplate(response, pagesize=A4,
                            leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                            topMargin=1.2 * inch, bottomMargin=0.75 * inch)
    doc.build(
        story,
        onFirstPage=partial(_draw_timetable_branding_header, school=school, branding=branding),
        onLaterPages=partial(_draw_timetable_branding_header, school=school, branding=branding),
    )
    return response


# ----------------------------------------------------------------------
# 22. Student Clearance Workflow
# ----------------------------------------------------------------------

# Maps a RoleClearance role to keywords matched against SupportStaffProfile.role.
CLEARANCE_ROLE_KEYWORDS = {
    RoleClearance.Role.LIBRARIAN: ['librar'],
    RoleClearance.Role.FINANCE: ['account', 'finance', 'bursar'],
    RoleClearance.Role.KITCHEN: ['kitchen', 'cook', 'catering', 'chef', 'food'],
    RoleClearance.Role.FARM: ['farm', 'agric', 'shamba'],
    RoleClearance.Role.BOARDING: ['boarding', 'hostel', 'matron', 'patron', 'dorm'],
    RoleClearance.Role.GAMES: ['game', 'sport', 'coach', 'physical'],
}

# Roles every clearance session gets by default.
CLEARANCE_ALWAYS_ROLES = [
    RoleClearance.Role.CLASS_TEACHER,
    RoleClearance.Role.LIBRARIAN,
    RoleClearance.Role.FINANCE,
]

# Optional operational roles toggled at initiation time.
CLEARANCE_OPTIONAL_ROLES = [
    RoleClearance.Role.BOARDING,
    RoleClearance.Role.KITCHEN,
    RoleClearance.Role.GAMES,
]

ROLE_CHECKPOINT_ORDER = [
    RoleClearance.Role.CLASS_TEACHER,
    RoleClearance.Role.LIBRARIAN,
    RoleClearance.Role.FINANCE,
    RoleClearance.Role.BOARDING,
    RoleClearance.Role.KITCHEN,
    RoleClearance.Role.FARM,
    RoleClearance.Role.GAMES,
]


def _clearance_actor_name(user):
    return f"{user.get_full_name() or user.username} ({user.get_role_display()})"


def _clearance_item_label(item):
    if isinstance(item, DepartmentalClearance):
        return f"Department: {item.department.name}"
    return f"Role: {item.get_role_display()}"


def _audit_clearance(request, session, action, item=None, remarks=''):
    """Write a per-session audit entry (with IP) plus the global activity log."""
    label = _clearance_item_label(item) if item else ''
    ClearanceAuditLog.objects.create(
        school=session.school,
        session=session,
        item_label=label,
        user=request.user,
        actor_name=_clearance_actor_name(request.user),
        action=action[:120],
        remarks=remarks or '',
        ip_address=_client_ip(request),
    )
    log_activity(
        request,
        action=f"Clearance — {action}",
        details=f"{label}; Student: {session.student}; Remarks: {remarks}"[:900],
        category='UPDATE',
    )


def _notify_clearance(request, session, subject, content):
    """Notify the initiator and school admins about flag/completion events."""
    recipient_ids = set(
        User.objects.filter(school=session.school, role=User.Role.ADMIN)
        .values_list('id', flat=True)
    )
    if session.initiated_by_id:
        recipient_ids.add(session.initiated_by_id)

    notify_users(
        session.school,
        User.objects.filter(pk__in=recipient_ids),
        title=subject, body=content,
        kind=Notification.Kind.CLEARANCE,
        link=f"/clearance/session/{session.pk}/",
        actor=request.user,
    )


def _clearance_staff_item_counts(school, items, dept_subject_map=None):
    """{user: count} of teachers/support staff with at least one in-scope item."""
    staff = User.objects.filter(
        school=school, role__in=[User.Role.TEACHER, User.Role.SUPPORT_STAFF]
    ).select_related('teacher_profile', 'support_staff_profile')
    counts = {}
    for user in staff:
        scope = _clearance_scope(user)
        n = sum(1 for i in items if _item_in_scope(scope, i, dept_subject_map))
        if n:
            counts[user] = n
    return counts


def _notify_clearance_initiated(request, sessions):
    """Notify staff who have actionable checkpoints in newly initiated sessions.

    One notification per staff member (not per session) so initiating a whole
    grade doesn't spam anyone. Admins get a single batch summary."""
    sessions = [s for s in sessions if not s.is_deleted]
    if not sessions:
        return
    school = request.user.school

    dept_items = list(
        DepartmentalClearance.objects.filter(session__in=sessions)
        .exclude(status=DepartmentalClearance.Status.CLEARED)
        .select_related('session__student', 'department')
    )
    role_items = list(
        RoleClearance.objects.filter(session__in=sessions)
        .exclude(status=RoleClearance.Status.CLEARED)
        .select_related('session__student')
    )
    items = dept_items + role_items
    if not items:
        return

    dept_subject_map = {}
    dept_ids = {i.department_id for i in dept_items}
    for dept_id, subject_id in Subject.objects.filter(
        school=school, clearance_departments__id__in=dept_ids
    ).values_list('clearance_departments__id', 'id'):
        dept_subject_map.setdefault(dept_id, set()).add(subject_id)

    student_count = len({i.session_id for i in items})

    for user, count in _clearance_staff_item_counts(school, items, dept_subject_map).items():
        notify_users(
            school, [user],
            title="Clearance sign-offs needed",
            body=(
                f"{count} clearance checkpoint(s) across {student_count} "
                f"student(s) are awaiting your review — open your clearance worklist."
            ),
            kind=Notification.Kind.CLEARANCE,
            link='/clearance/worklist/',
            actor=request.user,
        )

    # Batch summary for admins (the initiator is skipped by notify()).
    first = sessions[0]
    admin_ids = set(
        User.objects.filter(school=school, role=User.Role.ADMIN)
        .values_list('id', flat=True)
    )
    notify_users(
        school, User.objects.filter(pk__in=admin_ids),
        title=f"Clearance initiated for {len(sessions)} student(s)",
        body=(
            f"{_clearance_actor_name(request.user)} initiated clearance "
            f"({first.get_reason_display()}, {first.academic_year}"
            f"{' ' + first.term if first.term else ''}). "
            f"Responsible staff have been notified of their checkpoints."
        ),
        kind=Notification.Kind.CLEARANCE,
        link='/clearance/',
        actor=request.user,
    )


def _notify_checkpoint_added(request, item):
    """Tell staff responsible when a checkpoint is attached mid-session."""
    school = request.user.school
    dept_subject_map = None
    if isinstance(item, DepartmentalClearance):
        dept_subject_map = {
            item.department_id: set(item.department.subjects.values_list('id', flat=True))
        }
    recipients = _clearance_staff_item_counts(school, [item], dept_subject_map)
    if recipients:
        notify_users(
            school, list(recipients),
            title="New clearance checkpoint assigned",
            body=(
                f"{_clearance_item_label(item)} was added to the clearance for "
                f"{item.session.student} ({item.session.student.admission_number}) "
                f"— it needs your sign-off."
            ),
            kind=Notification.Kind.CLEARANCE,
            link='/clearance/worklist/',
            actor=request.user,
            dedupe_key=f"clearance-item:{item.__class__.__name__}:{item.pk}",
        )


def _student_subject_ids(student):
    """All subject ids a student is effectively enrolled in — marks, grade
    configuration, pathway/track choices, stream assignments and electives."""
    school = student.school
    ids = set()
    grade = student.grade

    if grade:
        if grade.requires_pathway and student.pathway_id:
            # Senior-school: narrow to the student's chosen pathway/track so
            # unrelated departments don't get attached.
            ids.update(student.pathway.subjects.values_list('id', flat=True))
            if student.track:
                ids.update(student.track.compulsory_subjects or [])
                ids.update(student.track.available_subjects or [])
        else:
            if grade.category_id:
                ids.update(
                    Subject.objects.filter(
                        school=school, grade_categories__id=grade.category_id
                    ).values_list('id', flat=True)
                )
            ids.update(grade.available_subjects.values_list('id', flat=True))

    assign_qs = SubjectAssignment.objects.filter(school=school)
    if student.stream_id:
        assign_qs = assign_qs.filter(
            Q(stream_id=student.stream_id) | Q(grade_id=student.grade_id)
        )
    else:
        assign_qs = assign_qs.filter(grade_id=student.grade_id)
    ids.update(assign_qs.values_list('subject_id', flat=True))

    if student.stream_id:
        ids.update(
            ElectiveGroupSubject.objects.filter(
                school=school, group__streams=student.stream
            ).values_list('subject_id', flat=True)
        )

    ids.update(
        Mark.objects.filter(school=school, student=student)
        .values_list('subject_id', flat=True)
    )

    # Track JSON lists may store ids as strings — normalise to ints.
    normalised = set()
    for sid in ids:
        if isinstance(sid, int):
            normalised.add(sid)
        elif isinstance(sid, str) and sid.isdigit():
            normalised.add(int(sid))
    normalised.discard(None)
    return normalised


def _student_fee_balance(student):
    """Outstanding fee balance across all StudentFee rows."""
    agg = StudentFee.objects.filter(student=student, school=student.school).aggregate(
        due=Sum('amount_due'), paid=Sum('amount_paid')
    )
    return (agg['due'] or Decimal('0')) - (agg['paid'] or Decimal('0'))


def _auto_check_role_item(item):
    """Auto-resolve finance/library checkpoints from existing records."""
    student = item.session.student
    if item.role == RoleClearance.Role.FINANCE:
        balance = _student_fee_balance(student)
        if balance > 0:
            item.status = RoleClearance.Status.FLAGGED
            item.remarks = f"Auto-check: outstanding fee balance of KES {balance:,.2f}."
        else:
            item.status = RoleClearance.Status.CLEARED
            item.remarks = "Auto-check: no outstanding fee balance."
            item.cleared_by_name = "System auto-check"
            item.cleared_at = timezone.now()
        item.save()
    elif item.role == RoleClearance.Role.LIBRARIAN:
        unreturned = list(
            Borrowing.objects.filter(
                school=item.session.school, student=student,
                status__in=[Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE],
            ).select_related('book')
        )
        if unreturned:
            titles = ', '.join(b.book.title for b in unreturned[:5])
            if len(unreturned) > 5:
                titles += f" (+{len(unreturned) - 5} more)"
            item.status = RoleClearance.Status.FLAGGED
            item.remarks = f"Auto-check: {len(unreturned)} unreturned book(s): {titles}."
        else:
            item.status = RoleClearance.Status.CLEARED
            item.remarks = "Auto-check: no unreturned library books."
            item.cleared_by_name = "System auto-check"
            item.cleared_at = timezone.now()
        item.save()


def _generate_clearance_items(session, *, extra_department_ids=(), include_roles=(),
                              farm_mode='auto'):
    """Create the checkpoint rows for a new clearance session."""
    school = session.school
    student = session.student
    subject_ids = _student_subject_ids(student)

    # Academic departments whose mapped subjects intersect the student's enrolment.
    for dept in Department.objects.filter(
        school=school, is_active=True, dept_type=Department.DeptType.ACADEMIC
    ).prefetch_related('subjects'):
        dept_subject_ids = set(dept.subjects.values_list('id', flat=True))
        if dept.pk in extra_department_ids or (dept_subject_ids & subject_ids):
            DepartmentalClearance.objects.get_or_create(
                session=session, department=dept, defaults={'school': school}
            )

    # Role checkpoints.
    roles = list(CLEARANCE_ALWAYS_ROLES)
    for role in include_roles:
        if role in CLEARANCE_OPTIONAL_ROLES and role not in roles:
            roles.append(role)

    if farm_mode != 'none':
        farm_dept = Department.objects.filter(
            school=school, role_key=RoleClearance.Role.FARM, is_active=True
        ).first()
        farm_subject_ids = (
            set(farm_dept.subjects.values_list('id', flat=True)) if farm_dept else set()
        )
        if farm_mode == 'all' or (farm_subject_ids & subject_ids):
            roles.append(RoleClearance.Role.FARM)

    for role in roles:
        item, created = RoleClearance.objects.get_or_create(
            session=session, role=role, defaults={'school': school}
        )
        if created:
            _auto_check_role_item(item)

    session.refresh_status()


def _clearance_scope(user):
    """Precomputed sets describing which checkpoints a staff member can sign off."""
    scope = {
        'is_admin': user.role == User.Role.ADMIN,
        'teacher_subject_ids': set(),
        'teacher_stream_ids': set(),
        'teacher_grade_ids': set(),
        'headed_dept_ids': set(),
        'headed_role_keys': set(),
        'class_teacher_stream_id': None,
        'class_teacher_grade_id': None,
        'support_roles': set(),
    }
    tp = getattr(user, 'teacher_profile', None)
    if tp:
        assigns = SubjectAssignment.objects.filter(school=user.school, teacher=tp)
        scope['teacher_subject_ids'] = set(assigns.values_list('subject_id', flat=True))
        scope['teacher_stream_ids'] = set(
            assigns.exclude(stream_id=None).values_list('stream_id', flat=True)
        )
        scope['teacher_grade_ids'] = set(
            assigns.exclude(grade_id=None).values_list('grade_id', flat=True)
        )
        headed = Department.objects.filter(
            school=user.school, head_of_department=tp, is_active=True
        )
        scope['headed_dept_ids'] = set(headed.values_list('id', flat=True))
        scope['headed_role_keys'] = set(
            headed.filter(dept_type=Department.DeptType.OPERATIONAL)
            .exclude(role_key='').values_list('role_key', flat=True)
        )
        if tp.is_class_teacher:
            scope['class_teacher_stream_id'] = tp.assigned_stream_id
            scope['class_teacher_grade_id'] = tp.assigned_grade_id

    sp = getattr(user, 'support_staff_profile', None)
    if sp:
        role_text = (sp.role or '').lower()
        for role_key, keywords in CLEARANCE_ROLE_KEYWORDS.items():
            if any(kw in role_text for kw in keywords):
                scope['support_roles'].add(role_key)
    return scope


def _item_in_scope(scope, item, dept_subject_map=None):
    """Check a precomputed scope against a single checkpoint item."""
    if scope['is_admin']:
        return True
    student = item.session.student

    if isinstance(item, DepartmentalClearance):
        dept = item.department
        if dept.id in scope['headed_dept_ids']:
            return True
        if dept_subject_map is not None:
            dept_subject_ids = dept_subject_map.get(dept.id, set())
        else:
            dept_subject_ids = set(dept.subjects.values_list('id', flat=True))
        if not (dept_subject_ids & scope['teacher_subject_ids']):
            return False
        return (
            student.stream_id in scope['teacher_stream_ids']
            or student.grade_id in scope['teacher_grade_ids']
        )

    # RoleClearance
    if item.role == RoleClearance.Role.CLASS_TEACHER:
        if student.stream_id:
            return scope['class_teacher_stream_id'] == student.stream_id
        return bool(
            scope['class_teacher_grade_id']
            and scope['class_teacher_grade_id'] == student.grade_id
        )
    return (
        item.role in scope['support_roles']
        or item.role in scope['headed_role_keys']
    )


def _user_can_clear(user, item):
    """Single-item permission check used by the update endpoint."""
    return _item_in_scope(_clearance_scope(user), item)


def _worklist_items(user, dept_filter=''):
    """(pending_items, flagged_items, done_items, other_sessions) visible to
    this staff member.

    ``dept_filter`` optionally narrows the list: 'dept-<id>' keeps a
    department's DepartmentalClearance rows plus any RoleClearance rows mapped
    through the department's ``role_key``; 'role-<ROLE>' keeps one role
    checkpoint. While filtered, ``other_sessions`` lists live sessions that
    have no matching checkpoint and the 'done' list is not truncated."""
    school = user.school
    scope = _clearance_scope(user)

    keep_fn = None
    if dept_filter:
        kind, _, key = dept_filter.partition('-')
        if kind == 'dept' and key.isdigit():
            dept_id = int(key)
            role_keys = set(
                Department.objects.filter(pk=dept_id, school=school)
                .exclude(role_key='').values_list('role_key', flat=True)
            )
            keep_fn = lambda i: (
                (isinstance(i, DepartmentalClearance) and i.department_id == dept_id)
                or (isinstance(i, RoleClearance) and i.role in role_keys)
            )
        elif kind == 'role':
            keep_fn = lambda i: isinstance(i, RoleClearance) and i.role == key

    base_sessions = ClearanceSession.objects.filter(
        school=school, is_deleted=False
    ).exclude(status=ClearanceSession.Status.REJECTED)

    dept_items = list(
        DepartmentalClearance.objects.filter(
            school=school, session__in=base_sessions
        ).select_related(
            'session__student__grade', 'session__student__stream', 'department', 'cleared_by'
        ).prefetch_related('department__subjects')
    )
    role_items = list(
        RoleClearance.objects.filter(
            school=school, session__in=base_sessions
        ).select_related('session__student__grade', 'session__student__stream', 'cleared_by')
    )

    dept_subject_map = {}
    dept_ids = {i.department_id for i in dept_items}
    for dept_id, subject_id in Subject.objects.filter(
        school=school, clearance_departments__id__in=dept_ids
    ).values_list('clearance_departments__id', 'id'):
        dept_subject_map.setdefault(dept_id, set()).add(subject_id)

    pending, flagged, done = [], [], []
    matched_session_ids = set()
    for item in dept_items + role_items:
        if not _item_in_scope(scope, item, dept_subject_map):
            continue
        if keep_fn is not None:
            if not keep_fn(item):
                continue
            matched_session_ids.add(item.session_id)
        item.item_label = _clearance_item_label(item)
        item.item_kind = 'dept' if isinstance(item, DepartmentalClearance) else 'role'
        if item.status == item.Status.PENDING:
            pending.append(item)
        elif item.status == item.Status.FLAGGED:
            flagged.append(item)
        else:
            done.append(item)

    done.sort(key=lambda i: i.updated_at, reverse=True)

    other_sessions = []
    if keep_fn is not None:
        other_sessions = list(
            base_sessions.exclude(pk__in=matched_session_ids)
            .select_related('student__grade', 'student__stream')
            .order_by('student__grade__sequence', 'student__first_name',
                      'student__last_name')
        )
        return pending, flagged, done, other_sessions

    return pending, flagged, done[:25], other_sessions


# ------------------------- Admin: dashboard -------------------------

@admin_required
def clearance_dashboard(request):
    """Admin overview of every clearance session with per-student progress."""
    school = request.user.school
    sessions = (
        ClearanceSession.objects
        .filter(school=school, is_deleted=False)
        .select_related('student__grade', 'student__stream', 'initiated_by')
        .prefetch_related('departmental_items', 'role_items')
        .order_by('student__grade__sequence', 'student__first_name', 'student__last_name')
    )

    grade_id = request.GET.get('grade', '').strip()
    status_filter = request.GET.get('status', '').strip().upper()
    reason_filter = request.GET.get('reason', '').strip().upper()

    if grade_id:
        sessions = sessions.filter(student__grade_id=grade_id)
    if status_filter == 'NOT_CLEARED':
        sessions = sessions.exclude(status=ClearanceSession.Status.APPROVED)
    elif status_filter in ClearanceSession.Status.values:
        sessions = sessions.filter(status=status_filter)
    if reason_filter in ClearanceSession.Reason.values:
        sessions = sessions.filter(reason=reason_filter)

    rows = []
    for session in sessions[:500]:
        cleared, flagged, pending, total = session.progress()
        flagged_labels = [
            _clearance_item_label(i)
            for i in session.all_items() if i.status == i.Status.FLAGGED
        ]
        rows.append({
            'session': session,
            'cleared': cleared,
            'flagged': flagged,
            'pending': pending,
            'total': total,
            'pct': round(cleared * 100 / total) if total else 0,
            'flagged_labels': flagged_labels,
        })

    stats = {
        'total': sessions.count(),
        'approved': sessions.filter(status=ClearanceSession.Status.APPROVED).count(),
        'in_progress': sessions.filter(status=ClearanceSession.Status.IN_PROGRESS).count(),
        'pending': sessions.filter(status=ClearanceSession.Status.PENDING).count(),
    }

    return render(request, 'portal/clearance/dashboard.html', {
        'rows': rows,
        'stats': stats,
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'statuses': ClearanceSession.Status.choices,
        'reasons': ClearanceSession.Reason.choices,
        'selected_grade': grade_id,
        'selected_status': status_filter,
        'selected_reason': reason_filter,
        'active': 'clearance',
    })


@admin_required
def initiate_clearance(request):
    """Start clearance sessions for one or many students."""
    school = request.user.school
    active_term = AcademicTerm.objects.filter(school=school, is_active=True).first()

    if request.method == 'POST':
        student_ids = request.POST.getlist('student_ids')
        reason = request.POST.get('reason', ClearanceSession.Reason.GRADUATING)
        if reason not in ClearanceSession.Reason.values:
            reason = ClearanceSession.Reason.GRADUATING
        try:
            academic_year = int(request.POST.get('academic_year') or (active_term.year if active_term else timezone.now().year))
        except (TypeError, ValueError):
            academic_year = timezone.now().year
        term = (request.POST.get('term') or (active_term.name if active_term else '')).strip()[:30]
        include_roles = [r for r in request.POST.getlist('roles') if r in CLEARANCE_OPTIONAL_ROLES]
        farm_mode = request.POST.get('farm_mode', 'auto')
        if farm_mode not in ('auto', 'all', 'none'):
            farm_mode = 'auto'
        extra_department_ids = {
            int(pk) for pk in request.POST.getlist('departments') if str(pk).isdigit()
        }

        students = list(Student.objects.filter(school=school, id__in=student_ids))
        if not students:
            messages.error(request, "Select at least one student to clear.")
            return redirect(request.get_full_path())

        created_count, skipped = 0, 0
        created_sessions = []
        for student in students:
            existing = ClearanceSession.objects.filter(
                school=school, student=student, is_deleted=False
            ).exclude(status=ClearanceSession.Status.REJECTED).first()
            if existing:
                skipped += 1
                continue

            session = ClearanceSession.objects.create(
                school=school,
                student=student,
                academic_year=academic_year,
                term=term,
                reason=reason,
                initiated_by=request.user,
            )
            _generate_clearance_items(
                session,
                extra_department_ids=extra_department_ids,
                include_roles=include_roles,
                farm_mode=farm_mode,
            )
            _audit_clearance(
                request, session,
                f"Session initiated ({session.get_reason_display()}, {academic_year} {term})"
            )
            created_sessions.append(session)
            created_count += 1

        if created_sessions:
            _notify_clearance_initiated(request, created_sessions)

        msg = f"Initiated clearance for {created_count} student(s)."
        if skipped:
            msg += f" {skipped} skipped — already in progress."
        messages.success(request, msg)
        return redirect('portal:clearance_dashboard')

    # GET — student picker filtered by grade/stream
    grade_id = request.GET.get('grade_id', '').strip()
    stream_id = request.GET.get('stream_id', '').strip()
    query = request.GET.get('q', '').strip()

    students = Student.objects.filter(school=school, is_alumni=False).select_related('grade', 'stream')
    if grade_id:
        students = students.filter(grade_id=grade_id)
    if stream_id:
        students = students.filter(stream_id=stream_id)
    if query:
        students = students.filter(
            Q(first_name__icontains=query) | Q(last_name__icontains=query)
            | Q(admission_number__icontains=query)
        )
    students = students.order_by('grade__sequence', 'last_name', 'first_name')[:300]

    # Hide students that already have a live session
    active_session_student_ids = set(
        ClearanceSession.objects.filter(school=school, is_deleted=False)
        .exclude(status=ClearanceSession.Status.REJECTED)
        .values_list('student_id', flat=True)
    )

    streams = StreamDefinition.objects.filter(school=school, grade_id=grade_id) if grade_id else StreamDefinition.objects.none()

    return render(request, 'portal/clearance/initiate.html', {
        'grades': GradeDefinition.objects.filter(school=school).order_by('sequence'),
        'streams': streams,
        'students': students,
        'active_session_student_ids': active_session_student_ids,
        'departments': Department.objects.filter(
            school=school, is_active=True, dept_type=Department.DeptType.ACADEMIC
        ),
        'optional_roles': [(r, RoleClearance.Role(r).label) for r in CLEARANCE_OPTIONAL_ROLES],
        'reasons': ClearanceSession.Reason.choices,
        'active_term': active_term,
        'default_year': active_term.year if active_term else timezone.now().year,
        'selected_grade': grade_id,
        'selected_stream': stream_id,
        'query': query,
        'active': 'clearance',
    })


# ------------------------- Session detail & lifecycle -------------------------

@admin_required
def clearance_session_detail(request, pk):
    session = get_object_or_404(
        ClearanceSession.objects.select_related('student__grade', 'student__stream', 'initiated_by'),
        pk=pk, school=request.user.school, is_deleted=False,
    )
    dept_items = list(
        session.departmental_items
        .select_related('department__head_of_department__user', 'cleared_by')
        .order_by('department__name')
    )
    role_items = sorted(
        session.role_items.select_related('cleared_by'),
        key=lambda i: ROLE_CHECKPOINT_ORDER.index(i.role)
        if i.role in ROLE_CHECKPOINT_ORDER else 99,
    )
    cleared, flagged, pending, total = session.progress()

    # Departments/roles available for manually adding a checkpoint.
    existing_dept_ids = {i.department_id for i in dept_items}
    existing_roles = {i.role for i in role_items}

    return render(request, 'portal/clearance/session_detail.html', {
        'session': session,
        'dept_items': dept_items,
        'role_items': role_items,
        'cleared': cleared,
        'flagged': flagged,
        'pending': pending,
        'total': total,
        'pct': round(cleared * 100 / total) if total else 0,
        'audit_logs': session.clearance_audit_logs.select_related('user')[:50],
        'addable_departments': Department.objects.filter(
            school=request.user.school, is_active=True
        ).exclude(pk__in=existing_dept_ids),
        'addable_roles': [
            (r, RoleClearance.Role(r).label)
            for r in RoleClearance.Role.values if r not in existing_roles
        ],
        'can_delete': session.can_delete,
        'active': 'clearance',
    })


@admin_required
@require_POST
def clearance_add_item(request, pk):
    """Attach an extra checkpoint to an open session (e.g. enable Farm for a student)."""
    session = get_object_or_404(
        ClearanceSession, pk=pk, school=request.user.school, is_deleted=False
    )
    if session.status == ClearanceSession.Status.REJECTED:
        messages.error(request, "This clearance session is rejected — re-open it first.")
        return redirect('portal:clearance_session_detail', pk=pk)

    dept_id = request.POST.get('department_id')
    role = request.POST.get('role')
    item, created = None, False
    if dept_id:
        dept = get_object_or_404(Department, pk=dept_id, school=request.user.school)
        item, created = DepartmentalClearance.objects.get_or_create(
            session=session, department=dept, defaults={'school': session.school}
        )
    elif role in RoleClearance.Role.values:
        item, created = RoleClearance.objects.get_or_create(
            session=session, role=role, defaults={'school': session.school}
        )
        if created:
            _auto_check_role_item(item)

    if item is not None:
        _audit_clearance(request, session, "Checkpoint added", item=item)
        session.refresh_status()
        if created and item.status != item.Status.CLEARED:
            _notify_checkpoint_added(request, item)
        messages.success(request, f"Added checkpoint: {_clearance_item_label(item)}.")
    return redirect('portal:clearance_session_detail', pk=pk)


@admin_required
@require_POST
def clearance_session_delete(request, pk):
    """Soft-delete a session — blocked when financially tied or approved."""
    session = get_object_or_404(
        ClearanceSession, pk=pk, school=request.user.school, is_deleted=False
    )
    if not session.can_delete:
        messages.error(
            request,
            "Cannot delete: this session is approved or has financial sign-off/flags attached."
        )
        return redirect('portal:clearance_session_detail', pk=pk)

    session.is_deleted = True
    session.deleted_at = timezone.now()
    session.deleted_by = request.user
    session.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])
    log_activity(
        request,
        action="Clearance session deleted",
        details=f"Student: {session.student}",
        category='DELETE',
    )
    messages.success(request, f"Clearance session for {session.student} removed.")
    return redirect('portal:clearance_dashboard')


@admin_required
@require_POST
def clearance_session_reject(request, pk):
    session = get_object_or_404(
        ClearanceSession, pk=pk, school=request.user.school, is_deleted=False
    )
    reason = request.POST.get('reason', '').strip()
    if not reason:
        messages.error(request, "A reason is required to reject a clearance.")
        return redirect('portal:clearance_session_detail', pk=pk)

    session.status = ClearanceSession.Status.REJECTED
    session.completed_at = timezone.now()
    session.save(update_fields=['status', 'completed_at'])
    _audit_clearance(request, session, "Session rejected", remarks=reason)
    _notify_clearance(
        request, session,
        f"Clearance rejected: {session.student}",
        f"The clearance for {session.student} ({session.student.admission_number}) was rejected. Reason: {reason}",
    )
    messages.success(request, "Clearance session rejected.")
    return redirect('portal:clearance_session_detail', pk=pk)


@admin_required
@require_POST
def clearance_session_reopen(request, pk):
    session = get_object_or_404(
        ClearanceSession, pk=pk, school=request.user.school, is_deleted=False
    )
    if session.status != ClearanceSession.Status.REJECTED:
        messages.error(request, "Only rejected sessions can be re-opened.")
        return redirect('portal:clearance_session_detail', pk=pk)
    session.status = ClearanceSession.Status.PENDING
    session.completed_at = None
    session.save(update_fields=['status', 'completed_at'])
    session.refresh_status()
    _audit_clearance(request, session, "Session re-opened")
    messages.success(request, "Clearance session re-opened.")
    return redirect('portal:clearance_session_detail', pk=pk)


@admin_required
@require_POST
def clearance_bulk_revert(request):
    """Bulk-revert (soft-delete) sessions picked on the dashboard — for
    clearances that were initiated by mistake. The same guard as single
    deletion applies: approved or finance-tied sessions are skipped."""
    school = request.user.school
    reason = request.POST.get('reason', '').strip()
    session_ids = [pk for pk in request.POST.getlist('session_ids') if pk.isdigit()]

    sessions = ClearanceSession.objects.filter(
        pk__in=session_ids, school=school, is_deleted=False
    ).select_related('student')
    if not sessions:
        messages.error(request, "Select at least one clearance session to revert.")
        return _clearance_back(request)

    reverted, skipped = [], []
    for session in sessions:
        if not session.can_delete:
            skipped.append(str(session.student))
            continue
        _audit_clearance(
            request, session, "Session reverted (bulk)",
            remarks=reason or "Initiated by mistake",
        )
        session.is_deleted = True
        session.deleted_at = timezone.now()
        session.deleted_by = request.user
        session.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])
        reverted.append(str(session.student))

    if reverted:
        messages.success(
            request,
            f"Reverted {len(reverted)} clearance session(s): {', '.join(reverted[:8])}"
            f"{'…' if len(reverted) > 8 else ''}"
        )
    if skipped:
        messages.error(
            request,
            f"{len(skipped)} session(s) could not be reverted — approved or has "
            f"finance sign-off/flags: {', '.join(skipped[:8])}"
            f"{'…' if len(skipped) > 8 else ''}"
        )
    return _clearance_back(request)


# ------------------------- Item sign-off -------------------------

def _get_clearance_item(school, kind, pk):
    if kind == 'dept':
        return get_object_or_404(
            DepartmentalClearance.objects.select_related(
                'session__student', 'department', 'cleared_by'
            ),
            pk=pk, school=school,
        )
    if kind == 'role':
        return get_object_or_404(
            RoleClearance.objects.select_related('session__student', 'cleared_by'),
            pk=pk, school=school,
        )
    return None


def _clearance_back(request, session=None):
    """Redirect to a safe local `next` URL, else the session/worklist."""
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)
    if session is not None and request.user.role == User.Role.ADMIN:
        return redirect('portal:clearance_session_detail', pk=session.pk)
    return redirect('portal:clearance_worklist')


@login_required
@require_POST
def clearance_update_item(request, kind, pk):
    """Sign off, flag, or reset a single checkpoint. Staff act on their own
    items; admins can override an already-actioned item with a reason."""
    school = request.user.school
    ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'

    def respond(ok, msg, session=None, **extra):
        if ajax:
            return JsonResponse(
                {'ok': ok, 'message': msg, **extra},
                status=200 if ok else 400,
            )
        (messages.success if ok else messages.error)(request, msg)
        return _clearance_back(request, session)

    item = _get_clearance_item(school, kind, pk)
    if item is None:
        if ajax:
            return JsonResponse({'ok': False, 'message': 'Unknown clearance item.'}, status=404)
        return HttpResponseForbidden("Unknown clearance item.")

    session = item.session
    if session.is_deleted or session.status == ClearanceSession.Status.REJECTED:
        return respond(False, "This clearance session is no longer active.")

    if not _user_can_clear(request.user, item):
        return respond(False, "Access Denied: this checkpoint is not assigned to you.")

    action = request.POST.get('action', '').strip()
    remarks = request.POST.get('remarks', '').strip()
    override_reason = request.POST.get('override_reason', '').strip()
    is_admin = request.user.role == User.Role.ADMIN

    status_map = {
        'clear': item.Status.CLEARED,
        'flag': item.Status.FLAGGED,
        'reset': item.Status.PENDING,
    }
    if action not in status_map:
        return respond(False, "Invalid action.", session)

    if action == 'flag' and not remarks:
        return respond(False, "A remark is required when flagging a liability.", session)

    # Overriding somebody else's decision requires an audit reason (admin only).
    already_actioned = item.status != item.Status.PENDING and item.cleared_by_id
    if already_actioned and item.cleared_by_id != request.user.pk:
        if not is_admin:
            return respond(False, "This checkpoint was already actioned — ask an admin to override.", session)
        if not override_reason:
            return respond(False, "An override reason is required.", session)

    item.status = status_map[action]
    item.remarks = remarks
    item.cleared_by = request.user
    item.cleared_by_name = request.user.get_full_name() or request.user.username
    item.cleared_at = timezone.now() if action == 'clear' else None
    item.save()

    audit_action = {
        'clear': 'Marked cleared', 'flag': 'Flagged liability', 'reset': 'Reset to pending',
    }[action]
    audit_remarks = remarks
    if already_actioned and override_reason:
        audit_action = f"Override: {audit_action.lower()}"
        audit_remarks = (
            f"{remarks} | Override reason: {override_reason}"
            if remarks else f"Override reason: {override_reason}"
        )
    _audit_clearance(request, session, audit_action, item=item, remarks=audit_remarks)

    was_approved = session.status == ClearanceSession.Status.APPROVED
    session.refresh_status()

    if action == 'flag':
        _notify_clearance(
            request, session,
            f"Clearance flag: {session.student}",
            f"{_clearance_item_label(item)} flagged for {session.student} "
            f"({session.student.admission_number}): {remarks}",
        )
    elif session.status == ClearanceSession.Status.APPROVED and not was_approved:
        _notify_clearance(
            request, session,
            f"Clearance completed: {session.student}",
            f"{session.student} ({session.student.admission_number}) has been cleared by "
            f"all departments and is ready for the final certificate.",
        )

    return respond(
        True, f"{_clearance_item_label(item)} updated.", session,
        action=action, kind=kind, pk=pk, status=item.status,
    )


@login_required
@require_POST
def clearance_bulk_update(request):
    """One-click bulk clearance from the staff worklist."""
    school = request.user.school
    scope = _clearance_scope(request.user)

    refs = request.POST.getlist('items')
    if request.POST.get('all') == '1' and request.user.role == User.Role.ADMIN:
        # Admin "clear all": every pending item visible in the worklist,
        # narrowed by the posted dept filter when present.
        dept_filter = request.POST.get('dept', '').strip()
        if dept_filter.startswith('role-'):
            ok = dept_filter[5:] in RoleClearance.Role.values
        elif dept_filter.startswith('dept-') and dept_filter[5:].isdigit():
            ok = Department.objects.filter(
                school=school, pk=int(dept_filter[5:])).exists()
        else:
            ok = False
        refs = [
            f'{i.item_kind}-{i.pk}'
            for i in _worklist_items(request.user, dept_filter if ok else '')[0]
        ]
    remarks = request.POST.get('remarks', '').strip()
    cleared_count, denied_count = 0, 0
    touched_sessions = set()

    dept_ids = [int(r.split('-', 1)[1]) for r in refs if r.startswith('dept-') and r[5:].isdigit()]
    role_ids = [int(r.split('-', 1)[1]) for r in refs if r.startswith('role-') and r[5:].isdigit()]

    dept_items = DepartmentalClearance.objects.filter(
        pk__in=dept_ids, school=school
    ).select_related('session__student', 'department')
    role_items = RoleClearance.objects.filter(
        pk__in=role_ids, school=school
    ).select_related('session__student')

    dept_subject_map = {}
    d_ids = {i.department_id for i in dept_items}
    for dept_id, subject_id in Subject.objects.filter(
        school=school, clearance_departments__id__in=d_ids
    ).values_list('clearance_departments__id', 'id'):
        dept_subject_map.setdefault(dept_id, set()).add(subject_id)

    for item in list(dept_items) + list(role_items):
        session = item.session
        if session.is_deleted or session.status == ClearanceSession.Status.REJECTED:
            continue
        if item.status == item.Status.CLEARED:
            continue
        if item.status != item.Status.PENDING and item.cleared_by_id \
                and item.cleared_by_id != request.user.pk and not scope['is_admin']:
            denied_count += 1
            continue
        if not _item_in_scope(scope, item, dept_subject_map):
            denied_count += 1
            continue

        item.status = item.Status.CLEARED
        if remarks:
            item.remarks = remarks
        item.cleared_by = request.user
        item.cleared_by_name = request.user.get_full_name() or request.user.username
        item.cleared_at = timezone.now()
        item.save()
        _audit_clearance(request, session, "Bulk marked cleared", item=item, remarks=remarks)
        touched_sessions.add(session.pk)
        cleared_count += 1

    for session in ClearanceSession.objects.filter(pk__in=touched_sessions):
        was_approved = session.status == ClearanceSession.Status.APPROVED
        session.refresh_status()
        if session.status == ClearanceSession.Status.APPROVED and not was_approved:
            _notify_clearance(
                request, session,
                f"Clearance completed: {session.student}",
                f"{session.student} ({session.student.admission_number}) has been cleared by "
                f"all departments and is ready for the final certificate.",
            )

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        if cleared_count:
            msg = f"Cleared {cleared_count} checkpoint(s)."
        elif denied_count:
            msg = f"{denied_count} checkpoint(s) skipped — not assigned to you."
        else:
            msg = "Nothing to clear."
        return JsonResponse({
            'ok': bool(cleared_count) or not denied_count,
            'message': msg,
            'cleared': cleared_count,
            'denied': denied_count,
        })
    if cleared_count:
        messages.success(request, f"Cleared {cleared_count} checkpoint(s).")
    if denied_count:
        messages.error(request, f"{denied_count} checkpoint(s) skipped — not assigned to you.")
    if not cleared_count and not denied_count:
        messages.info(request, "Nothing to clear.")
    return _clearance_back(request)


# ------------------------- Staff worklist -------------------------

@login_required
def clearance_worklist(request):
    """Role-restricted worklist: HODs, subject teachers and support staff see
    only the checkpoints they are responsible for."""
    if request.user.role not in (User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF):
        messages.error(request, "Access Denied: this page is for staff only.")
        return redirect('portal:dashboard')
    if not request.user.school:
        messages.error(request, "Your account is not linked to any school.")
        return redirect('portal:dashboard')

    is_admin = request.user.role == User.Role.ADMIN
    dept_filter = ''
    departments = []
    if is_admin:
        departments = list(Department.objects.filter(school=request.user.school))
        requested = request.GET.get('dept', '').strip()
        valid = (
            {f'dept-{d.pk}' for d in departments}
            | {f'role-{r}' for r in RoleClearance.Role.values}
        )
        if requested in valid:
            dept_filter = requested

    pending, flagged, done, other_sessions = _worklist_items(request.user, dept_filter)

    selected_dept_id, selected_role = None, ''
    if dept_filter.startswith('dept-'):
        selected_dept_id = int(dept_filter[5:])
    elif dept_filter.startswith('role-'):
        selected_role = dept_filter[5:]

    return render(request, 'portal/clearance/worklist.html', {
        'pending_items': pending,
        'flagged_items': flagged,
        'done_items': done,
        'other_sessions': other_sessions,
        'departments': departments,
        'role_choices': RoleClearance.Role.choices,
        'selected_dept_id': selected_dept_id,
        'selected_role': selected_role,
        'dept_filter': dept_filter,
        'active': 'clearance',
    })


# ------------------------- Departments management -------------------------

@admin_required
def clearance_departments(request):
    """Manage clearance departments: assign HODs, map subjects, toggle active."""
    school = request.user.school

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'seed':
            from portal.management.commands.seed_clearance_departments import (
                seed_clearance_departments_for_school,
            )
            created, linked = seed_clearance_departments_for_school(school)
            messages.success(
                request,
                f"Seeded {created} department(s) and linked {linked} subject(s)."
            )
            return redirect('portal:clearance_departments')

        if action == 'add':
            name = request.POST.get('name', '').strip()
            code = request.POST.get('code', '').strip().upper()[:20]
            dept_type = request.POST.get('dept_type', Department.DeptType.ACADEMIC)
            if dept_type not in Department.DeptType.values:
                dept_type = Department.DeptType.ACADEMIC
            if not name or not code:
                messages.error(request, "Name and code are required.")
            elif Department.objects.filter(school=school, code=code).exists():
                messages.error(request, f"A department with code {code} already exists.")
            else:
                Department.objects.create(
                    school=school, name=name, code=code, dept_type=dept_type,
                    role_key=request.POST.get('role_key', '') if dept_type == Department.DeptType.OPERATIONAL else '',
                    is_conditional=bool(request.POST.get('is_conditional')),
                )
                messages.success(request, f"Department '{name}' added.")
            return redirect('portal:clearance_departments')

        if action == 'save':
            dept = get_object_or_404(Department, pk=request.POST.get('dept_id'), school=school)
            dept.name = request.POST.get('name', dept.name).strip() or dept.name
            dept.is_active = bool(request.POST.get('is_active'))
            dept.is_conditional = bool(request.POST.get('is_conditional'))
            head_id = request.POST.get('head_of_department')
            dept.head_of_department = TeacherProfile.objects.filter(
                school=school, pk=head_id
            ).first() if head_id else None
            dept.save()
            subject_ids = [s for s in request.POST.getlist('subjects') if str(s).isdigit()]
            dept.subjects.set(Subject.objects.filter(school=school, pk__in=subject_ids))
            messages.success(request, f"Department '{dept.name}' updated.")
            return redirect('portal:clearance_departments')

        if action == 'delete':
            dept = get_object_or_404(Department, pk=request.POST.get('dept_id'), school=school)
            if dept.clearance_items.exists():
                messages.error(request, f"'{dept.name}' has clearance records — deactivate it instead.")
            else:
                dept.delete()
                messages.success(request, "Department removed.")
            return redirect('portal:clearance_departments')

    departments = Department.objects.filter(school=school).prefetch_related('subjects').select_related('head_of_department')
    return render(request, 'portal/clearance/departments.html', {
        'departments': departments,
        'teachers': TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name'),
        'subjects': Subject.objects.filter(school=school, is_active=True).order_by('name'),
        'role_choices': RoleClearance.Role.choices,
        'active': 'clearance',
    })


# ------------------------- Student / parent read-only view -------------------------

@login_required
def student_clearance_status(request, student_id):
    """Read-only clearance progress for parents (verified link) and staff."""
    student = get_object_or_404(Student, pk=student_id, school=request.user.school)

    if request.user.role == User.Role.PARENT:
        linked = ParentStudentLink.objects.filter(
            parent=request.user, student=student, is_verified=True
        ).exists()
        if not linked:
            messages.error(request, "Access Denied: this student is not linked to your account.")
            return redirect('portal:parent_dashboard')
    elif request.user.role not in (User.Role.ADMIN, User.Role.TEACHER):
        messages.error(request, "Access Denied.")
        return redirect('portal:dashboard')

    sessions = (
        ClearanceSession.objects
        .filter(school=request.user.school, student=student, is_deleted=False)
        .prefetch_related('departmental_items__department', 'role_items', 'departmental_items__cleared_by', 'role_items__cleared_by')
        .order_by('-initiated_at')
    )
    session_rows = []
    for session in sessions:
        cleared, flagged, pending, total = session.progress()
        items = sorted(
            session.all_items(),
            key=lambda i: (0 if isinstance(i, DepartmentalClearance) else 1,
                           _clearance_item_label(i)),
        )
        for i in items:
            i.item_label = _clearance_item_label(i)
        session_rows.append({
            'session': session,
            'items': items,
            'cleared': cleared,
            'flagged': flagged,
            'pending': pending,
            'total': total,
            'pct': round(cleared * 100 / total) if total else 0,
        })

    return render(request, 'portal/clearance/student_status.html', {
        'student': student,
        'session_rows': session_rows,
        'active': 'clearance',
    })


# ------------------------- Printable form & export -------------------------

def _clearance_print_context(request, session):
    """Build the template context for one clearance certificate page."""
    dept_items = list(
        session.departmental_items
        .select_related('department__head_of_department__user', 'cleared_by__teacher_profile')
        .order_by('department__name')
    )
    role_items = sorted(
        session.role_items.select_related('cleared_by__teacher_profile'),
        key=lambda i: ROLE_CHECKPOINT_ORDER.index(i.role)
        if i.role in ROLE_CHECKPOINT_ORDER else 99,
    )
    branding = SchoolBranding.objects.filter(school=request.user.school).first()

    def _signer_signature(item):
        profile = getattr(item.cleared_by, 'teacher_profile', None) if item.cleared_by else None
        return profile.signature if profile and profile.signature else None

    # Flattened print rows with serial numbers and a type flag for the template.
    serial = 0
    for item in role_items:
        serial += 1
        item.serial = serial
        item.is_role = True
        item.print_label = item.get_role_display()
        item.signer_signature = _signer_signature(item)
    for item in dept_items:
        serial += 1
        item.serial = serial
        item.is_role = False
        item.print_label = item.department.name
        item.signer_signature = _signer_signature(item)

    # Prefill the class-teacher sign-off with the student's assigned class
    # teacher (stream first, then grade); fall back to whoever cleared the
    # class-teacher checkpoint.
    student = session.student
    class_teacher = None
    ct_qs = TeacherProfile.objects.filter(school=request.user.school)
    if student.stream_id:
        # Exact stream assignment first, then a grade-level class teacher.
        class_teacher = (
            ct_qs.filter(assigned_stream_id=student.stream_id).first()
            or ct_qs.filter(
                assigned_grade_id=student.grade_id, assigned_stream__isnull=True
            ).first()
        )
    elif student.grade_id:
        class_teacher = ct_qs.filter(assigned_grade_id=student.grade_id).first()

    class_teacher_item = next(
        (i for i in role_items if i.role == RoleClearance.Role.CLASS_TEACHER), None
    )
    if class_teacher:
        class_teacher_name = f"{class_teacher.first_name} {class_teacher.last_name}".strip()
        class_teacher_signature = class_teacher.signature or None
    elif class_teacher_item:
        class_teacher_name = class_teacher_item.cleared_by_name
        class_teacher_signature = _signer_signature(class_teacher_item)
    else:
        class_teacher_name = ''
        class_teacher_signature = None

    return {
        'session': session,
        'dept_items': dept_items,
        'role_items': role_items,
        'print_items': role_items + dept_items,
        'class_teacher_signature': class_teacher_signature,
        'class_teacher_name': class_teacher_name,
        'branding': branding,
        'school': request.user.school,
        'generated_at': timezone.now(),
    }


@staff_required
def clearance_print(request, pk):
    """Printable final clearance certificate / sign-off form."""
    session = get_object_or_404(
        ClearanceSession.objects.select_related('student__grade', 'student__stream', 'initiated_by'),
        pk=pk, school=request.user.school, is_deleted=False,
    )
    return render(request, 'portal/clearance/print_form.html',
                  _clearance_print_context(request, session))


@admin_required
def clearance_certificates_all(request):
    """One printable page per CLEARED (approved) clearance session —
    honors the dashboard's grade/reason filters."""
    school = request.user.school

    sessions = (
        ClearanceSession.objects
        .filter(school=school, is_deleted=False,
                status=ClearanceSession.Status.APPROVED)
        .select_related('student__grade', 'student__stream', 'initiated_by')
        .prefetch_related(
            'departmental_items__department__head_of_department__user',
            'departmental_items__cleared_by__teacher_profile',
            'role_items__cleared_by__teacher_profile',
        )
        .order_by('student__grade__sequence', 'student__last_name', 'student__first_name')
    )
    grade_id = request.GET.get('grade', '').strip()
    reason_filter = request.GET.get('reason', '').strip().upper()
    if grade_id:
        sessions = sessions.filter(student__grade_id=grade_id)
    if reason_filter in ClearanceSession.Reason.values:
        sessions = sessions.filter(reason=reason_filter)

    certs = [
        _clearance_print_context(request, s) for s in sessions[:200]
    ]
    return render(request, 'portal/clearance/print_all.html', {
        'certs': certs,
        'school': school,
        'count': len(certs),
    })


@admin_required
def clearance_export(request):
    """Excel summary of all live clearance sessions."""
    school = request.user.school
    sessions = (
        ClearanceSession.objects
        .filter(school=school, is_deleted=False)
        .select_related('student__grade', 'student__stream', 'initiated_by')
        .prefetch_related('departmental_items__department', 'role_items')
        .order_by('-initiated_at')
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Clearance Summary"
    ws.append([
        'Admission No', 'Student', 'Grade', 'Stream', 'Reason', 'Year', 'Term',
        'Status', 'Cleared', 'Flagged', 'Pending', 'Total Checkpoints',
        'Flagged Items', 'Initiated By', 'Initiated At', 'Completed At',
    ])
    for cell in ws[1]:
        cell.font = openpyxl.styles.Font(bold=True)

    for session in sessions:
        cleared, flagged, pending, total = session.progress()
        flagged_labels = '; '.join(
            _clearance_item_label(i)
            for i in session.all_items() if i.status == i.Status.FLAGGED
        )
        ws.append([
            session.student.admission_number,
            f"{session.student.first_name} {session.student.last_name}",
            session.student.grade.name if session.student.grade else '',
            session.student.stream.name if session.student.stream else '',
            session.get_reason_display(),
            session.academic_year,
            session.term,
            session.get_status_display(),
            cleared, flagged, pending, total,
            flagged_labels,
            _clearance_actor_name(session.initiated_by) if session.initiated_by else '',
            session.initiated_at.strftime('%Y-%m-%d %H:%M') if session.initiated_at else '',
            session.completed_at.strftime('%Y-%m-%d %H:%M') if session.completed_at else '',
        ])

    for i, width in enumerate([14, 24, 10, 8, 12, 8, 10, 12, 8, 8, 9, 10, 45, 24, 17, 17], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    log_activity(request, "Clearance summary exported", category='OTHER')
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="clearance_summary.xlsx"'
    return response


@admin_required
def clearance_print_list(request):
    """Branded printable register of clearance sessions — honours the same
    grade / status / reason filters as the dashboard so admins can print the
    approved (cleared), in-progress, pending or rejected lists."""
    school = request.user.school

    sessions = (
        ClearanceSession.objects
        .filter(school=school, is_deleted=False)
        .select_related('student__grade', 'student__stream', 'initiated_by')
        .prefetch_related('departmental_items__department', 'role_items')
        .order_by('student__grade__sequence', 'student__last_name', 'student__first_name')
    )

    grade_id = request.GET.get('grade', '').strip()
    status_filter = request.GET.get('status', '').strip().upper()
    reason_filter = request.GET.get('reason', '').strip().upper()

    grade_name = ''
    if grade_id:
        sessions = sessions.filter(student__grade_id=grade_id)
        grade = GradeDefinition.objects.filter(school=school, pk=grade_id).first()
        grade_name = grade.name if grade else ''
    if status_filter == 'NOT_CLEARED':
        sessions = sessions.exclude(status=ClearanceSession.Status.APPROVED)
    elif status_filter in ClearanceSession.Status.values:
        sessions = sessions.filter(status=status_filter)
    else:
        status_filter = ''
    if reason_filter in ClearanceSession.Reason.values:
        sessions = sessions.filter(reason=reason_filter)
    else:
        reason_filter = ''

    rows = []
    for session in sessions[:1000]:
        cleared, flagged, pending, total = session.progress()
        flagged_labels = [
            _clearance_item_label(i)
            for i in session.all_items() if i.status == i.Status.FLAGGED
        ]
        rows.append({
            'session': session,
            'cleared': cleared,
            'flagged': flagged,
            'pending': pending,
            'total': total,
            'pct': round(cleared * 100 / total) if total else 0,
            'flagged_labels': flagged_labels,
        })

    filter_desc = []
    filter_desc.append(
        'Not cleared' if status_filter == 'NOT_CLEARED'
        else dict(ClearanceSession.Status.choices).get(status_filter, 'All statuses')
    )
    if grade_name:
        filter_desc.append(grade_name)
    if reason_filter:
        filter_desc.append(dict(ClearanceSession.Reason.choices)[reason_filter])

    return render(request, 'portal/clearance/print_list.html', {
        'rows': rows,
        'branding': SchoolBranding.objects.filter(school=school).first(),
        'school': school,
        'status_filter': status_filter,
        'filter_desc': ' · '.join(filter_desc),
        'generated_at': timezone.now(),
    })


@admin_required
def clearance_pdf(request):
    """Branded PDF register of clearance sessions — same grade / status /
    reason filters as the dashboard (cleared = APPROVED, in progress, etc.)."""
    school = request.user.school
    denied = pdf_gate_school(request)
    if denied:
        return denied

    sessions = (
        ClearanceSession.objects
        .filter(school=school, is_deleted=False)
        .select_related('student__grade', 'student__stream', 'initiated_by')
        .prefetch_related('departmental_items__department', 'role_items')
        .order_by('student__grade__sequence', 'student__last_name', 'student__first_name')
    )

    grade_id = request.GET.get('grade', '').strip()
    status_filter = request.GET.get('status', '').strip().upper()
    reason_filter = request.GET.get('reason', '').strip().upper()

    grade_name = ''
    if grade_id:
        sessions = sessions.filter(student__grade_id=grade_id)
        grade = GradeDefinition.objects.filter(school=school, pk=grade_id).first()
        grade_name = grade.name if grade else ''
    if status_filter == 'NOT_CLEARED':
        sessions = sessions.exclude(status=ClearanceSession.Status.APPROVED)
    elif status_filter in ClearanceSession.Status.values:
        sessions = sessions.filter(status=status_filter)
    else:
        status_filter = ''
    if reason_filter in ClearanceSession.Reason.values:
        sessions = sessions.filter(reason=reason_filter)
    else:
        reason_filter = ''

    filter_desc = [
        'Not cleared' if status_filter == 'NOT_CLEARED'
        else dict(ClearanceSession.Status.choices).get(status_filter, 'All statuses')
    ]
    if grade_name:
        filter_desc.append(grade_name)
    if reason_filter:
        filter_desc.append(dict(ClearanceSession.Reason.choices)[reason_filter])

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import inch
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
        Image as RLImage,
    )
    from reportlab.lib.utils import ImageReader
    from reportlab.lib import colors

    response = HttpResponse(content_type='application/pdf')
    fname_bits = ['clearance', status_filter.lower() or 'all']
    if grade_name:
        fname_bits.append(grade_name.replace(' ', '_'))
    response['Content-Disposition'] = f'attachment; filename="{"_".join(fname_bits)}.pdf"'

    doc = SimpleDocTemplate(
        response, pagesize=landscape(A4),
        rightMargin=0.4 * inch, leftMargin=0.4 * inch,
        topMargin=1.2 * inch, bottomMargin=1.05 * inch,
    )

    st_title = ParagraphStyle('t', fontSize=14, leading=17, alignment=1,
                              fontName='Helvetica-Bold', textColor=colors.HexColor('#0f172a'))
    st_sub = ParagraphStyle('s', fontSize=9, leading=12, alignment=1,
                            textColor=colors.HexColor('#64748b'), spaceAfter=10)
    st_cell = ParagraphStyle('c', fontSize=8, leading=10, textColor=colors.HexColor('#334155'))
    st_head = ParagraphStyle('h', fontSize=7.5, leading=9, textColor=colors.white,
                             fontName='Helvetica-Bold')
    st_sig = ParagraphStyle('sig', fontSize=9, leading=14, textColor=colors.HexColor('#334155'))

    story = [
        Paragraph("Student Clearance Register", st_title),
        Paragraph(
            f"{' · '.join(filter_desc)} &nbsp;·&nbsp; Generated {timezone.now():%d %b %Y %H:%M}",
            st_sub,
        ),
    ]

    status_labels = {
        'APPROVED': 'CLEARED', 'IN_PROGRESS': 'IN PROGRESS',
        'PENDING': 'PENDING', 'REJECTED': 'REJECTED',
    }
    data = [[Paragraph(h, st_head) for h in
             ['#', 'Adm No', 'Student', 'Grade / Stream', 'Reason', 'Progress',
              'Status', 'Flagged Items', 'Initiated', 'Completed']]]
    for idx, session in enumerate(sessions[:1000], 1):
        cleared, flagged, pending, total = session.progress()
        flags = ', '.join(
            _clearance_item_label(i)
            for i in session.all_items() if i.status == i.Status.FLAGGED
        )
        st = session.student
        data.append([
            str(idx),
            Paragraph(st.admission_number or '', st_cell),
            Paragraph(f"<b>{st.first_name} {st.last_name}</b>", st_cell),
            Paragraph(
                (st.grade.name if st.grade else '') +
                (f" · {st.stream.name}" if st.stream else ''), st_cell),
            Paragraph(
                f"{session.get_reason_display()}<br/>{session.academic_year}"
                + (f" · {session.term}" if session.term else ''), st_cell),
            Paragraph(f"{cleared}/{total}", st_cell),
            Paragraph(f"<b>{status_labels.get(session.status, session.status)}</b>", st_cell),
            Paragraph(flags or '—', st_cell),
            Paragraph(session.initiated_at.strftime('%d/%m/%Y'), st_cell),
            Paragraph(
                session.completed_at.strftime('%d/%m/%Y') if session.completed_at else '—',
                st_cell),
        ])

    w = doc.width
    col_widths = [0.3 * inch, 0.75 * inch, 1.5 * inch, 0.95 * inch, 1.15 * inch,
                  0.55 * inch, 0.85 * inch, w - (0.3 + 0.75 + 1.5 + 0.95 + 1.15 + 0.55 + 0.85 + 0.75 + 0.8) * inch,
                  0.75 * inch, 0.8 * inch]
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4f46e5')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(table)

    # Signature block — pinned to the page bottom on the canvas so it never
    # overflows to a trailing page.
    branding = SchoolBranding.objects.filter(school=school).first()

    def _clearance_page(canvas, doc):
        _draw_timetable_branding_header(canvas, doc, school, branding)
        _draw_pdf_signature_footer(
            canvas, doc, branding=branding, user=request.user,
            officer_role="Registrar / Administrator",
        )

    doc.build(
        story,
        onFirstPage=_clearance_page,
        onLaterPages=_clearance_page,
    )
    log_activity(request, "Clearance register PDF generated", category='OTHER')
    return response


# ----------------------------------------------------------------------
# 23. Notifications
# ----------------------------------------------------------------------

@login_required
def notifications_list(request):
    """All notifications for the current user."""
    if not request.user.school_id:
        messages.error(request, "No school context.")
        return redirect('portal:dashboard')
    # Notifications auto-expire after two weeks.
    purge_old_notifications(school=request.user.school, days=14)
    qs = Notification.objects.filter(
        school=request.user.school, recipient=request.user
    ).select_related('actor')
    return render(request, 'portal/notifications.html', {
        'notifications': qs[:200],
        'unread_count': qs.filter(is_read=False).count(),
        'active': 'notifications',
    })


@login_required
def notification_open(request, pk):
    """Mark a notification read and follow its link."""
    n = get_object_or_404(
        Notification, pk=pk, school=request.user.school, recipient=request.user
    )
    if not n.is_read:
        n.is_read = True
        n.save(update_fields=['is_read'])
    if n.link and n.link.startswith('/') and not n.link.startswith('//'):
        return redirect(n.link)
    return redirect('portal:notifications')


@login_required
@require_POST
def notifications_mark_all(request):
    Notification.objects.filter(
        school=request.user.school, recipient=request.user, is_read=False
    ).update(is_read=True)
    return redirect('portal:notifications')


@login_required
@require_POST
def send_teacher_message(request):
    """Admin pushes a one-way message to all teachers or a single teacher."""
    if request.user.role != User.Role.ADMIN:
        messages.error(request, "Access Denied: Only administrators can message teachers.")
        return redirect('portal:dashboard')

    school = request.user.school
    audience = request.POST.get('audience', 'all')
    title = request.POST.get('title', '').strip()
    body = request.POST.get('body', '').strip()

    if not title or not body:
        messages.error(request, "A title and a message are required.")
        return redirect('portal:teacher_list')

    if audience == 'single':
        teacher = get_object_or_404(
            TeacherProfile, pk=request.POST.get('teacher_id'), school=school
        )
        recipients = [teacher]
        label = f"{teacher.first_name} {teacher.last_name}"
    else:
        recipients = TeacherProfile.objects.filter(school=school).select_related('user')
        label = "all teachers"

    count = notify_users(
        school, recipients,
        title=title, body=body,
        kind=Notification.Kind.GENERIC,
        link='/notifications/',
        actor=request.user,
    )
    messages.success(
        request,
        f"Message sent to {label} ({count} notification(s) delivered)."
    )
    log_activity(request, f"Teacher message sent to {label}: {title}", category='OTHER')
    return redirect('portal:teacher_list')


# ======================================================================
# Portal Update Blueprint (update.pdf)
# Library: policy rule engine, holds, renewals, fines -> finance ledger
# Finance: single student ledger, payment fixes, expenses, transport routes
# Timetable: 3-state availability selection mode, extra PDF outputs
# ======================================================================

# ----------------------------------------------------------------------
# Library helpers
# ----------------------------------------------------------------------

def _library_admin_only(request):
    """Return a redirect response when the user may not run the library, else None."""
    if not _library_admin(request.user):
        messages.error(request, "Access Denied: Only administrators or the librarian can access the library.")
        return redirect('portal:dashboard')
    return None


def _student_grade_category(student):
    return getattr(getattr(student, 'grade', None), 'category', None)


def _place_hold(request, book, *, student=None, teacher=None, policy=None):
    """Create a hold queue entry; returns (hold, created)."""
    school = book.school
    existing = Hold.objects.filter(
        school=school, book=book,
        status__in=[Hold.Status.PENDING, Hold.Status.READY],
    )
    existing = existing.filter(student=student) if student else existing.filter(teacher=teacher)
    if existing.exists():
        return existing.first(), False

    policy = policy or (
        BorrowPolicy.for_student(school, student) if student
        else BorrowPolicy.resolve(school, BorrowPolicy.BorrowerType.TEACHER)
    )
    hold = Hold.objects.create(
        school=school, book=book, student=student, teacher=teacher,
        expires_on=timezone.now().date() + timedelta(days=policy.hold_expiry_days),
    )
    log_activity(
        request, f"Hold placed on '{book.title}'",
        details=f"Borrower: {student or teacher} · expires {hold.expires_on}",
        category='CREATE',
    )
    return hold, True


def _promote_next_hold(book):
    """When a copy frees up, mark the longest-waiting PENDING hold READY."""
    if book.available_copies <= 0:
        return
    hold = (Hold.objects.filter(book=book, status=Hold.Status.PENDING)
            .order_by('placed_on').first())
    if not hold:
        return
    policy = (
        BorrowPolicy.for_student(book.school, hold.student) if hold.student_id
        else BorrowPolicy.resolve(book.school, BorrowPolicy.BorrowerType.TEACHER)
    )
    hold.status = Hold.Status.READY
    hold.expires_on = timezone.now().date() + timedelta(days=policy.hold_expiry_days)
    hold.save(update_fields=['status', 'expires_on'])

    recipients = []
    if hold.teacher_id and getattr(hold.teacher, 'user', None):
        recipients.append(hold.teacher.user)
    if hold.student_id:
        recipients += [l.parent for l in hold.student.parent_links.filter(is_verified=True)]
    notify_users(
        book.school, recipients,
        title=f"Reserved book ready: {book.title}",
        body=f"'{book.title}' is ready for pickup until {hold.expires_on:%d %b %Y}.",
        kind=Notification.Kind.GENERIC, link='/library/holds/',
        dedupe_key=f"hold-ready-{hold.pk}",
    )


def _post_fine_to_ledger(borrowing, fine, user):
    """Post a library fine as a debit on the student's fee ledger."""
    days = borrowing.days_overdue()
    return LedgerEntry.post(
        school=borrowing.school, student=borrowing.student,
        kind=LedgerEntry.Kind.FINE, amount=fine.amount,
        description=f"Library fine: '{borrowing.book.title}' ({days} day{'s' if days != 1 else ''} overdue)",
        source=f"fine:{fine.pk}", recorded_by=user,
    )


def _notify_overdue_fine(borrowing, fine):
    """Let linked guardians know a fine was added to the fee ledger."""
    recipients = [
        link.parent for link in
        borrowing.student.parent_links.filter(is_verified=True).select_related('parent')
    ]
    notify_users(
        borrowing.school, recipients,
        title=f"Library fine for {borrowing.student.first_name} {borrowing.student.last_name}",
        body=(f"'{borrowing.book.title}' was returned {borrowing.days_overdue()} day(s) late. "
              f"A fine of KES {fine.amount} has been added to the fee statement."),
        kind=Notification.Kind.GENERIC, link='/parent/dashboard/',
        dedupe_key=f"library-fine-{fine.pk}",
    )


# ----------------------------------------------------------------------
# Library: Borrowing Limits & Policies
# ----------------------------------------------------------------------

@login_required
def borrowing_policies(request):
    """Borrowing Limits and Policies screen: rule editor + configured rules table."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    school = request.user.school

    # L2: seed a default rule per borrower type on first use.
    if not BorrowPolicy.objects.filter(school=school).exists():
        seeded = BorrowPolicy.seed_defaults(school)
        if seeded:
            messages.info(request, f"Loaded {seeded} starter borrowing rules — review and adjust as needed.")

    if request.method == 'POST':
        borrower_type = request.POST.get('borrower_type', BorrowPolicy.BorrowerType.STUDENT)
        grade_category_id = request.POST.get('grade_category') or None
        try:
            policy = BorrowPolicy(
                school=school, borrower_type=borrower_type,
                grade_category_id=grade_category_id,
                max_books=max(0, int(request.POST.get('max_books', 3) or 0)),
                loan_days=max(1, int(request.POST.get('loan_days', 14) or 1)),
                daily_fine=Decimal(request.POST.get('daily_fine', '0') or '0'),
                grace_days=max(0, int(request.POST.get('grace_days', 0) or 0)),
                renewals_allowed=max(0, int(request.POST.get('renewals_allowed', 1) or 0)),
                hold_expiry_days=max(1, int(request.POST.get('hold_expiry_days', 3) or 1)),
            )
            max_fine = (request.POST.get('max_fine') or '').strip()
            policy.max_fine = Decimal(max_fine) if max_fine else None
            policy.full_clean(exclude=['school'])
            # L3: conflict warning when a duplicate scope already exists.
            clash = BorrowPolicy.objects.filter(

                school=school, borrower_type=policy.borrower_type,
                grade_category=policy.grade_category, is_active=True,
            ).first()
            if clash:
                messages.warning(
                    request,
                    f"An active rule already covers {clash}. Deactivate or edit it instead.",
                )
                return redirect('portal:borrowing_policies')
            policy.save()
            log_activity(request, f"Borrowing rule created: {policy}", category='CREATE')
            messages.success(request, "Borrowing rule saved.")
        except (ValueError, TypeError, InvalidOperation) as exc:
            messages.error(request, f"Check the rule values: {exc}")
        except Exception as exc:
            messages.error(request, f"Could not save the rule: {exc}")
        return redirect('portal:borrowing_policies')

    policies = BorrowPolicy.objects.filter(school=school).select_related('grade_category')
    return render(request, 'portal/library/policies.html', {
        'policies': policies,
        'borrower_types': BorrowPolicy.BorrowerType.choices,
        'grade_categories': GradeCategory.objects.all().order_by('name'),
        'system_defaults': {
            'max_books': BorrowPolicy.DEFAULT_MAX_BOOKS,
            'loan_days': BorrowPolicy.DEFAULT_LOAN_DAYS,
            'daily_fine': BorrowPolicy.DEFAULT_DAILY_FINE,
        },
        'library_tab': 'policies',
    })


def _policy_post_fields(policy, post):
    """Apply the shared policy form fields to an instance."""
    policy.borrower_type = post.get('borrower_type', policy.borrower_type)
    policy.grade_category_id = post.get('grade_category') or None
    policy.max_books = max(0, int(post.get('max_books', policy.max_books) or 0))
    policy.loan_days = max(1, int(post.get('loan_days', policy.loan_days) or 1))
    policy.daily_fine = Decimal(post.get('daily_fine', str(policy.daily_fine)) or '0')
    policy.grace_days = max(0, int(post.get('grace_days', policy.grace_days) or 0))
    policy.renewals_allowed = max(0, int(post.get('renewals_allowed', policy.renewals_allowed) or 0))
    policy.hold_expiry_days = max(1, int(post.get('hold_expiry_days', policy.hold_expiry_days) or 1))
    max_fine = (post.get('max_fine') or '').strip()
    policy.max_fine = Decimal(max_fine) if max_fine else None
    return policy


def _parse_int(value, default=0):
    """Int from form input — never raises on junk."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@login_required
def edit_borrow_policy(request, pk):
    denied = _library_admin_only(request)
    if denied:
        return denied
    policy = get_object_or_404(BorrowPolicy, pk=pk, school=request.user.school)
    if request.method == 'POST':
        try:
            _policy_post_fields(policy, request.POST)
            policy.is_active = request.POST.get('is_active', '1') == '1'
            policy.full_clean(exclude=['school'])
            policy.save()
            log_activity(request, f"Borrowing rule updated: {policy}", category='UPDATE')
            messages.success(request, "Rule updated.")
            return redirect('portal:borrowing_policies')
        except (ValueError, TypeError, InvalidOperation) as exc:
            messages.error(request, f"Check the rule values: {exc}")
    return render(request, 'portal/library/policy_edit.html', {
        'policy': policy,
        'borrower_types': BorrowPolicy.BorrowerType.choices,
        'grade_categories': GradeCategory.objects.all().order_by('name'),
        'library_tab': 'policies',
    })


@login_required
@require_POST
def toggle_borrow_policy(request, pk):
    denied = _library_admin_only(request)
    if denied:
        return denied
    policy = get_object_or_404(BorrowPolicy, pk=pk, school=request.user.school)
    policy.is_active = not policy.is_active
    policy.save(update_fields=['is_active'])
    log_activity(
        request,
        f"Borrowing rule {'activated' if policy.is_active else 'deactivated'}: {policy}",
        category='UPDATE',
    )
    messages.success(request, f"Rule {'activated' if policy.is_active else 'deactivated'}.")
    return redirect('portal:borrowing_policies')


@login_required
@require_POST
def duplicate_borrow_policy(request, pk):
    denied = _library_admin_only(request)
    if denied:
        return denied
    policy = get_object_or_404(BorrowPolicy, pk=pk, school=request.user.school)
    policy.pk = None
    policy.is_active = False
    policy.save()
    log_activity(request, f"Borrowing rule duplicated: {policy}", category='CREATE')
    messages.success(request, "Rule duplicated as inactive — edit it, then activate.")
    return redirect('portal:edit_borrow_policy', pk=policy.pk)


@login_required
@require_POST
def delete_borrow_policy(request, pk):
    denied = _library_admin_only(request)
    if denied:
        return denied
    policy = get_object_or_404(BorrowPolicy, pk=pk, school=request.user.school)
    label = str(policy)
    policy.delete()
    log_activity(request, f"Borrowing rule deleted: {label}", category='DELETE')
    messages.success(request, "Rule deleted.")
    return redirect('portal:borrowing_policies')


@login_required
def export_borrow_policies(request):
    """L8: export the policy list as PDF or Excel."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    if (request.GET.get('fmt') or '').lower() == 'pdf':
        denied = pdf_gate_school(request)
        if denied:
            return denied
    school = request.user.school
    policies = BorrowPolicy.objects.filter(school=school).select_related('grade_category')
    fmt = request.GET.get('fmt', 'xlsx').lower()

    headers = ['Borrower type', 'Grade scope', 'Max books', 'Loan days',
               'Daily fine (KES)', 'Grace days', 'Renewals', 'Hold expiry (days)',
               'Max fine (KES)', 'Status']
    rows = [[
        p.get_borrower_type_display(),
        p.grade_category.name if p.grade_category else 'All grades',
        p.max_books, p.loan_days, float(p.daily_fine), p.grace_days,
        p.renewals_allowed, p.hold_expiry_days,
        float(p.max_fine) if p.max_fine is not None else 'Book price',
        'Active' if p.is_active else 'Inactive',
    ] for p in policies]

    log_activity(request, f"Borrowing policies exported ({fmt.upper()})", category='OTHER')

    if fmt == 'pdf':
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
        from reportlab.lib.styles import ParagraphStyle
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="borrowing_policies.pdf"'
        doc = SimpleDocTemplate(response, pagesize=landscape(A4),
                                leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                                topMargin=0.6 * inch, bottomMargin=0.5 * inch)
        title_style = ParagraphStyle('t', fontSize=14, fontName='Helvetica-Bold', spaceAfter=8)
        sub_style = ParagraphStyle('s', fontSize=9, textColor=colors.HexColor('#64748b'), spaceAfter=10)
        story = [
            Paragraph(f"{school.name} — Borrowing Limits and Policies", title_style),
            Paragraph(f"Generated {timezone.now():%d/%m/%Y %H:%M} · Mwalimu Ease", sub_style),
            Table([headers] + rows, repeatRows=1, style=TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f1f5f9')]),
                ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ])),
        ]
        doc.build(story)
        return response

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Borrowing Policies'
    ws.append([f"{school.name} — Borrowing Limits and Policies"])
    ws.append([f"Generated {timezone.now():%d/%m/%Y %H:%M}"])
    ws.append(headers)
    for row in rows:
        ws.append(row)
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="borrowing_policies.xlsx"'
    wb.save(response)
    return response


# ----------------------------------------------------------------------
# Library: Holds, renewals, fines
# ----------------------------------------------------------------------

@login_required
def library_holds(request):
    """Hold queue: list, place, and expire stale holds."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    school = request.user.school

    # Expire stale READY holds.
    Hold.objects.filter(
        school=school, status=Hold.Status.READY, expires_on__lt=timezone.now().date(),
    ).update(status=Hold.Status.EXPIRED)

    if request.method == 'POST':
        book = get_object_or_404(Book, pk=request.POST.get('book'), school=school)
        borrower_type = request.POST.get('borrower_type')
        borrower_id = request.POST.get('borrower_id')
        student = teacher = None
        if borrower_type == 'student':
            student = get_object_or_404(Student, pk=borrower_id, school=school)
        elif borrower_type == 'teacher':
            teacher = get_object_or_404(TeacherProfile, pk=borrower_id, school=school)
        if student or teacher:
            hold, created = _place_hold(request, book, student=student, teacher=teacher)
            messages.success(request, "Hold placed." if created else "This borrower already has an open hold on that book.")
        else:
            messages.error(request, "Choose a book and a borrower.")
        return redirect('portal:library_holds')

    holds = (Hold.objects.filter(school=school)
             .select_related('book', 'student', 'teacher').order_by('-placed_on'))
    return render(request, 'portal/library/holds.html', {
        'holds': holds,
        'books': Book.objects.filter(school=school).order_by('title'),
        'students': Student.objects.filter(school=school, is_alumni=False).order_by('first_name'),
        'teachers': TeacherProfile.objects.filter(school=school).order_by('first_name'),
        'library_tab': 'holds',
    })


@login_required
@require_POST
def cancel_hold(request, pk):
    denied = _library_admin_only(request)
    if denied:
        return denied
    hold = get_object_or_404(Hold, pk=pk, school=request.user.school)
    if hold.status in (Hold.Status.PENDING, Hold.Status.READY):
        hold.status = Hold.Status.CANCELLED
        hold.save(update_fields=['status'])
        log_activity(request, f"Hold cancelled on '{hold.book.title}'", category='UPDATE')
        messages.success(request, "Hold cancelled.")
    return redirect('portal:library_holds')


@login_required
@require_POST
def fulfil_hold(request, pk):
    """Mark a READY hold as fulfilled (the book was issued)."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    hold = get_object_or_404(Hold, pk=pk, school=request.user.school)
    hold.status = Hold.Status.FULFILLED
    hold.save(update_fields=['status'])
    log_activity(request, f"Hold fulfilled on '{hold.book.title}'", category='UPDATE')
    messages.success(request, "Hold marked as fulfilled.")
    return redirect('portal:library_holds')


@login_required
@require_POST
def renew_borrowing(request, pk):
    """Renew a loan — extends the due date by the policy's loan days."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    borrowing = get_object_or_404(Borrowing, pk=pk, school=request.user.school)
    if not borrowing.can_renew():
        messages.error(request, "This loan cannot be renewed (limit reached or already returned).")
        return redirect('portal:borrowing_list')
    policy = borrowing.policy()
    borrowing.due_date = max(borrowing.due_date, timezone.now().date()) + timedelta(days=policy.loan_days)
    borrowing.renewals_used += 1
    if borrowing.status == Borrowing.Status.OVERDUE:
        borrowing.status = Borrowing.Status.ISSUED
    borrowing.save(update_fields=['due_date', 'renewals_used', 'status'])
    log_activity(
        request, f"Renewed '{borrowing.book.title}' for {borrowing.borrower}",
        details=f"New due date {borrowing.due_date}", category='UPDATE',
    )
    messages.success(request, f"Renewed until {borrowing.due_date:%d %b %Y}.")
    return redirect('portal:borrowing_list')


@login_required
def library_fines(request):
    """Fines list: pending, posted and waived."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    school = request.user.school
    fines = (Fine.objects.filter(school=school)
             .select_related('borrowing__book', 'borrowing__student', 'borrowing__teacher',
                             'waived_by', 'ledger_entry')
             .order_by('-created_at'))
    totals = fines.aggregate(
        pending=Sum('amount', filter=Q(status=Fine.Status.PENDING)),
        posted=Sum('amount', filter=Q(status=Fine.Status.POSTED)),
        waived=Sum('amount', filter=Q(status=Fine.Status.WAIVED)),
    )
    return render(request, 'portal/library/fines.html', {
        'fines': fines,
        'totals': totals,
        'library_tab': 'fines',
    })


@login_required
@require_POST
def waive_fine(request, pk):
    """Waive a fine — requires a reason (blueprint: waive-with-reason)."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    fine = get_object_or_404(Fine, pk=pk, school=request.user.school)
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, "A reason is required to waive a fine.")
        return redirect('portal:library_fines')
    if fine.status == Fine.Status.WAIVED:
        messages.info(request, "This fine is already waived.")
        return redirect('portal:library_fines')
    with transaction.atomic():
        if fine.ledger_entry_id:
            # Reverse the posted ledger charge so the statement stays correct.
            LedgerEntry.post(
                school=fine.school, student=fine.borrowing.student,
                kind=LedgerEntry.Kind.WAIVER, amount=fine.amount,
                description=f"Fine waived: {reason}",
                source=f"fine:{fine.pk}:waiver", recorded_by=request.user,
            )
        fine.status = Fine.Status.WAIVED
        fine.reason = reason
        fine.waived_by = request.user
        fine.save(update_fields=['status', 'reason', 'waived_by'])
    log_activity(request, f"Fine waived ({fine.amount}) — {reason}", category='UPDATE')
    messages.success(request, "Fine waived.")
    return redirect('portal:library_fines')


@login_required
@require_POST
def post_fine(request, pk):
    """Manually post a pending student fine to the fee ledger."""
    denied = _library_admin_only(request)
    if denied:
        return denied
    fine = get_object_or_404(Fine, pk=pk, school=request.user.school)
    if fine.status != Fine.Status.PENDING:
        messages.info(request, "Only pending fines can be posted.")
        return redirect('portal:library_fines')
    if not fine.borrowing.student_id:
        messages.error(request, "Only student fines post to the fee ledger.")
        return redirect('portal:library_fines')
    entry = _post_fine_to_ledger(fine.borrowing, fine, request.user)
    fine.status = Fine.Status.POSTED
    fine.ledger_entry = entry
    fine.save(update_fields=['status', 'ledger_entry'])
    _notify_overdue_fine(fine.borrowing, fine)
    log_activity(request, f"Fine posted to ledger ({fine.amount})", category='UPDATE')
    messages.success(request, "Fine posted to the student fee ledger.")
    return redirect('portal:library_fines')


# ----------------------------------------------------------------------
# Timetable: 3-state availability selection mode (teacher / class / subject)
# ----------------------------------------------------------------------

def _availability_entities(school, entity_type):
    """Choices shown in the selection-mode entity picker."""
    if entity_type == Availability.EntityType.TEACHER:
        return [
            {'id': t.id, 'label': f"{t.first_name} {t.last_name}", 'stage': t.assigned_level or ''}
            for t in TeacherProfile.objects.filter(school=school).order_by('first_name', 'last_name')
        ]
    if entity_type == Availability.EntityType.STREAM:
        return [
            {'id': s.id, 'label': f"{s.grade.name} - {s.name}"}
            for s in StreamDefinition.objects.filter(school=school).select_related('grade')
            .order_by('grade__sequence', 'name')
        ]
    if entity_type == Availability.EntityType.SUBJECT:
        return [
            {'id': s.id, 'label': s.name}
            for s in Subject.objects.filter(school=school).order_by('name')
        ]
    return []


def _availability_cells(school, entity_type, entity_id, days, periods):
    """{day: {period_id: state}} map plus placed-lesson markers for the grid."""
    kw = {}
    if entity_type == Availability.EntityType.TEACHER:
        kw['teacher_id'] = entity_id
    elif entity_type == Availability.EntityType.STREAM:
        kw['stream_id'] = entity_id
    elif entity_type == Availability.EntityType.SUBJECT:
        kw['subject_id'] = entity_id

    states = {}
    for av in Availability.objects.filter(school=school, entity_type=entity_type, **kw):
        states.setdefault(av.day, {})[av.period_id] = av.state

    # Legacy teacher unavailability rows merge in as hard blocks.
    if entity_type == Availability.EntityType.TEACHER:
        for av in TeacherAvailability.objects.filter(school=school, teacher_id=entity_id):
            existing = states.get(av.day, {}).get(av.period_id)
            if existing is None or av.state == AvailabilityState.NOT_AVAILABLE:
                states.setdefault(av.day, {})[av.period_id] = (
                    AvailabilityState.NOT_AVAILABLE if av.state == AvailabilityState.NOT_AVAILABLE
                    else existing
                )

    # Grey cells: lessons already placed in the latest batch for this entity.
    placed = set()
    batch = (TimetableBatch.objects.filter(school=school)
             .order_by('-generated_at').first())
    if batch and entity_id:
        entries = TimetableEntry.objects.filter(school=school, batch=batch)
        if entity_type == Availability.EntityType.TEACHER:
            entries = entries.filter(assignment__teacher_id=entity_id)
        elif entity_type == Availability.EntityType.STREAM:
            entries = entries.filter(stream_id=entity_id)
        elif entity_type == Availability.EntityType.SUBJECT:
            entries = entries.filter(assignment__subject_id=entity_id)
        else:
            entries = entries.none()
        placed = {(e.day, e.period_id) for e in entries}

    grid = []
    for day_value, day_label in Day.choices:
        row = []
        for p in periods:
            state = states.get(day_value, {}).get(p.id)
            row.append({
                'period_id': p.id,
                'state': state or '',
                'placed': (day_value, p.id) in placed,
            })
        grid.append({'day': day_value, 'label': day_label, 'cells': row})
    return grid


@admin_required
def availability_grid(request):
    """Selection mode: three-state grid for teacher, class or subject."""
    school = request.user.school
    entity_type = request.GET.get('type', Availability.EntityType.TEACHER)
    if entity_type not in dict(Availability.EntityType.choices):
        entity_type = Availability.EntityType.TEACHER

    entities = _availability_entities(school, entity_type)
    try:
        entity_id = int(request.GET.get('entity') or (entities[0]['id'] if entities else 0))
    except (TypeError, ValueError):
        entity_id = entities[0]['id'] if entities else 0

    stage = request.GET.get('stage', LearningStage.PRIMARY)
    if stage not in dict(LearningStage.choices):
        stage = LearningStage.PRIMARY
    periods = list(Period.objects.filter(
        school=school, learning_stage=stage, kind=Period.Kind.LESSON,
    ).order_by('period_group', 'sequence', 'start_time'))

    stream_options = []
    selected_stream_id = None
    if entity_type == Availability.EntityType.SUBJECT:
        stream_options = _availability_entities(school, Availability.EntityType.STREAM)
        try:
            selected_stream_id = int(request.GET.get('stream') or 0) or None
        except (TypeError, ValueError):
            selected_stream_id = None

    grid = _availability_cells(school, entity_type, entity_id, Day.choices, periods) if entity_id else []
    if entity_type == Availability.EntityType.SUBJECT and selected_stream_id:
        # subject rows may additionally be scoped to a stream
        scoped = _availability_cells_for_subject_stream(school, entity_id, int(selected_stream_id), periods)
        for row, srow in zip(grid, scoped):
            for cell, scell in zip(row['cells'], srow['cells']):
                if scell.get('state'):
                    cell['state'] = scell['state']

    # "Set for more": multi-select targets of the same entity type.
    copy_targets = [e for e in entities if e['id'] != entity_id]

    return render(request, 'portal/timetable/availability.html', {
        'entity_type': entity_type,
        'entity_types': Availability.EntityType.choices,
        'entities': entities,
        'entity_id': entity_id,
        'entity_label': next((e['label'] for e in entities if e['id'] == entity_id), ''),
        'stage': stage,
        'stages': LearningStage.choices,
        'days': Day.choices,
        'periods': periods,
        'grid': grid,
        'copy_targets': copy_targets,
        'stream_options': stream_options,
        'selected_stream_id': selected_stream_id,
        'states': AvailabilityState.choices,
    })


def _availability_cells_for_subject_stream(school, subject_id, stream_id, periods):
    rows = []
    qs = Availability.objects.filter(
        school=school, entity_type=Availability.EntityType.SUBJECT,
        subject_id=subject_id, stream_id=stream_id,
    )
    states = {}
    for av in qs:
        states.setdefault(av.day, {})[av.period_id] = av.state
    for day_value, _ in Day.choices:
        rows.append({'cells': [
            {'period_id': p.id, 'state': states.get(day_value, {}).get(p.id) or ''}
            for p in periods
        ]})
    return rows


def _availability_scope_kwargs(entity_type, entity_id, stream_id=None):
    if entity_type == Availability.EntityType.TEACHER:
        return {'teacher_id': entity_id, 'stream_id': None, 'subject_id': None}
    if entity_type == Availability.EntityType.STREAM:
        return {'teacher_id': None, 'stream_id': entity_id, 'subject_id': None}
    return {'teacher_id': None, 'stream_id': stream_id, 'subject_id': entity_id}


@admin_required
@require_POST
def availability_save(request):
    """Save the selection-mode grid. Payload: entity_type, entity_id,
    [stream_id], and cells as <day>_<period_id> = A/C/N ('' clears the cell)."""
    school = request.user.school
    entity_type = request.POST.get('entity_type')
    if entity_type not in dict(Availability.EntityType.choices):
        messages.error(request, "Unknown availability type.")
        return redirect('portal:availability_grid')
    try:
        entity_id = int(request.POST.get('entity_id'))
    except (TypeError, ValueError):
        messages.error(request, "Pick an item to edit first.")
        return redirect('portal:availability_grid')
    stream_id = request.POST.get('stream_id') or None

    scope = _availability_scope_kwargs(entity_type, entity_id, stream_id=int(stream_id) if stream_id else None)

    saved = cleared = 0
    for key, value in request.POST.items():
        if not key.startswith('cell_'):
            continue
        try:
            _, day, period_id = key.split('_')
            period = Period.objects.get(pk=int(period_id), school=school)
        except (ValueError, Period.DoesNotExist):
            continue
        state = value if value in dict(AvailabilityState.choices) else ''
        qs = Availability.objects.filter(
            school=school, entity_type=entity_type, day=day, period=period, **scope,
        )
        if state:
            qs2 = Availability.objects.filter(
                school=school, entity_type=entity_type, day=day, period=period, **scope,
            )
            obj = qs2.first()
            if obj:
                if obj.state != state:
                    obj.state = state
                    obj.save(update_fields=['state'])
                saved += 1
            else:
                Availability.objects.create(
                    school=school, entity_type=entity_type, day=day,
                    period=period, state=state, **scope,
                )
                saved += 1
        else:
            cleared += qs.delete()[0]

        # Keep the legacy teacher-unavailability table in step so the old
        # settings screen and generator stay consistent.
        if entity_type == Availability.EntityType.TEACHER:
            if state:
                TeacherAvailability.objects.update_or_create(
                    school=school, teacher_id=entity_id, day=day, period=period,
                    defaults={'state': state},
                )
            else:
                TeacherAvailability.objects.filter(
                    school=school, teacher_id=entity_id, day=day, period=period,
                ).delete()

    log_activity(
        request,
        f"Availability saved for {entity_type.lower()} #{entity_id}",
        details=f"{saved} cell(s) set, {cleared} cleared", category='UPDATE',
    )
    messages.success(request, "Availability saved.")
    query = f"type={entity_type}&entity={entity_id}&stage={request.POST.get('stage', LearningStage.PRIMARY)}"
    if stream_id:
        query += f"&stream={stream_id}"
    return redirect(f"{reverse('portal:availability_grid')}?{query}")


@admin_required
@require_POST
def availability_copy(request):
    """"Set for more": copy the source entity's cell pattern to other entities."""
    school = request.user.school
    entity_type = request.POST.get('entity_type')
    if entity_type not in dict(Availability.EntityType.choices):
        messages.error(request, "Unknown availability type.")
        return redirect('portal:availability_grid')
    try:
        source_id = int(request.POST.get('entity_id'))
    except (TypeError, ValueError):
        messages.error(request, "Pick a source first.")
        return redirect('portal:availability_grid')
    target_ids = [int(t) for t in request.POST.getlist('targets') if t.isdigit()]
    stream_id = request.POST.get('stream_id') or None

    source_scope = _availability_scope_kwargs(
        entity_type, source_id, stream_id=int(stream_id) if stream_id else None)
    source_cells = list(Availability.objects.filter(
        school=school, entity_type=entity_type, **source_scope))
    if entity_type == Availability.EntityType.TEACHER:
        # merge in legacy rows so the copied pattern is complete
        covered = {(c.day, c.period_id) for c in source_cells}
        for av in TeacherAvailability.objects.filter(school=school, teacher_id=source_id):
            if (av.day, av.period_id) not in covered:
                source_cells.append(SimpleNamespace(
                    day=av.day, period_id=av.period_id, state=av.state,
                ))

    copied = 0
    for target_id in target_ids:
        scope = _availability_scope_kwargs(
            entity_type, target_id, stream_id=int(stream_id) if stream_id else None)
        for cell in source_cells:
            Availability.objects.update_or_create(
                school=school, entity_type=entity_type, day=cell.day,
                period_id=cell.period_id,
                defaults={'state': cell.state}, **scope,
            )
            if entity_type == Availability.EntityType.TEACHER:
                TeacherAvailability.objects.update_or_create(
                    school=school, teacher_id=target_id, day=cell.day,
                    period_id=cell.period_id, defaults={'state': cell.state},
                )
            copied += 1

    log_activity(
        request,
        f"Availability pattern copied to {len(target_ids)} {entity_type.lower()}(s)",
        details=f"{copied} cells written", category='UPDATE',
    )
    messages.success(request, f"Pattern copied to {len(target_ids)} item{'s' if len(target_ids) != 1 else ''}.")
    query = f"type={entity_type}&entity={source_id}&stage={request.POST.get('stage', LearningStage.PRIMARY)}"
    if stream_id:
        query += f"&stream={stream_id}"
    return redirect(f"{reverse('portal:availability_grid')}?{query}")


# ----------------------------------------------------------------------
# Timetable: subject timetable + extra PDF outputs (lesson grid, subject,
# matrix & constraints)
# ----------------------------------------------------------------------

def _subject_entries(school, batch, subject):
    return (TimetableEntry.objects.filter(school=school, batch=batch)
            .filter(Q(assignment__subject=subject) | Q(elective_group__subjects__subject=subject))
            .select_related('period', 'assignment__teacher', 'assignment__subject',
                            'room', 'stream__grade', 'grade', 'elective_group')
            .prefetch_related('elective_group__subjects__subject',
                              'elective_group__subjects__teacher')
            .distinct())


@admin_required
def timetable_subject(request, subject_id):
    """Subject timetable: which teachers/classes hold this subject per slot."""
    school = request.user.school
    subject = get_object_or_404(Subject, pk=subject_id, school=school)
    batch = _get_visible_timetable_batch(
        school, request.user, request.GET.get('batch_id'))
    subjects = Subject.objects.filter(school=school).order_by('name')
    if not batch:
        return render(request, 'portal/timetable/subject.html', {
            'subject': subject, 'subjects': subjects, 'no_timetable': True,
        })

    periods = list(Period.objects.filter(
        school=school, learning_stage=batch.learning_stage,
        kind=Period.Kind.LESSON,
    ).order_by('sequence', 'start_time'))
    entries = list(_subject_entries(school, batch, subject))
    by_slot = defaultdict(list)
    for e in entries:
        by_slot[(e.day, e.period_id)].append(e)

    grid = []
    for p in periods:
        cells = []
        for day_value, _ in Day.choices:
            slot_entries = by_slot.get((day_value, p.id), [])
            cells.append({
                'entries': slot_entries,
                'parallel': len(slot_entries),
            })
        grid.append({'period': p, 'cells': cells})

    teacher_counter = Counter(e.teacher_label for e in entries)
    return render(request, 'portal/timetable/subject.html', {
        'subject': subject,
        'subjects': subjects,
        'batch': batch,
        'periods': periods,
        'days': Day.choices,
        'grid': grid,
        'teacher_counts': sorted(teacher_counter.items()),
        'total_lessons': len(entries),
    })


@staff_required
def download_subject_timetable_pdf(request, subject_id):
    """PDF D: one page per subject — parallel count, teachers, classes per slot."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    subject = get_object_or_404(Subject, pk=subject_id, school=school)
    batch = _get_visible_timetable_batch(school, request.user, request.GET.get('batch_id'))
    if not batch:
        messages.error(request, "No timetable generated yet.")
        return redirect('portal:timetable_subject', subject_id=subject.id)
    mode = request.GET.get('mode', 'color').lower()

    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import ParagraphStyle

    periods = list(Period.objects.filter(
        school=school, learning_stage=batch.learning_stage,
        kind=Period.Kind.LESSON,
    ).order_by('sequence', 'start_time'))
    entries = list(_subject_entries(school, batch, subject))
    by_slot = defaultdict(list)
    for e in entries:
        by_slot[(e.day, e.period_id)].append(e)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Timetable_{subject.name}_{batch.academic_term.name}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    doc = SimpleDocTemplate(response, pagesize=landscape(A4),
                            rightMargin=0.4 * inch, leftMargin=0.4 * inch,
                            topMargin=1.2 * inch, bottomMargin=1.05 * inch)

    head = ParagraphStyle('h', fontSize=10, textColor=colors.white, alignment=1, fontName='Helvetica-Bold')
    cell = ParagraphStyle('c', fontSize=8, leading=10, alignment=1)
    day_style = ParagraphStyle('d', fontSize=10, fontName='Helvetica-Bold', alignment=1)
    title_style = ParagraphStyle('t', fontSize=16, fontName='Helvetica-Bold', alignment=1)
    sub_style = ParagraphStyle('s', fontSize=9, textColor=colors.HexColor('#64748b'), alignment=1, spaceAfter=8)

    story = [
        Paragraph(f"Timetable: {subject.name}", title_style),
        Paragraph(f"{batch.academic_term.name} {batch.academic_term.year} · {len(entries)} lessons/week", sub_style),
    ]
    data = [[Paragraph('Period', head)] + [Paragraph(d, head) for d, _ in Day.choices]]
    for p in periods:
        row = [Paragraph(f"<b>{p.name}</b><br/><font size='6'>{p.start_time:%H:%M}-{p.end_time:%H:%M}</font>", cell)]
        for day_value, _ in Day.choices:
            slot = by_slot.get((day_value, p.id), [])
            if slot:
                lines = []
                for e in slot:
                    klass = (f"{e.grade.name} - {e.stream.name}" if e.stream else e.grade.name) if e.grade else ''
                    lines.append(f"<b>{klass}</b><br/>{e.teacher_label}")
                prefix = f"<font size='6'>x{len(slot)}</font><br/>" if len(slot) > 1 else ''
                row.append(Paragraph(prefix + '<br/>'.join(lines), cell))
            else:
                row.append('')
        data.append(row)
    col_width = (doc.width - 0.9 * inch) / len(Day.choices)
    table = Table(data, colWidths=[0.9 * inch] + [col_width] * len(Day.choices), repeatRows=1)
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]
    if mode == 'bw':
        style.append(('BACKGROUND', (0, 1), (-1, -1), colors.white))
    table.setStyle(TableStyle(style))
    story.append(table)

    teacher_counter = Counter(e.teacher_label for e in entries)
    if teacher_counter:
        story.append(Spacer(1, 10))
        story.append(Paragraph(
            " · ".join(f"{name}: {count} lesson{'s' if count != 1 else ''}" for name, count in sorted(teacher_counter.items())),
            ParagraphStyle('sum', fontSize=9, textColor=colors.HexColor('#334155')),
        ))

    branding = SchoolBranding.objects.filter(school=school).first()
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@staff_required
def download_lesson_grid_pdf(request):
    """PDF A: blank lesson-grid template — days x periods with times, for printing."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school
    stage = request.GET.get('stage', LearningStage.PRIMARY)
    if stage not in dict(LearningStage.choices):
        stage = LearningStage.PRIMARY
    period_group = request.GET.get('group', 'default')
    periods = list(Period.objects.filter(
        school=school, learning_stage=stage, period_group=period_group,
    ).order_by('sequence', 'start_time'))

    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
    from reportlab.lib.styles import ParagraphStyle

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="Lesson_Grid_{stage}.pdf"'
    doc = SimpleDocTemplate(response, pagesize=landscape(A4),
                            rightMargin=0.4 * inch, leftMargin=0.4 * inch,
                            topMargin=1.2 * inch, bottomMargin=1.05 * inch)
    head = ParagraphStyle('h', fontSize=9, textColor=colors.white, alignment=1, fontName='Helvetica-Bold')
    brk = ParagraphStyle('b', fontSize=7, textColor=colors.HexColor('#64748b'), alignment=1, fontName='Helvetica-Bold')
    day_style = ParagraphStyle('d', fontSize=10, fontName='Helvetica-Bold', alignment=1)
    title_style = ParagraphStyle('t', fontSize=16, fontName='Helvetica-Bold', alignment=1)
    sub_style = ParagraphStyle('s', fontSize=9, textColor=colors.HexColor('#64748b'), alignment=1, spaceAfter=8)

    story = [
        Paragraph("Lesson Grid", title_style),
        Paragraph(f"{dict(LearningStage.choices).get(stage, stage)} · {period_group} day structure", sub_style),
    ]
    header = [Paragraph('Day', head)]
    spans = []
    bgs = []
    for col, p in enumerate(periods, start=1):
        if p.kind != Period.Kind.LESSON:
            header.append(Paragraph('<br/>'.join(p.name), brk))
            spans.append(('SPAN', (col, 1), (col, len(Day.choices))))
            bgs.append(('BACKGROUND', (col, 1), (col, len(Day.choices)), colors.HexColor('#f1f5f9')))
        else:
            label = p.name if p.period_no is None else f"P{p.period_no}"
            header.append(Paragraph(f"<b>{label}</b><br/><font size='6'>{p.start_time:%H:%M}-{p.end_time:%H:%M}</font>", head))
    data = [header]
    for day_value, day_label in Day.choices:
        row = [Paragraph(day_label, day_style)] + [''] * len(periods)
        data.append(row)
    day_width = 0.8 * inch
    break_cols = sum(1 for p in periods if p.kind != Period.Kind.LESSON)
    lesson_width = (doc.width - day_width - break_cols * 0.4 * inch) / max(len(periods) - break_cols, 1)
    col_widths = [day_width] + [0.4 * inch if p.kind != Period.Kind.LESSON else lesson_width for p in periods]
    table = Table(data, colWidths=col_widths, rowHeights=[0.55 * inch] + [0.6 * inch] * len(Day.choices))
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ] + spans + bgs))
    story.append(table)
    branding = SchoolBranding.objects.filter(school=school).first()
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


@admin_required
def download_matrix_pdf(request):
    """PDF E: lessons-per-week matrix + subject-teacher assignments +
    constraint summary."""
    paywall = _timetable_pdf_paywall(request)
    if paywall:
        return paywall
    school = request.user.school

    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
    from reportlab.lib.styles import ParagraphStyle

    stage = request.GET.get('stage', LearningStage.PRIMARY)
    if stage not in dict(LearningStage.choices):
        stage = LearningStage.PRIMARY
    lesson_count = Period.objects.filter(
        school=school, learning_stage=stage, kind=Period.Kind.LESSON).count()
    free_slots = lesson_count * len(Day.choices)

    assignments = list(
        SubjectAssignment.objects.filter(school=school, stream__isnull=False)
        .select_related('subject', 'stream__grade', 'teacher')
        .order_by('stream__grade__sequence', 'stream__name', 'subject__name'))
    assignments = [a for a in assignments if _effective_learning_stage(a.stream.grade) == stage]

    subjects = sorted({a.subject.name for a in assignments})
    streams = []
    for a in assignments:
        if a.stream not in streams:
            streams.append(a.stream)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="Matrix_Constraints_{stage}.pdf"'
    doc = SimpleDocTemplate(response, pagesize=landscape(A4),
                            rightMargin=0.4 * inch, leftMargin=0.4 * inch,
                            topMargin=1.2 * inch, bottomMargin=1.05 * inch)
    title_style = ParagraphStyle('t', fontSize=15, fontName='Helvetica-Bold', alignment=1)
    sub_style = ParagraphStyle('s', fontSize=9, textColor=colors.HexColor('#64748b'), alignment=1, spaceAfter=8)
    sec_style = ParagraphStyle('sec', fontSize=11, fontName='Helvetica-Bold', spaceBefore=10, spaceAfter=4)
    cell = ParagraphStyle('c', fontSize=7, alignment=1)
    head = ParagraphStyle('h', fontSize=7, textColor=colors.white, alignment=1, fontName='Helvetica-Bold')

    story = [
        Paragraph("Lessons-per-week Matrix & Constraints", title_style),
        Paragraph(f"{dict(LearningStage.choices).get(stage, stage)} · generated {timezone.now():%d/%m/%Y}", sub_style),
        Paragraph("Lessons per week per stream", sec_style),
    ]

    # --- matrix table ---
    matrix_header = [Paragraph('Stream', head)] + [Paragraph(s, head) for s in subjects] + [
        Paragraph('Total/wk', head), Paragraph('Free slots', head)]
    matrix_rows = [matrix_header]
    for stream in streams:
        row = [Paragraph(f"{stream.grade.name} - {stream.name}", cell)]
        total = 0
        for subj in subjects:
            val = sum(a.lessons_per_week for a in assignments
                      if a.stream_id == stream.id and a.subject.name == subj)
            total += val
            row.append(Paragraph(str(val) if val else '', cell))
        over = ' *' if total > free_slots else ''
        row.append(Paragraph(f"{total}{over}", cell))
        row.append(Paragraph(str(max(free_slots - total, 0)), cell))
        matrix_rows.append(row)
    widths = [1.0 * inch] + [(doc.width - 2.6 * inch) / max(len(subjects), 1)] * len(subjects) + [0.8 * inch, 0.8 * inch]
    story.append(Table(matrix_rows, colWidths=widths, repeatRows=1, style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ])))

    # --- assignment sheet ---
    story.append(PageBreak())
    story.append(Paragraph("Subject–teacher assignment sheet", sec_style))
    a_rows = [[Paragraph(h, head) for h in
               ['Stream', 'Subject', 'Teacher', 'Lessons/wk', 'Doubles', 'Max/day', 'Double mode']]]
    for a in assignments:
        a_rows.append([
            Paragraph(f"{a.stream.grade.name} - {a.stream.name}", cell),
            Paragraph(a.subject.name, cell),
            Paragraph(f"{a.teacher.first_name} {a.teacher.last_name}", cell),
            Paragraph(str(a.lessons_per_week), cell),
            Paragraph(str(a.double_lessons_per_week), cell),
            Paragraph(str(a.max_per_day), cell),
            Paragraph(a.get_double_mode_display(), cell),
        ])
    story.append(Table(a_rows, repeatRows=1, style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ])))

    # --- constraint summary ---
    story.append(Spacer(1, 10))
    story.append(Paragraph("Constraint summary", sec_style))
    blocked = Availability.objects.filter(school=school, state=AvailabilityState.NOT_AVAILABLE)
    conditional = Availability.objects.filter(school=school, state=AvailabilityState.CONDITIONAL)
    teacher_cells = blocked.filter(entity_type=Availability.EntityType.TEACHER).count()
    stream_cells = blocked.filter(entity_type=Availability.EntityType.STREAM).count()
    subject_cells = blocked.filter(entity_type=Availability.EntityType.SUBJECT).count()
    c_rows = [[Paragraph(h, head) for h in ['Rule', 'Count']]]
    for label, count in [
        ('Teacher cells marked Not available', teacher_cells + TeacherAvailability.objects.filter(school=school, state=AvailabilityState.NOT_AVAILABLE).count()),
        ('Teacher cells marked Conditional', conditional.filter(entity_type=Availability.EntityType.TEACHER).count()),
        ('Class cells marked Not available', stream_cells),
        ('Subject cells marked Not available', subject_cells),
        ('Subject avoid-period constraints', SubjectConstraint.objects.filter(school=school).count()),
    ]:
        c_rows.append([Paragraph(label, cell), Paragraph(str(count), cell)])
    story.append(Table(c_rows, colWidths=[3.5 * inch, 1.0 * inch], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ])))

    branding = SchoolBranding.objects.filter(school=school).first()
    doc.build(
        story,
        onFirstPage=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
        onLaterPages=partial(_timetable_page, school=school, branding=branding, timetabler=request.user),
    )
    return response


# ----------------------------------------------------------------------
# Public documentation / tutorials
# ----------------------------------------------------------------------

from django.contrib.staticfiles.storage import staticfiles_storage
from .docs_content import DOCS_ARTICLES

_DOCS_BY_SLUG = {a['slug']: a for a in DOCS_ARTICLES}


def _docs_blocks(article):
    """Normalize an article's body blocks for the generic article template."""
    out = []
    h_n = 0
    for b in article.get('body', []):
        if 'h2' in b:
            h_n += 1
            out.append({'type': 'h2', 'text': b['h2'], 'anchor': 'sec-%d' % h_n})
        elif 'h3' in b:
            h_n += 1
            out.append({'type': 'h3', 'text': b['h3'], 'anchor': 'sec-%d' % h_n})
        elif 'p' in b:
            out.append({'type': 'p', 'html': b['p']})
        elif 'ul' in b:
            out.append({'type': 'ul', 'items': b['ul']})
        elif 'ol' in b:
            out.append({'type': 'ol', 'items': b['ol']})
        elif 'img' in b:
            out.append({
                'type': 'img',
                'src': staticfiles_storage.url('docs/%s.webp' % b['img']),
                'alt': b.get('alt', ''),
                'caption': b.get('caption', ''),
            })
        elif 'video' in b:
            out.append({
                'type': 'video',
                'src': staticfiles_storage.url('docs/%s' % b['video']),
                'caption': b.get('caption', ''),
            })
        elif 'callout' in b:
            v = b['callout']
            if isinstance(v, (list, tuple)):
                out.append({'type': 'callout', 'title': v[0], 'text': v[1]})
            else:
                out.append({'type': 'callout', 'title': '', 'text': v})
    return out


def _docs_categories():
    """DOCS_ARTICLES grouped by category, preserving declaration order."""
    categories, seen = [], {}
    for article in DOCS_ARTICLES:
        group = seen.setdefault(article['category'], [])
        if not group:
            categories.append({'name': article['category'], 'articles': group})
        group.append(article)
    return categories


@login_required
def docs_index(request):
    """Staff documentation home — tutorials grouped by category (login only)."""
    response = render(request, 'portal/docs/index.html', {
        'categories': _docs_categories(),
        'article_count': len(DOCS_ARTICLES),
    })
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@login_required
def docs_article(request, slug):
    article = _DOCS_BY_SLUG.get(slug)
    if not article:
        raise Http404
    siblings = [a for a in DOCS_ARTICLES if a['slug'] != slug]
    idx = DOCS_ARTICLES.index(article)
    blocks = _docs_blocks(article)
    template = article.get('template') or 'portal/docs/article.html'
    response = render(request, template, {
        'article': article,
        'articles': DOCS_ARTICLES,
        'docs_categories': _docs_categories(),
        'more_articles': siblings,
        'prev_article': DOCS_ARTICLES[idx - 1] if idx > 0 else None,
        'next_article': DOCS_ARTICLES[idx + 1] if idx < len(DOCS_ARTICLES) - 1 else None,
        'blocks': blocks,
        'toc': [b for b in blocks if b['type'] == 'h2'],
    })
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


class DocsSitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.7

    def items(self):
        return ['portal:docs_index'] + [
            ('portal:docs_article', a['slug']) for a in DOCS_ARTICLES
        ]

    def location(self, item):
        if isinstance(item, tuple):
            return reverse(item[0], args=[item[1]])
        return reverse(item)
