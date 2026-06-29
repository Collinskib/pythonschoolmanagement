import base64
import difflib
from io import BytesIO

from django.core.files.base import ContentFile
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.utils import timezone


# ---------------------------------------------------------------------------
# Name matching
# ---------------------------------------------------------------------------

def names_match(name_a: str, name_b: str, threshold: float = 0.85) -> tuple[bool, float]:
    """
    Return (is_match, score) for two name strings.
    Handles rearranged names like "Ann Chebet" vs "Chebet Ann"
    by comparing sorted tokens before falling back to fuzzy matching.
    """
    a = name_a.lower().strip()
    b = name_b.lower().strip()

    # Exact match
    if a == b:
        return True, 1.0

    # Token-sorted exact match  ← catches "Ann Chebet" == "Chebet Ann"
    a_tokens = sorted(a.split())
    b_tokens = sorted(b.split())
    if a_tokens == b_tokens:
        return True, 1.0

    # Fuzzy on sorted tokens (handles minor typos in rearranged names)
    token_ratio = difflib.SequenceMatcher(
        None, " ".join(a_tokens), " ".join(b_tokens)
    ).ratio()

    # Fuzzy on original order (handles same-order typos)
    raw_ratio = difflib.SequenceMatcher(None, a, b).ratio()

    score = max(token_ratio, raw_ratio)
    return score >= threshold, score


# ---------------------------------------------------------------------------
# Overdue borrowing status updater
# ---------------------------------------------------------------------------

def update_overdue_borrowings(school):
    """Mark issued borrowings whose due date has passed as overdue."""
    from .models import Borrowing

    Borrowing.objects.filter(
        school=school,
        status=Borrowing.Status.ISSUED,
        due_date__lt=timezone.now().date(),
    ).update(status=Borrowing.Status.OVERDUE)


# ---------------------------------------------------------------------------
# Base64 image processing
# ---------------------------------------------------------------------------

def save_base64_image(base64_data, filename_prefix="image"):
    """Decode a ``data:image/…;base64,…`` string and return a ContentFile.

    Returns *None* when the input is empty or malformed.
    """
    if not base64_data or not base64_data.startswith("data:image"):
        return None
    try:
        fmt, imgstr = base64_data.split(";base64,")
        ext = fmt.split("/")[-1]
        return ContentFile(
            base64.b64decode(imgstr),
            name=f"{filename_prefix}.{ext}",
        )
    except (ValueError, Exception):
        return None


# ---------------------------------------------------------------------------
# Student search queryset filter
# ---------------------------------------------------------------------------

def filter_students_by_search(queryset, search_query):
    """Apply a tokenized name/admission-number search to a Student queryset."""
    search_query = (search_query or "").strip()
    if not search_query:
        return queryset

    tokens = search_query.split()
    if len(tokens) > 1:
        q = Q()
        for token in tokens:
            q &= (
                Q(first_name__icontains=token)
                | Q(last_name__icontains=token)
                | Q(admission_number__icontains=token)
            )
        return queryset.filter(q)

    return queryset.filter(
        Q(first_name__icontains=search_query)
        | Q(last_name__icontains=search_query)
        | Q(admission_number__icontains=search_query)
    )


# ---------------------------------------------------------------------------
# Enabled pathways for a school
# ---------------------------------------------------------------------------

def get_enabled_pathways(school):
    """Return a distinct queryset of pathways enabled for *school*."""
    from .models import Pathway

    return Pathway.objects.filter(
        schoolenabledpathway__school=school,
        schoolenabledpathway__enabled=True,
    ).distinct()


# ---------------------------------------------------------------------------
# Active (non-test) subjects for a school
# ---------------------------------------------------------------------------

def get_school_subjects(school):
    """Return subjects for *school* excluding test entries, ordered by name."""
    from .models import Subject

    return (
        Subject.objects.filter(school=school)
        .exclude(name__icontains="test")
        .order_by("name")
    )


# ---------------------------------------------------------------------------
# Excel response helper
# ---------------------------------------------------------------------------

def workbook_to_response(workbook, filename):
    """Serialize an openpyxl *workbook* to a downloadable HttpResponse."""
    buf = BytesIO()
    workbook.save(buf)
    buf.seek(0)
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# CSV / Excel header column finder
# ---------------------------------------------------------------------------

def find_header_index(headers, keywords):
    """Return the first index in *headers* whose value contains any of *keywords*, or -1."""
    for i, h in enumerate(headers):
        if any(k in h for k in keywords):
            return i
    return -1


# ---------------------------------------------------------------------------
# Student finance annotations
# ---------------------------------------------------------------------------

def get_students_with_finance(school, stream):
    """Return students in *stream* annotated with fee totals."""
    from .models import Student

    return (
        Student.objects.filter(school=school, stream=stream)
        .order_by("first_name", "last_name")
        .annotate(
            total_due_annotated=Sum("fees__amount_due"),
            total_paid_annotated=Sum("fees__transactions__amount"),
        )
    )


# ---------------------------------------------------------------------------
# Progress-report assessment grouping
# ---------------------------------------------------------------------------

def group_marks_by_assessment(marks_qs):
    """Aggregate a marks queryset into per-assessment averages.

    Returns ``(chart_data, table_data)`` where each is a list of
    ``{'label': str, 'avg': float, ...}`` dicts.
    """
    assessment_groups = {}
    for m in marks_qs:
        if not m.assessment:
            continue
        aid = m.assessment.id
        if aid not in assessment_groups:
            assessment_groups[aid] = {
                "sum": 0,
                "count": 0,
                "label": f"{m.assessment.name} ({m.assessment.academic_year})",
            }
        if m.score >= 0:
            percentage = (m.score / m.max_score * 100) if m.max_score > 0 else 0
            assessment_groups[aid]["sum"] += percentage
            assessment_groups[aid]["count"] += 1

    chart_data = []
    table_data = []
    for group in assessment_groups.values():
        if group["count"] > 0:
            avg = group["sum"] / group["count"]
            chart_data.append({"label": group["label"], "avg": avg})
            table_data.append({"label": group["label"], "avg": avg, "count": group["count"]})
    return chart_data, table_data


# ---------------------------------------------------------------------------
# Student promotion snapshot helper
# ---------------------------------------------------------------------------

def snapshot_student_state(student):
    """Save the student's current grade/stream/alumni state for potential revert."""
    student.previous_grade = student.grade
    student.previous_stream = student.stream
    student.previous_is_alumni = student.is_alumni
