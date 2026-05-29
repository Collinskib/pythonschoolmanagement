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
