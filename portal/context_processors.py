from django.utils import timezone
import logging

logger = logging.getLogger(__name__)

def academic_info(request):
    """
    Dynamically determines the current academic term or holiday.
    Prioritizes the Database-backed AcademicTerm model and falls back to month-based logic.
    """
    now = timezone.now()
    month = now.month
    year = now.year
    
    term_name = ""
    is_holiday = False

    # 1. Database Priority: Try to find an active term for the current school
    if request.user.is_authenticated and hasattr(request.user, 'school') and request.user.school:
        try:
            from .models import AcademicTerm
            active_term = AcademicTerm.objects.filter(school=request.user.school, is_active=True).first()
            if active_term:
                return {
                    'current_year': active_term.year,
                    'current_term': active_term.name,
                    'is_holiday': False,  # Managed via model active state
                    'academic_display': f"{active_term.year} {active_term.name}"
                }
        except Exception as e:
            logger.error(f"Error fetching active AcademicTerm: {e}")

    # 2. Fallback: Monthly Hardcoded Logic (Standard Kenyan School Calendar)
    if month in [1, 2, 3]:
        term_name = "Term 1"
    elif month == 4:
        term_name = "April Holiday"
        is_holiday = True
    elif month in [5, 6, 7]:
        term_name = "Term 2"
    elif month == 8:
        term_name = "August Holiday"
        is_holiday = True
    elif month in [9, 10]:
        term_name = "Term 3"
    elif month in [11, 12]:
        term_name = "End of Year Holiday"
        is_holiday = True
    else:
        term_name = "Unknown Term"
    
    return {
        'current_year': year,
        'current_term': term_name,
        'is_holiday': is_holiday,
        'academic_display': f"{year} {term_name}"
    }

def school_info(request):
    """
    Ensures the school object is globally available to templates
    for authenticated users.
    """
    if request.user.is_authenticated and hasattr(request.user, 'school') and request.user.school:
        return {'school': request.user.school}
    return {}

