from django.utils import timezone

def academic_info(request):
    """
    Dynamically determines the current academic term or holiday 
    based on the current month.
    """
    now = timezone.now()
    month = now.month
    year = now.year

    # User Logic:
    # Jan-Mar: Term 1
    # April: Holiday
    # May-July: Term 2
    # August: Holiday
    # Sept-Oct: Term 3
    # Nov-Dec: Holiday
    
    term_name = ""
    is_holiday = False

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
    
    return {
        'current_year': year,
        'current_term': term_name,
        'is_holiday': is_holiday,
        'academic_display': f"{year} {term_name}"
    }
