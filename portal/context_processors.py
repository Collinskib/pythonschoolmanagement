from django.utils import timezone
from django.conf import settings
from django.urls import get_resolver, reverse, NoReverseMatch, URLPattern, URLResolver
from django.core.cache import cache
from urllib.parse import urlencode
import logging

logger = logging.getLogger(__name__)

_search_pages = None


def _humanize_name(name):
    name = name.replace(':', ' ').replace('-', ' ').replace('_', ' ')
    parts = name.split()
    if parts:
        if parts[0].lower() == 'portal':
            parts = parts[1:]
        elif len(parts) > 1 and parts[1].lower().startswith(parts[0].lower()):
            parts = parts[1:]
    return ' '.join([w.capitalize() for w in parts])


def _walk_url_patterns(patterns, namespace=''):
    pages = []
    allowed_namespaces = {'portal', 'certificates', 'payroll'}
    public_url_prefixes = (
        '/about/', '/support/', '/contact/', '/privacy/', '/terms/', '/affiliate-terms/',
        '/pricing/', '/hub/', '/news/', '/api/products/', '/api/blog/create/',
        '/login/', '/logout/', '/password-reset/', '/upgrade/', '/refer-and-earn/',
    )
    for p in patterns:
        if isinstance(p, URLResolver):
            ns = namespace
            if p.namespace:
                ns = (ns + ':' if ns else '') + p.namespace
            pages.extend(_walk_url_patterns(p.url_patterns, ns))
        elif isinstance(p, URLPattern) and p.name:
            if not namespace or namespace not in allowed_namespaces:
                continue
            full_name = (namespace + ':' if namespace else '') + p.name
            if full_name.startswith('admin:') or full_name.startswith('django:'):
                continue
            js_keywords = ('_async', '_ajax', '_json', '_xml', '_load', '_fetch', '_filter', 'get_', 'save_', 'fetch_')
            if any(k in p.name.lower() for k in js_keywords):
                continue
            try:
                url = reverse(full_name)
                if url.startswith('/admin'):
                    continue
                if url == '/' or any(url.startswith(prefix) for prefix in public_url_prefixes):
                    continue
                title = _humanize_name(full_name.replace(':', ' '))
                blocked_titles = {
                    'Generate Rooms', 'Seed Default Periods',
                    'Reorder Period', 'Add Period', 'Quick Generate Periods',
                }
                if title in blocked_titles:
                    continue
                blocked_name_substrings = ('_seed', '_setup_test', 'delete_', 'remove_', 'reorder_', 'quick_')
                if any(k in p.name.lower() for k in blocked_name_substrings):
                    continue
                pages.append({'title': title, 'url': url, 'name': full_name})
            except (NoReverseMatch, AttributeError):
                pass
    return pages


def nav_intro(request):
    # One-shot flag set on login — the first page rendered afterwards opens
    # the nav drawer once so a fresh user discovers the menu.
    shown = request.user.is_authenticated and request.session.pop('nav_intro', False)
    return {
        'nav_intro': bool(shown),
        'KEMI_GUIDANCE_URL': getattr(settings, 'KEMI_GUIDANCE_URL', 'https://guidance.kemi.ac.ke'),
    }


def page_index(request):
    global _search_pages
    if _search_pages is None:
        _search_pages = _walk_url_patterns(get_resolver().url_patterns)
        _search_pages.sort(key=lambda x: x['title'])
    people = []
    school = getattr(request.user, 'school', None) if request.user.is_authenticated else None
    role = getattr(request.user, 'role', '')
    if school and role in {'ADMIN', 'TEACHER'}:
        cache_key = f'global-search-people:{school.id}:{role}'
        people = cache.get(cache_key)
        if people is None:
            people = []
            from .models import Student, TeacherProfile
            students = Student.objects.filter(
                school=school, is_alumni=False, is_removed=False
            ).only('first_name', 'last_name', 'admission_number').order_by('first_name', 'last_name')[:400]
            for st in students:
                name = f'{st.first_name} {st.last_name}'.strip()
                query = urlencode({'search': st.admission_number or name})
                people.append({
                    'title': name,
                    'name': f'{st.admission_number} {name}',
                    'meta': f'Student · {st.admission_number}',
                    'kind': 'Student',
                    'url': reverse('portal:student_list') + '?' + query,
                })
            teachers = TeacherProfile.objects.filter(
                school=school
            ).only('first_name', 'last_name').order_by('first_name', 'last_name')[:200]
            for teacher in teachers:
                name = f'{teacher.first_name} {teacher.last_name}'.strip()
                people.append({
                    'title': name,
                    'name': name,
                    'meta': 'Staff member',
                    'kind': 'Staff',
                    'url': reverse('portal:teacher_list') + '?' + urlencode({'search': name}),
                })
            cache.set(cache_key, people, 300)

    return {'SEARCH_PAGES': _search_pages, 'SEARCH_PEOPLE': people}

def academic_info(request):
    """
    Dynamically determines the current academic term or holiday.
    Prioritizes the Database-backed AcademicTerm model and falls back to month-based logic.
    Caches the active term per school for 5 minutes.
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
            school_id = request.user.school_id
            cache_key = f"academic_info_school_{school_id}"
            cached = cache.get(cache_key)
            if cached is not None:
                return cached
            active_term = AcademicTerm.objects.filter(
                school=request.user.school, is_active=True
            ).select_related().first()
            if active_term:
                result = {
                    'current_year': active_term.year,
                    'current_term': active_term.name,
                    'is_holiday': False,  # Managed via model active state
                    'academic_display': f"{active_term.year} {active_term.name}"
                }
                cache.set(cache_key, result, 300)
                return result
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
        except Exception:
            pass

    if stream_id:
        try:
            stream = StreamDefinition.objects.filter(id=stream_id, school=request.user.school).first()
            if stream:
                add_crumb(stream.name)
        except Exception:
            pass

    if term_id:
        try:
            term = AcademicTerm.objects.filter(id=term_id, school=request.user.school).first()
            if term:
                add_crumb(f"{term.name} {term.year}")
        except Exception:
            pass

    if assessment_id:
        try:
            assessment = Assessment.objects.filter(id=assessment_id, school=request.user.school).first()
            if assessment:
                add_crumb(assessment.name)
        except Exception:
            pass

    if student_id and url_name in ['edit_student', 'delete_student', 'student_finance_detail']:
        try:
            student = Student.objects.filter(id=student_id, school=request.user.school).first()
            if student:
                add_crumb(f"{student.first_name} {student.last_name}")
        except Exception:
            pass

    return {'breadcrumbs': crumbs}


def show_elective_groups(request):
    from django.db.models import Q
    from .models import GradeDefinition

    visible = False
    if request.user.is_authenticated and getattr(request.user, 'school', None):
        school_id = request.user.school_id
        cache_key = f"show_elective_groups_school_{school_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return {'show_elective_groups': cached}
        q = Q(name__iexact='Grade 10') | Q(name__iexact='Grade 11') | Q(name__iexact='Grade 12') | Q(name__iexact='Form 3') | Q(name__iexact='Form 4')
        visible = GradeDefinition.objects.filter(school=request.user.school).filter(q).exists()
        cache.set(cache_key, visible, 900)
    return {'show_elective_groups': visible}



def notification_info(request):
    """Unread count + recent notifications for the topbar bell."""
    if not request.user.is_authenticated or not getattr(request.user, 'school_id', None):
        return {}
    from .models import Notification
    qs = Notification.objects.filter(
        school=request.user.school, recipient=request.user
    )
    return {
        'unread_notifications': qs.filter(is_read=False).count(),
        'recent_notifications': qs[:8],
    }