def breadcrumbs(request):
    """
    Dynamically generates breadcrumbs based on the resolved URL name
    and query parameters (grade_id, stream_id, term_id, student_id, assessment_id).
    """
    if not request.user.is_authenticated:
        return {}

    resolver_match = request.resolver_match
    if not resolver_match:
        return {}

    url_name = resolver_match.url_name
    crumbs = []

    def add_crumb(name, url_name_or_url=None, kwargs=None):
        if url_name_or_url:
            if url_name_or_url.startswith('/'):
                url = url_name_or_url
            else:
                from django.urls import reverse
                try:
                    url = reverse(f"portal:{url_name_or_url}", kwargs=kwargs)
                except Exception:
                    url = None
        else:
            url = None
        crumbs.append({'name': name, 'url': url})

    # Base crumb
    add_crumb("Dashboard", "dashboard")

    # Resolve core section
    if url_name in ['structure', 'init_structure', 'subject_setup', 'bulk_streams']:
        add_crumb("Structure", "structure")
        if url_name == 'init_structure':
            add_crumb("Define Grades")
        elif url_name == 'subject_setup':
            add_crumb("Setup Subjects")
        elif url_name == 'bulk_streams':
            add_crumb("Bulk Streams")

    elif url_name in ['student_list', 'add_student', 'edit_student', 'delete_student', 'bulk_upload', 'alumni_list', 'revert_promotions', 'promote_students']:
        add_crumb("Students", "student_list")
        if url_name == 'add_student':
            add_crumb("Enroll Student")
        elif url_name == 'edit_student':
            add_crumb("Edit Student")
        elif url_name == 'alumni_list':
            add_crumb("Alumni Hub")
        elif url_name == 'bulk_upload':
            add_crumb("Bulk Upload")

    elif url_name in ['teacher_list', 'add_teacher', 'edit_teacher']:
        add_crumb("Teachers", "teacher_list")
        if url_name == 'add_teacher':
            add_crumb("Add Teacher")
        elif url_name == 'edit_teacher':
            add_crumb("Edit Teacher")

    elif url_name in ['assessment_settings']:
        add_crumb("Exams", "assessment_settings")
        add_crumb("Overview")

    elif url_name in ['academic_term_settings']:
        add_crumb("Terms", "academic_term_settings")
        add_crumb("Overview")

    elif url_name in ['marks_entry']:
        add_crumb("Marks", "marks_entry")
        add_crumb("Entry")

    elif url_name in ['library_dashboard', 'book_list', 'add_book', 'edit_book', 'manage_categories', 'issue_book', 'borrowing_list']:
        add_crumb("Library", "library_dashboard")
        if url_name == 'book_list':
            add_crumb("Books")
        elif url_name == 'add_book':
            add_crumb("Books", "book_list")
            add_crumb("Add Book")
        elif url_name == 'edit_book':
            add_crumb("Books", "book_list")
            add_crumb("Edit Book")
        elif url_name == 'manage_categories':
            add_crumb("Categories")
        elif url_name == 'issue_book':
            add_crumb("Issue Book")
        elif url_name == 'borrowing_list':
            add_crumb("Borrowings")

    elif url_name in ['finance_dashboard', 'fee_categories', 'edit_fee_category', 'fee_structure', 'assign_fees_bulk', 'stream_finance_view', 'student_finance_detail', 'record_payment']:
        add_crumb("Finance", "finance_dashboard")
        if url_name == 'fee_categories':
            add_crumb("Fee Categories")
        elif url_name == 'edit_fee_category':
            add_crumb("Fee Categories", "fee_categories")
            add_crumb("Edit Category")
        elif url_name == 'fee_structure':
            add_crumb("Fee Structure")
        elif url_name == 'assign_fees_bulk':
            add_crumb("Assign Fees (Bulk)")
        elif url_name == 'stream_finance_view':
            add_crumb("Stream View")
        elif url_name == 'student_finance_detail':
            add_crumb("Student Detail")
        elif url_name == 'record_payment':
            add_crumb("Record Payment")

    elif url_name in [
        'reports_home', 'generate_reports', 'generate_reports_html', 'preview_report_pdf',
        'branding_setup', 'broadsheet', 'view_rankings', 'marks_completion',
        'progress_report', 'subject_teachers_setup', 'class_teachers_setup'
    ]:
        add_crumb("Reports Hub", "reports_home")
        if url_name == 'generate_reports':
            add_crumb("Compiler")
        elif url_name == 'generate_reports_html':
            add_crumb("Compiler", "generate_reports")
            add_crumb("Report Cards")
        elif url_name == 'branding_setup':
            add_crumb("Branding")
        elif url_name == 'broadsheet':
            add_crumb("Broadsheet")
        elif url_name == 'view_rankings':
            add_crumb("Merit List")
        elif url_name == 'marks_completion':
            add_crumb("Completion Audit")
        elif url_name == 'progress_report':
            add_crumb("Progress Report")
        elif url_name == 'subject_teachers_setup':
            add_crumb("Subject Teachers")
        elif url_name == 'class_teachers_setup':
            add_crumb("Class Teachers")

    # Fetch context parameters for deeper details
    grade_id = request.GET.get('grade_id') or request.GET.get('grade')
    stream_id = request.GET.get('stream_id') or request.GET.get('stream')
    term_id = request.GET.get('term_id') or request.GET.get('term')
    student_id = resolver_match.kwargs.get('student_id') or resolver_match.kwargs.get('pk') or request.GET.get('student_id')
    assessment_id = request.GET.get('assessment_id') or request.GET.get('assessment')

    from .models import GradeDefinition, StreamDefinition, AcademicTerm, Student, Assessment

    if grade_id:
        try:
            grade = GradeDefinition.objects.filter(id=grade_id, school=request.user.school).select_related('category').first()
            if grade:
                if grade.category:
                    add_crumb(grade.category.name)
                add_crumb(grade.name)
        except (ValueError, GradeDefinition.DoesNotExist):
            pass

    if stream_id:
        try:
            stream = StreamDefinition.objects.filter(id=stream_id, school=request.user.school).first()
            if stream:
                add_crumb(stream.name)
        except (ValueError, StreamDefinition.DoesNotExist):
            pass

    if term_id:
        try:
            term = AcademicTerm.objects.filter(id=term_id, school=request.user.school).first()
            if term:
                add_crumb(f"{term.name} {term.year}")
        except (ValueError, AcademicTerm.DoesNotExist):
            pass

    if assessment_id:
        try:
            assessment = Assessment.objects.filter(id=assessment_id, school=request.user.school).first()
            if assessment:
                add_crumb(assessment.name)
        except (ValueError, Assessment.DoesNotExist):
            pass

    if student_id and url_name in ['edit_student', 'delete_student', 'student_finance_detail']:
        try:
            student = Student.objects.filter(id=student_id, school=request.user.school).first()
            if student:
                add_crumb(f"{student.first_name} {student.last_name}")
        except (ValueError, Student.DoesNotExist):
            pass

    return {'breadcrumbs': crumbs}

