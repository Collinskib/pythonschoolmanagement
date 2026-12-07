"""
Token-authenticated JSON API for the offline-first Expo mobile app (``mobile/``).

Registration and login need a connection. Everything else is designed for
poor networks: ``sync`` returns one gzip-friendly snapshot (with an ETag so an
unchanged snapshot costs a 304), and ``push`` applies a batch of operations the
device recorded offline. Every pushed op carries a client-generated ``id`` that
is stored in ``MobileSyncOp`` so retries never double-apply (e.g. payments).
"""
import hashlib
import json
import random
import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import QueryDict
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET, require_POST

from .middleware import log_activity
from .models import (
    AcademicTerm, Assessment, AssessmentSubjectMaxScore, Attendance, GradeDefinition,
    Mark, MobileAuthToken, MobileSyncOp, Period, Referral, School, SchoolBranding,
    StreamDefinition, Student, StudentFee, Subject, SubjectAssignment,
    TeacherProfile, TimetableBatch, TimetableEntry, Transaction, User,
    LedgerEntry,
)

ALLOWED_ROLES = {User.Role.ADMIN, User.Role.TEACHER}
MAX_OPS_PER_PUSH = 200
ATTENDANCE_HISTORY_DAYS = 30
TERM_CODE_MAP = {"Term 1": "TERM_1", "Term 2": "TERM_2", "Term 3": "TERM_3"}


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _error(message, status, code=None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return JsonResponse(payload, status=status)


def _json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _client_ip(request):
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def _rate_limited(request, bucket, limit, window):
    key = f"mobile_{bucket}_{_client_ip(request)}"
    count = cache.get(key, 0)
    if count >= limit:
        return True
    cache.set(key, count + 1, window)
    return False


def _school_payload(school):
    return {
        "id": school.id,
        "name": school.name,
        "code": school.code,
        "approval_status": school.approval_status,
        "is_paid": school.is_paid,
        "pro_expiry_date": school.pro_expiry_date.isoformat() if school.pro_expiry_date else None,
    }


def _user_payload(user):
    teacher = getattr(user, "teacher_profile", None) if user.role == User.Role.TEACHER else None
    return {
        "id": user.id,
        "username": user.username,
        "name": user.get_full_name() or (f"{teacher.first_name} {teacher.last_name}" if teacher else user.username),
        "role": user.role,
        "is_admin": user.role == User.Role.ADMIN,
        "teacher": {
            "id": teacher.id,
            "is_class_teacher": teacher.is_class_teacher,
            "assigned_grade_id": teacher.assigned_grade_id,
            "assigned_stream_id": teacher.assigned_stream_id,
        } if teacher else None,
    }


def _expire_subscription(school):
    if school.is_paid and school.pro_expiry_date and school.pro_expiry_date < timezone.now().date():
        school.is_paid = False
        school.save(update_fields=["is_paid"])


def mobile_cors(view):
    """Bearer-token API (no cookies), so any origin may call it — enables Expo web builds."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method == "OPTIONS":
            response = HttpResponse(status=204)
        else:
            response = view(request, *args, **kwargs)
        response["Access-Control-Allow-Origin"] = "*"
        response["Access-Control-Allow-Headers"] = "Authorization, Content-Type, If-None-Match"
        response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response["Access-Control-Expose-Headers"] = "ETag, X-Server-Time, Content-Disposition"
        response["Access-Control-Max-Age"] = "86400"
        return response
    wrapper.csrf_exempt = True
    return wrapper


def mobile_auth(require_approved=True):
    """Authenticate ``Authorization: Bearer <token>`` and set ``request.user``."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            header = request.headers.get("Authorization", "")
            raw_key = header[7:].strip() if header.startswith("Bearer ") else ""
            if not raw_key:
                return _error("Authentication required", 401, "auth_required")
            token = (
                MobileAuthToken.objects.select_related("user", "user__school")
                .filter(key_hash=MobileAuthToken.hash_key(raw_key))
                .first()
            )
            if not token or not token.user.is_active:
                return _error("Session expired. Please log in again.", 401, "auth_invalid")
            user = token.user
            if user.role not in ALLOWED_ROLES or not user.school_id:
                return _error("This account cannot use the mobile app.", 403, "role_not_allowed")
            school = user.school
            if require_approved and school.approval_status != School.ApprovalStatus.APPROVED:
                return _error("School account is pending approval.", 403, "pending_approval")

            now = timezone.now()
            if not token.last_used_at or now - token.last_used_at > timedelta(minutes=10):
                MobileAuthToken.objects.filter(pk=token.pk).update(last_used_at=now)
            _expire_subscription(school)

            request.user = user
            request.mobile_token = token
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def _grant_trial(school):
    """Same 40-day trial the web/Next.js login grants on first sign-in."""
    if not school.is_paid and school.pro_expiry_date is None:
        school.is_paid = True
        school.pro_expiry_date = timezone.now().date() + timedelta(days=40)
        school.save(update_fields=["is_paid", "pro_expiry_date"])


def _auth_response(user, raw_key, status=200, extra=None):
    payload = {
        "token": raw_key,
        "user": _user_payload(user),
        "school": _school_payload(user.school),
    }
    if extra:
        payload.update(extra)
    return JsonResponse(payload, status=status)


def _teacher_payload(t):
    return {
        "id": t.id, "first_name": t.first_name, "last_name": t.last_name,
        "username": t.user.username, "role": t.user.role,
        "is_class_teacher": t.is_class_teacher,
        "assigned_grade_id": t.assigned_grade_id, "assigned_stream_id": t.assigned_stream_id,
    }


def _admin_snapshot(school, assessment_ids):
    """Extra data only admins need: staff, subject teachers and assessment usage."""
    from .views import _get_grade_valid_subject_ids

    teachers = TeacherProfile.objects.filter(school=school).select_related("user").order_by("first_name", "last_name")
    mark_counts = (
        Mark.objects.filter(school=school, assessment_id__in=assessment_ids)
        .order_by().values("assessment_id").annotate(n=Count("id"))
    )
    return {
        "teachers": [_teacher_payload(t) for t in teachers],
        "subject_assignments": list(
            SubjectAssignment.objects.filter(school=school)
            .values("id", "teacher_id", "subject_id", "grade_id", "stream_id")
        ),
        "valid_subjects": {
            str(g.id): sorted(_get_grade_valid_subject_ids(g))
            for g in GradeDefinition.objects.filter(school=school)
        },
        "mark_counts": {str(r["assessment_id"]): r["n"] for r in mark_counts},
    }


# ----------------------------------------------------------------------
# Auth (online only)
# ----------------------------------------------------------------------
@mobile_cors
@require_POST
def mobile_register(request):
    """Register a new school + its admin account. Requires a connection."""
    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)
    if _rate_limited(request, "register", limit=5, window=3600):
        return _error("Too many registration attempts. Try again later.", 429)

    school_name = (data.get("school_name") or "").strip()
    school_code = re.sub(r"\s+", "", (data.get("school_code") or "")).upper()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    full_name = (data.get("full_name") or "").strip()
    password = data.get("password") or ""
    referral_code = (data.get("referral_code") or "").strip().upper()

    errors = {}
    if not school_name:
        errors["school_name"] = "School name is required."
    if not re.fullmatch(r"[A-Z0-9_-]{3,20}", school_code):
        errors["school_code"] = "Use 3-20 letters/numbers (no spaces)."
    elif School.objects.filter(code=school_code).exists():
        errors["school_code"] = f"The school code '{school_code}' is already taken."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        errors["email"] = "Enter a valid email address."
    elif User.objects.filter(username=email).exists():
        errors["email"] = "An account with this email already exists. Log in instead."
    if phone and not re.fullmatch(r"\+?[0-9 \-]{7,20}", phone):
        errors["phone"] = "Enter a valid phone number."
    if len(password) < 8:
        errors["password"] = "Password must be at least 8 characters."
    if errors:
        return JsonResponse({"error": "Please fix the highlighted fields.", "fields": errors}, status=400)

    first_name, _, last_name = full_name.partition(" ")
    with transaction.atomic():
        school = School.objects.create(
            name=school_name, code=school_code, recovery_email=email, phone=phone,
        )
        admin = User.objects.create_user(
            username=email, email=email, password=password, school=school,
            first_name=first_name[:150], last_name=last_name[:150],
        )
        admin.role = User.Role.ADMIN
        admin.is_staff = True
        admin.has_completed_setup = True
        admin.save()

        if referral_code:
            referrer = User.objects.filter(referral_code=referral_code).first()
            if referrer:
                Referral.objects.create(
                    referrer=referrer, referred_school=school, school_name_at_signup=school.name,
                )
        raw_key = MobileAuthToken.issue(admin, (data.get("device_name") or "")[:100])

    try:
        notify_email = getattr(settings, "SCHOOL_APPROVAL_NOTIFY_EMAIL", "") or settings.EMAIL_HOST_USER
        notify_cc = [e for e in getattr(settings, "SCHOOL_APPROVAL_NOTIFY_CC", [])
                     if e != notify_email]
        EmailMessage(
            subject=f"New school pending approval: {school.name} ({school.code})",
            body=(
                "A new school has registered from the mobile app and is awaiting approval.\n\n"
                f"School: {school.name} ({school.code})\n"
                f"Phone: {school.phone or '-'}\n"
                f"Admin email/username: {email}\n\n"
                "Review it in the master schools admin."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[notify_email],
            cc=notify_cc,
        ).send(fail_silently=True)
    except Exception:
        pass

    return _auth_response(admin, raw_key, status=201)


@mobile_cors
@require_POST
def mobile_login(request):
    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)
    if _rate_limited(request, "login", limit=20, window=900):
        return _error("Too many login attempts. Try again in a few minutes.", 429)

    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    school_code = (data.get("school_code") or "").strip().upper()

    user = authenticate(request, username=username, password=password)
    if not user:
        return _error("Invalid username or password.", 401, "invalid_credentials")
    if user.role not in ALLOWED_ROLES:
        return _error("The mobile app is for school admins and teachers.", 403, "role_not_allowed")
    if not user.school or user.school.code != school_code:
        return _error("School code does not match this account.", 403, "school_mismatch")

    school = user.school
    if school.approval_status == School.ApprovalStatus.APPROVED:
        try:
            _grant_trial(school)
        except Exception:
            pass
    raw_key = MobileAuthToken.issue(user, (data.get("device_name") or "")[:100])
    return _auth_response(user, raw_key)


@mobile_cors
@require_POST
@mobile_auth(require_approved=False)
def mobile_logout(request):
    request.mobile_token.delete()
    return JsonResponse({"success": True})


@mobile_cors
@require_GET
@mobile_auth(require_approved=False)
def mobile_me(request):
    return JsonResponse({
        "user": _user_payload(request.user),
        "school": _school_payload(request.user.school),
    })


# ----------------------------------------------------------------------
# Scoping
# ----------------------------------------------------------------------
class _Scope:
    """What the current user may see/change, mirroring the web portal rules."""

    def __init__(self, user):
        self.user = user
        self.school = user.school
        self.is_admin = user.role == User.Role.ADMIN
        self.teacher = None if self.is_admin else getattr(user, "teacher_profile", None)
        self.assignments = list(
            SubjectAssignment.objects.filter(school=self.school, teacher=self.teacher)
            .values("subject_id", "grade_id", "stream_id")
        ) if self.teacher else []

    def students(self):
        qs = Student.objects.filter(school=self.school, is_alumni=False, is_removed=False)
        if self.is_admin:
            return qs
        if not self.teacher:
            return qs.none()
        cond = Q(pk__in=[])
        for a in self.assignments:
            if a["stream_id"]:
                cond |= Q(stream_id=a["stream_id"])
            elif a["grade_id"]:
                cond |= Q(grade_id=a["grade_id"])
        if self.teacher.is_class_teacher:
            if self.teacher.assigned_stream_id:
                cond |= Q(stream_id=self.teacher.assigned_stream_id)
            elif self.teacher.assigned_grade_id:
                cond |= Q(grade_id=self.teacher.assigned_grade_id, stream__isnull=True)
        return qs.filter(cond)

    def can_mark_subject(self, subject_id, student):
        if self.is_admin:
            return True
        return any(
            a["subject_id"] == subject_id and a["grade_id"] == student.grade_id
            and (a["stream_id"] is None or a["stream_id"] == student.stream_id)
            for a in self.assignments
        )

    def is_class_teacher_of(self, student):
        t = self.teacher
        if not t or not t.is_class_teacher:
            return False
        if student.stream_id:
            return t.assigned_stream_id == student.stream_id
        return t.assigned_stream_id is None and t.assigned_grade_id == student.grade_id

    def can_take_attendance(self, stream):
        if self.is_admin:
            return True
        if not self.teacher:
            return False
        if self.teacher.is_class_teacher and (
            self.teacher.assigned_stream_id == stream.id
            or (self.teacher.assigned_stream_id is None and self.teacher.assigned_grade_id == stream.grade_id)
        ):
            return True
        return any(
            a["stream_id"] == stream.id or (a["stream_id"] is None and a["grade_id"] == stream.grade_id)
            for a in self.assignments
        )

    def can_record_payment(self, student):
        return self.is_admin or self.is_class_teacher_of(student)


def _active_term(school):
    return AcademicTerm.objects.filter(school=school, is_active=True).first()


def _assessment_in_term(assessment, term):
    if not term:
        return True
    if assessment.academic_term_id:
        return assessment.academic_term_id == term.id
    return assessment.academic_year == term.year and assessment.term == TERM_CODE_MAP.get(term.name)


def _term_assessments(school, term):
    qs = Assessment.objects.filter(school=school, is_active=True).prefetch_related("applicable_grades")
    if term:
        qs = qs.filter(
            Q(academic_term=term)
            | Q(academic_term__isnull=True, academic_year=term.year, term=TERM_CODE_MAP.get(term.name, ""))
        )
    return list(qs.order_by("-created_at"))


def _num(value):
    if value is None:
        return None
    f = float(value)
    return int(f) if f.is_integer() else f


# ----------------------------------------------------------------------
# Sync snapshot
# ----------------------------------------------------------------------
def _build_snapshot(user):
    from .views import _get_grade_valid_subject_ids

    scope = _Scope(user)
    school = scope.school
    term = _active_term(school)

    students = list(
        scope.students().order_by("grade__sequence", "stream__name", "first_name", "last_name")
        .values("id", "first_name", "last_name", "admission_number", "gender", "grade_id", "stream_id")
    )
    student_ids = [s["id"] for s in students]

    grades = list(
        GradeDefinition.objects.filter(school=school).select_related("category").order_by("sequence")
    )
    streams = list(StreamDefinition.objects.filter(school=school).order_by("grade__sequence", "name")
                   .values("id", "name", "grade_id"))

    subjects_qs = Subject.objects.filter(school=school, is_active=True).prefetch_related("grade_categories")
    if not scope.is_admin:
        subjects_qs = subjects_qs.filter(id__in={a["subject_id"] for a in scope.assignments})
    subjects = [
        {"id": s.id, "name": s.name, "code": s.code,
         "category_codes": [c.code for c in s.grade_categories.all()]}
        for s in subjects_qs.order_by("name")
    ]
    subject_ids = {s["id"] for s in subjects}

    assessments = _term_assessments(school, term)
    assessment_ids = [a.id for a in assessments]
    max_scores = {}
    for ms in AssessmentSubjectMaxScore.objects.filter(school=school, assessment_id__in=assessment_ids):
        max_scores.setdefault(ms.assessment_id, {})[str(ms.subject_id)] = {
            "max": ms.max_score, "multi": ms.is_multi_paper,
        }

    marks_qs = Mark.objects.filter(
        school=school, assessment_id__in=assessment_ids, student_id__in=student_ids,
    )
    if not scope.is_admin:
        marks_qs = marks_qs.filter(subject_id__in=subject_ids)
    marks = [
        [student_id, assessment_id, subject_id, _num(score), max_score]
        for student_id, assessment_id, subject_id, score, max_score in marks_qs.values_list(
            "student_id", "assessment_id", "subject_id", "score", "max_score",
        ).iterator()
    ]

    since = timezone.now().date() - timedelta(days=ATTENDANCE_HISTORY_DAYS)
    attendance = [
        [sid, d.isoformat(), st]
        for sid, d, st in Attendance.objects.filter(
            school=school, student_id__in=student_ids, date__gte=since,
        ).values_list("student_id", "date", "status").iterator()
    ]

    fee_qs = StudentFee.objects.filter(school=school, student_id__in=student_ids).select_related(
        "fee_structure__category", "student"
    )
    fees = []
    for f in fee_qs:
        if not scope.can_record_payment(f.student):
            continue
        fees.append({
            "id": f.id, "student_id": f.student_id,
            "label": f"{f.fee_structure.category.name} ({f.fee_structure.term})",
            "due": _num(f.amount_due), "paid": _num(f.amount_paid), "status": f.status,
        })

    timetable = {"periods": [], "entries": []}
    if term:
        # Teachers only see published timetables (same rule as the site).
        # Admins also see drafts so batches generated on the phone/site are visible
        # before they're reviewed and published.
        batches = TimetableBatch.objects.filter(school=school, academic_term=term)
        if not scope.is_admin:
            batches = batches.filter(status=TimetableBatch.Status.PUBLISHED)
        entries = TimetableEntry.objects.filter(school=school, batch__in=batches).select_related(
            "batch", "assignment__subject", "assignment__teacher", "elective_group_subject__subject",
            "elective_group_subject__teacher", "elective_group", "room", "stream",
        )
        if not scope.is_admin:
            stream_ids = {s["stream_id"] for s in students if s["stream_id"]}
            entries = entries.filter(
                Q(stream_id__in=stream_ids) | Q(assignment__teacher=scope.teacher)
                | Q(elective_group_subject__teacher=scope.teacher)
            )
        period_ids = set()
        for e in entries:
            period_ids.add(e.period_id)
            timetable["entries"].append({
                "day": e.day, "period_id": e.period_id, "stream_id": e.stream_id,
                "grade_id": e.grade_id, "subject": e.display_subject, "teacher": e.teacher_label,
                "room": e.room.name if e.room else "",
                "mine": bool(scope.teacher and e.teacher and e.teacher.id == scope.teacher.id),
                "draft": e.batch.status != TimetableBatch.Status.PUBLISHED,
            })
        timetable["periods"] = [
            {"id": p.id, "name": p.name, "start": p.start_time.strftime("%H:%M"),
             "end": p.end_time.strftime("%H:%M"), "is_break": p.is_break, "sequence": p.sequence}
            for p in Period.objects.filter(school=school, id__in=period_ids).order_by("start_time", "sequence")
        ]

    return {
        "school": _school_payload(school),
        "user": _user_payload(user),
        "active_term": {"id": term.id, "name": term.name, "year": term.year} if term else None,
        "grades": [
            {"id": g.id, "name": g.name, "sequence": g.sequence,
             "category_code": g.category.code if g.category else ""}
            for g in grades
        ],
        "streams": streams,
        "subjects": subjects,
        "assignments": scope.assignments,
        "valid_subjects": {
            str(g.id): sorted(_get_grade_valid_subject_ids(g))
            for g in grades
        },
        "assessments": [
            {"id": a.id, "name": a.name, "type": a.type,
             "deadline": a.deadline.isoformat() if a.deadline else None,
             "grade_ids": [g.id for g in a.applicable_grades.all()],
             "max_scores": max_scores.get(a.id, {})}
            for a in assessments
        ],
        "students": students,
        "marks": marks,
        "attendance": attendance,
        "fees": fees,
        "timetable": timetable,
        "admin": _admin_snapshot(school, assessment_ids) if scope.is_admin else None,
    }


@mobile_cors
@require_GET
@mobile_auth()
def mobile_sync(request):
    """Full snapshot for the signed-in user. Honors If-None-Match for 304s."""
    snapshot = _build_snapshot(request.user)
    body = json.dumps(snapshot, separators=(",", ":"), default=str).encode()
    etag = '"' + hashlib.sha1(body).hexdigest() + '"'
    server_time = timezone.now().isoformat()

    # GZipMiddleware weakens ETags (W/"..."), so compare the opaque part only.
    client_etags = [t.strip().removeprefix("W/") for t in request.headers.get("If-None-Match", "").split(",")]
    if etag in client_etags:
        response = HttpResponse(status=304)
    else:
        response = HttpResponse(
            b'{"server_time":"' + server_time.encode() + b'","data":' + body + b"}",
            content_type="application/json",
        )
    response["ETag"] = etag
    response["X-Server-Time"] = server_time
    response["Cache-Control"] = "private, no-cache"
    return response


# ----------------------------------------------------------------------
# Push (apply offline ops)
# ----------------------------------------------------------------------
class OpError(Exception):
    pass


def _apply_attendance(request, scope, data):
    stream = StreamDefinition.objects.filter(school=scope.school, pk=data.get("stream_id")).first()
    if not stream:
        raise OpError("Class not found.")
    if not scope.can_take_attendance(stream):
        raise OpError("You are not allowed to take attendance for this class.")
    day = parse_date(str(data.get("date") or ""))
    if not day:
        raise OpError("Invalid date.")
    if day > timezone.now().date() + timedelta(days=1):
        raise OpError("Attendance cannot be recorded for a future date.")

    records = data.get("records") or []
    valid_status = set(Attendance.Status.values)
    students = {
        s.id: s for s in Student.objects.filter(
            school=scope.school, stream=stream, pk__in=[r.get("student_id") for r in records],
        )
    }
    saved = 0
    for rec in records:
        student = students.get(rec.get("student_id"))
        status = rec.get("status")
        if not student or status not in valid_status:
            continue
        Attendance.objects.update_or_create(
            student=student, date=day,
            defaults={"school": scope.school, "stream": stream, "status": status},
        )
        saved += 1
    log_activity(request, f"Mobile: attendance for {stream.grade.name} {stream.name} on {day}",
                 details=f"{saved} learners", category="UPDATE")
    return {"saved": saved}


def _apply_marks(request, scope, data):
    from .views import save_subject_assessment_max_score

    school = scope.school
    assessment = Assessment.objects.filter(school=school, pk=data.get("assessment_id")).first()
    subject = Subject.objects.filter(school=school, pk=data.get("subject_id")).first()
    if not assessment or not subject:
        raise OpError("Assessment or subject not found.")
    term = _active_term(school)
    if not _assessment_in_term(assessment, term):
        raise OpError(f"You can only record marks for the active term ({term.name} {term.year}).")

    existing_cfg = AssessmentSubjectMaxScore.objects.filter(
        school=school, assessment=assessment, subject=subject,
    ).first()
    if existing_cfg and existing_cfg.is_multi_paper:
        raise OpError("This subject uses multi-paper entry. Please enter it on the web portal.")

    try:
        max_score = int(data.get("max_score"))
        if max_score <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise OpError("Enter a valid 'Out Of' value.")

    synced_at = parse_datetime(str(data.get("synced_at") or ""))
    scores = data.get("scores") or []
    students = {
        s.id: s for s in Student.objects.filter(school=school, pk__in=[r.get("student_id") for r in scores])
    }
    if not scope.is_admin and any(not scope.can_mark_subject(subject.id, s) for s in students.values()):
        raise OpError("You are not assigned this subject for these learners.")

    if not existing_cfg or existing_cfg.max_score != max_score:
        save_subject_assessment_max_score(school, assessment, subject, max_score)

    current = {
        m.student_id: m for m in Mark.objects.filter(
            school=school, assessment=assessment, subject=subject, student_id__in=students.keys(),
        )
    }
    saved, conflicts, rejected = 0, [], []
    for rec in scores:
        student = students.get(rec.get("student_id"))
        if not student:
            rejected.append(rec.get("student_id"))
            continue
        existing = current.get(student.id)
        raw = rec.get("score")
        if raw in (None, ""):
            # Deleting a mark someone else touched after the device's last sync
            # is still treated as a conflict — never drop data silently.
            if synced_at and existing and existing.date_modified > synced_at:
                conflicts.append(student.id)
                continue
            if existing:
                existing.delete()
            saved += 1
            continue
        try:
            value = Decimal(str(raw))
        except InvalidOperation:
            rejected.append(student.id)
            continue
        if value != -1 and (value < 0 or value > max_score):
            rejected.append(student.id)
            continue
        # A row saved on the server after the device's last sync only conflicts
        # when its score actually differs — a web save that rewrote the same
        # value still bumps date_modified, and must not discard offline edits.
        if synced_at and existing and existing.date_modified > synced_at and existing.score != value:
            conflicts.append(student.id)
            continue
        if (existing and existing.score == value and existing.max_score == max_score
                and not existing.paper_scores):
            saved += 1
            continue
        Mark.objects.update_or_create(
            student=student, assessment=assessment, subject=subject, school=school,
            defaults={"score": value, "max_score": max_score, "paper_scores": {}},
        )
        saved += 1

    log_activity(request, f"Mobile: marks for {subject.name} - {assessment.name}",
                 details=f"{saved} saved, {len(conflicts)} conflicts", category="UPDATE")
    return {"saved": saved, "conflicts": conflicts, "rejected": rejected}


def _apply_payment(request, scope, data):
    fee = StudentFee.objects.select_related("student").filter(
        school=scope.school, pk=data.get("student_fee_id"),
    ).first()
    if not fee:
        raise OpError("Fee record not found.")
    if not scope.can_record_payment(fee.student):
        raise OpError("You cannot record payments for this learner.")
    try:
        amount = Decimal(str(data.get("amount")))
    except InvalidOperation:
        raise OpError("Invalid amount.")
    if amount <= 0:
        raise OpError("Amount must be greater than zero.")
    method = data.get("method") or Transaction.Method.CASH
    if method not in Transaction.Method.values:
        raise OpError("Invalid payment method.")

    # Same rules as the web record_payment: cap at the invoice balance and
    # carry any overflow forward as a credit on the student's ledger.
    balance = max(fee.amount_due - fee.amount_paid, Decimal("0"))
    applied = min(amount, balance)
    excess = amount - applied
    txn = Transaction.objects.create(
        school=scope.school, student_fee=fee, amount=applied, method=method,
        reference=(data.get("reference") or "")[:100],
        credited_amount=excess, payment_group=uuid.uuid4().hex,
        recorded_by=request.user, verified_by=request.user,
        verified_at=timezone.now(),
    )
    LedgerEntry.post(
        school=scope.school, student=fee.student, kind=LedgerEntry.Kind.PAYMENT,
        amount=applied, source=f"transaction:{txn.pk}",
        description=f"Payment — {fee.fee_structure.category.name} ({fee.fee_structure.term})",
        term=fee.fee_structure.academic_term, recorded_by=request.user,
    )
    if excess > 0:
        LedgerEntry.post(
            school=scope.school, student=fee.student, kind=LedgerEntry.Kind.CREDIT,
            amount=excess, source=f"transaction:{txn.pk}",
            description=f"Overpayment carried forward from {fee.fee_structure.category.name}",
            term=fee.fee_structure.academic_term, recorded_by=request.user,
        )
    fee.refresh_from_db()
    log_activity(request, f"Mobile: payment KSH {amount} for {fee.student}",
                 details=f"{method} {txn.reference}", category="CREATE")
    return {"transaction_id": txn.id, "paid": _num(fee.amount_paid), "status": fee.status}


def _require_admin(scope):
    if not scope.is_admin:
        raise OpError("Only administrators can do this.")


def _grade_and_stream(school, data):
    if data.get("stream_id"):
        stream = StreamDefinition.objects.select_related("grade").filter(
            school=school, pk=data.get("stream_id"),
        ).first()
        if not stream:
            raise OpError("Class not found.")
        return stream.grade, stream
    grade = GradeDefinition.objects.filter(school=school, pk=data.get("grade_id")).first()
    if not grade:
        raise OpError("Class not found.")
    return grade, None


def _class_name(grade, stream):
    return f"{grade.name} {stream.name}" if stream else grade.name


def _apply_subject_assignment(request, scope, data):
    from .views import _default_room, _get_grade_valid_subject_ids

    _require_admin(scope)
    school = scope.school
    subject = Subject.objects.filter(school=school, pk=data.get("subject_id")).first()
    if not subject:
        raise OpError("Subject not found.")
    grade, stream = _grade_and_stream(school, data)
    target = _class_name(grade, stream)
    existing = SubjectAssignment.objects.filter(school=school, subject=subject, grade=grade, stream=stream)

    if data.get("remove"):
        removed = existing.count()
        if removed:
            log_activity(request, f"Mobile: removed {subject.name} teacher for {target}", category="DELETE")
            existing.delete()
        return {"removed": removed}

    teacher = TeacherProfile.objects.filter(school=school, pk=data.get("teacher_id")).first()
    if not teacher:
        raise OpError("Teacher not found.")
    if subject.id not in set(_get_grade_valid_subject_ids(grade)):
        raise OpError(f"{subject.name} is not a valid subject for {grade.name}.")
    assignment, created = SubjectAssignment.objects.update_or_create(
        school=school, subject=subject, grade=grade, stream=stream, defaults={"teacher": teacher},
    )
    if created or not assignment.room_id:
        assignment.room = _default_room(school, stream=stream, grade=grade)
        assignment.save()
    log_activity(request, f"Mobile: {teacher.first_name} teaches {subject.name} in {target}", category="UPDATE")
    return {"assignment_id": assignment.id, "created": created}


def _apply_class_teacher(request, scope, data):
    _require_admin(scope)
    school = scope.school
    teacher = TeacherProfile.objects.filter(school=school, pk=data.get("teacher_id")).first()
    if not teacher:
        raise OpError("Teacher not found.")
    fields = ["is_class_teacher", "assigned_grade", "assigned_stream"]

    if not data.get("stream_id") and not data.get("grade_id"):
        teacher.is_class_teacher, teacher.assigned_grade, teacher.assigned_stream = False, None, None
        teacher.save(update_fields=fields)
        log_activity(request, f"Mobile: {teacher.first_name} is no longer a class teacher", category="UPDATE")
        return {"class": None}

    grade, stream = _grade_and_stream(school, data)
    target = _class_name(grade, stream)
    if stream is None and StreamDefinition.objects.filter(school=school, grade=grade).exists():
        raise OpError(f"{grade.name} has streams. Please select a specific stream.")
    others = TeacherProfile.objects.filter(school=school, is_class_teacher=True).exclude(pk=teacher.pk)
    taken = (others.filter(assigned_stream=stream) if stream
             else others.filter(assigned_grade=grade, assigned_stream__isnull=True)).first()
    if taken:
        raise OpError(f"{target} already has a class teacher ({taken.first_name} {taken.last_name}). "
                      "Unassign them first.")
    teacher.is_class_teacher, teacher.assigned_grade, teacher.assigned_stream = True, grade, stream
    teacher.save(update_fields=fields)
    log_activity(request, f"Mobile: {teacher.first_name} is class teacher of {target}", category="UPDATE")
    return {"class": target}


def _parse_deadline(value):
    if value in (None, ""):
        return None
    day = parse_date(str(value))
    if not day:
        raise OpError("Invalid deadline date.")
    return day


def _apply_assessment_create(request, scope, data):
    from .notifications import notify_assessment_event

    _require_admin(scope)
    school = scope.school
    name = (data.get("name") or "").strip()[:Assessment._meta.get_field("name").max_length]
    if not name:
        raise OpError("Assessment name is required.")
    term = _active_term(school)
    if not term:
        raise OpError("Set an active term on the web portal first.")
    a_type = data.get("type") or Assessment.Type.ALL_CLASSES
    if a_type not in Assessment.Type.values:
        raise OpError("Invalid assessment type.")
    grades = []
    if a_type == Assessment.Type.SPECIFIC_CLASSES:
        ids = [int(g) for g in data.get("grade_ids") or [] if str(g).isdigit()]
        grades = list(GradeDefinition.objects.filter(school=school, pk__in=ids))
        if not grades:
            raise OpError("Pick at least one class for this assessment.")

    assessment = Assessment.objects.create(
        school=school, name=name, type=a_type, academic_term=term, academic_year=term.year,
        term=TERM_CODE_MAP.get(term.name, Assessment.Term.TERM_1),
        deadline=_parse_deadline(data.get("deadline")),
    )
    if grades:
        assessment.applicable_grades.set(grades)
    notify_assessment_event(assessment, actor=request.user, event="created")
    log_activity(request, f"Mobile: created assessment '{name}'", category="CREATE")
    return {"assessment_id": assessment.id}


def _apply_assessment_update(request, scope, data):
    from .notifications import notify_assessment_event

    _require_admin(scope)
    assessment = Assessment.objects.filter(school=scope.school, pk=data.get("assessment_id")).first()
    if not assessment:
        raise OpError("Assessment not found.")
    assessment.deadline = _parse_deadline(data.get("deadline"))
    assessment.save(update_fields=["deadline"])
    notify_assessment_event(assessment, actor=request.user, event="deadline")
    return {"deadline": assessment.deadline.isoformat() if assessment.deadline else None}


OP_HANDLERS = {
    "attendance": _apply_attendance,
    "marks": _apply_marks,
    "payment": _apply_payment,
    "subject_assignment": _apply_subject_assignment,
    "class_teacher": _apply_class_teacher,
    "assessment_create": _apply_assessment_create,
    "assessment_update": _apply_assessment_update,
}


@mobile_cors
@require_POST
@mobile_auth()
def mobile_push(request):
    data = _json_body(request)
    if data is None or not isinstance(data.get("ops"), list):
        return _error("Expected {\"ops\": [...]}", 400)
    ops = data["ops"][:MAX_OPS_PER_PUSH]
    scope = _Scope(request.user)
    results = []

    for op in ops:
        op_id = str((op or {}).get("id") or "")[:64]
        op_type = (op or {}).get("type")
        handler = OP_HANDLERS.get(op_type)
        if not op_id or not handler:
            results.append({"id": op_id, "ok": False, "error": "Unknown operation."})
            continue

        done = MobileSyncOp.objects.filter(school=scope.school, op_id=op_id).first()
        if done:
            results.append({"id": op_id, "duplicate": True, **done.result})
            continue

        try:
            with transaction.atomic():
                record = MobileSyncOp.objects.create(
                    school=scope.school, op_id=op_id, user=request.user, op_type=op_type,
                )
                try:
                    with transaction.atomic():
                        result = {"ok": True, **handler(request, scope, op.get("data") or {})}
                except OpError as e:
                    result = {"ok": False, "error": str(e)}
                record.result = result
                record.save(update_fields=["result"])
        except IntegrityError:
            done = MobileSyncOp.objects.filter(school=scope.school, op_id=op_id).first()
            result = {"duplicate": True, **(done.result if done else {"ok": True})}
        results.append({"id": op_id, **result})

    return JsonResponse({"results": results, "server_time": timezone.now().isoformat()})


# ----------------------------------------------------------------------
# Admin tools that need a connection (accounts, destructive actions, PDFs)
# ----------------------------------------------------------------------
TEACHER_ROLES = {User.Role.TEACHER, User.Role.ADMIN}


def _admin_denied(request):
    if request.user.role != User.Role.ADMIN:
        return _error("Only administrators can do this.", 403, "admin_only")
    return None


def _name_errors(data, required=True):
    errors = {}
    for key in ("first_name", "last_name"):
        value = (data.get(key) or "").strip()
        if not value:
            if required:
                errors[key] = "Required."
        elif len(value.split()) > 1:
            errors[key] = "Only a single name is allowed (no spaces)."
    role = data.get("role")
    if role and role not in TEACHER_ROLES:
        errors["role"] = "Invalid role."
    return errors


def _default_teacher_password(school, year):
    return f"{school.code.replace(' ', '')}{year}"


def _created_teacher_response(teacher, year, status=201):
    return JsonResponse({
        "teacher": _teacher_payload(teacher),
        "username": teacher.user.username,
        "password": _default_teacher_password(teacher.school, year),
    }, status=status)


@mobile_cors
@require_POST
@mobile_auth()
def mobile_teacher_create(request):
    """Same rules as the web "Add teacher" form. ``request_id`` makes retries safe."""
    denied = _admin_denied(request)
    if denied:
        return denied
    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)
    school = request.user.school
    request_id = str(data.get("request_id") or "")[:64]
    if request_id:
        done = MobileSyncOp.objects.filter(school=school, op_id=request_id).first()
        if done:
            teacher = TeacherProfile.objects.filter(school=school, pk=done.result.get("teacher_id")).first()
            if teacher:
                return _created_teacher_response(teacher, done.result.get("year"), status=200)

    errors = _name_errors(data)
    if errors:
        return JsonResponse({"error": "Please fix the highlighted fields.", "fields": errors}, status=400)
    first, last = data["first_name"].strip(), data["last_name"].strip()
    role = data.get("role") or User.Role.TEACHER
    year = timezone.now().year
    code = school.code.lower()

    username = f"{first.lower()}.{last.lower()}@{code}"
    while User.objects.filter(username=username).exists():
        username = f"{first.lower()}{random.randint(10, 999)}@{code}"

    with transaction.atomic():
        user = User(username=username, first_name=first, last_name=last, school=school, role=role)
        user.set_password(_default_teacher_password(school, year))
        user.save()
        teacher = TeacherProfile.objects.create(
            user=user, school=school, first_name=first, last_name=last, must_change_password=True,
        )
        if request_id:
            MobileSyncOp.objects.create(
                school=school, op_id=request_id, user=request.user, op_type="teacher_create",
                result={"teacher_id": teacher.id, "year": year},
            )
    log_activity(request, f"Mobile: added teacher {first} {last}", category="CREATE")
    return _created_teacher_response(teacher, year)


@mobile_cors
@require_POST
@mobile_auth()
def mobile_teacher_update(request, pk):
    denied = _admin_denied(request)
    if denied:
        return denied
    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)
    teacher = TeacherProfile.objects.select_related("user").filter(school=request.user.school, pk=pk).first()
    if not teacher:
        return _error("Teacher not found.", 404)
    user = teacher.user

    errors = _name_errors(data, required=False)
    password = data.get("password") or ""
    if password and len(password) < 6:
        errors["password"] = "Use at least 6 characters."
    role = data.get("role")
    if user.pk == request.user.pk and role and role != User.Role.ADMIN:
        errors["role"] = "You cannot remove your own admin access."
    if errors:
        return JsonResponse({"error": "Please fix the highlighted fields.", "fields": errors}, status=400)

    for key in ("first_name", "last_name"):
        value = (data.get(key) or "").strip()
        if value:
            setattr(teacher, key, value)
            setattr(user, key, value)
    if role:
        user.role = role
    if password:
        user.set_password(password)
        teacher.must_change_password = True
    teacher.save()
    user.save()
    log_activity(request, f"Mobile: updated teacher {teacher.first_name} {teacher.last_name}", category="UPDATE")
    return JsonResponse({"teacher": _teacher_payload(teacher)})


@mobile_cors
@require_POST
@mobile_auth()
def mobile_teacher_delete(request, pk):
    denied = _admin_denied(request)
    if denied:
        return denied
    teacher = TeacherProfile.objects.select_related("user").filter(school=request.user.school, pk=pk).first()
    if not teacher:
        return JsonResponse({"ok": True, "already_deleted": True})
    if teacher.user_id == request.user.pk:
        return _error("You cannot remove your own account.", 400)
    name = f"{teacher.first_name} {teacher.last_name}"
    teacher.user.delete()
    log_activity(request, f"Mobile: deleted teacher {name}", category="DELETE")
    return JsonResponse({"ok": True})


@mobile_cors
@require_POST
@mobile_auth()
def mobile_assessment_delete(request, pk):
    denied = _admin_denied(request)
    if denied:
        return denied
    assessment = Assessment.objects.filter(school=request.user.school, pk=pk).first()
    if not assessment:
        return JsonResponse({"ok": True, "already_deleted": True})
    marks = Mark.objects.filter(assessment=assessment).count()
    log_activity(request, f"Mobile: deleted assessment '{assessment.name}' and {marks} marks", category="DELETE")
    assessment.delete()
    return JsonResponse({"ok": True, "marks_deleted": marks})



def _paid_denied(request):
    """Free schools can't generate or download reports — same licence rule as the web."""
    if not request.user.school.is_paid:
        return _error("Report downloads need an active Mwalimu Ease plan.", 403, "pro_required")
    return None


def _learner_report_denied(request):
    """Per-learner variant for report endpoints: free schools may pull a
    report only when every learner in scope has a live 'pro' entitlement
    (mirrors the web's pdf_gate_students)."""
    school = request.user.school
    if school.is_paid:
        return None
    from .models import Student
    from .payments import uncovered_students
    students = Student.objects.filter(school=school, is_alumni=False, is_removed=False)
    sid = request.GET.get("student_id") or ""
    if sid.isdigit():
        students = students.filter(pk=int(sid))
    elif request.GET.get("stream_id"):
        students = students.filter(stream_id=request.GET["stream_id"])
    elif request.GET.get("grade_id"):
        students = students.filter(grade_id=request.GET["grade_id"])
    if uncovered_students(school, students[:500]):
        return _error("This report needs Pro — pay for the uncovered learners first.",
                      403, "pro_required")
    return None

def _chromium_bin():
    """Locate a headless Chromium binary (CHROMIUM_BIN overrides)."""
    import os
    import shutil
    env = os.environ.get("CHROMIUM_BIN")
    if env:
        return env
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            return path
    return None


def _site_report_html(request):
    """The site's HTML report with relative asset URLs made absolute."""
    from .views import generate_reports_html
    response = generate_reports_html(request)
    if response.status_code != 200:
        return None, response
    base = request.build_absolute_uri("/")
    html = response.content.decode("utf-8", errors="replace")
    html = html.replace('src="/', f'src="{base}').replace('href="/', f'href="{base}')
    html = html.replace("src='/", f"src='{base}").replace("href='/", f"href='{base}")
    return html, response


def _html_to_pdf(html):
    """Render HTML to PDF via headless Chromium. Returns pdf bytes or None.

    Temp files live under <project>/tmp so snap-confined chromium builds can
    write them. ``--virtual-time-budget`` lets the page's JS (Tailwind CDN)
    finish before printing.
    """
    import os
    import shutil
    import subprocess
    import tempfile

    binary = _chromium_bin()
    if not binary:
        return None
    root = os.path.join(settings.BASE_DIR, "tmp")
    os.makedirs(root, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="reportpdf_", dir=root)
    src = os.path.join(tmpdir, "report.html")
    dst = os.path.join(tmpdir, "report.pdf")
    try:
        with open(src, "w", encoding="utf-8") as f:
            f.write(html)
        subprocess.run([
            binary, "--headless", "--disable-gpu", "--no-sandbox",
            "--disable-dev-shm-usage", "--hide-scrollbars",
            "--no-pdf-header-footer", "--virtual-time-budget=15000",
            f"--print-to-pdf={dst}", f"file://{src}",
        ], check=True, timeout=60, capture_output=True)
        with open(dst, "rb") as f:
            return f.read()
    except Exception:
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@mobile_cors
@require_GET
@mobile_auth()
def mobile_report_card(request):
    """Branded report-card PDF — the site's HTML report page rendered to PDF."""
    params = _html_report_params(request)
    if not isinstance(params, QueryDict):
        return params
    request.GET = params
    denied = _learner_report_denied(request)
    if denied:
        return denied

    html, response = _site_report_html(request)
    if html is None:
        message = response.content.decode(errors="ignore")[:200] if hasattr(response, "content") else ""
        return _error(message or "Could not build the report.", response.status_code)

    pdf = _html_to_pdf(html)
    if pdf is not None:
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="report_card.pdf"'
        return resp

    # Fallback for hosts without Chromium: the older reportlab generator.
    from .views import download_report_pdf
    response = download_report_pdf(request)
    if response.status_code != 200 or not response.get("Content-Type", "").startswith("application/pdf"):
        message = response.content.decode(errors="ignore")[:200] if hasattr(response, "content") else ""
        return _error(message or "Could not build the report.", 400)
    return response


# ----------------------------------------------------------------------
# School branding (admin only) — mirrors the web branding page
# ----------------------------------------------------------------------
BRANDING_TEXT_FIELDS = ("report_card_name", "head_name", "timetabler_name")
BRANDING_IMAGE_FIELDS = ("logo", "head_signature", "school_stamp", "timetabler_signature")
MAX_IMAGE_BYTES = 3 * 1024 * 1024


def _decode_image_upload(raw, field_name):
    """Decode a data-URI / plain base64 image into a ContentFile."""
    import base64
    from django.core.files.base import ContentFile
    if not isinstance(raw, str):
        return None
    mime = "image/png"
    payload = raw
    if raw.startswith("data:"):
        head, _, payload = raw.partition(",")
        if "image/png" in head:
            mime = "image/png"
        elif "image/jpeg" in head or "image/jpg" in head:
            mime = "image/jpeg"
        else:
            return None
    try:
        blob = base64.b64decode(payload, validate=True)
    except Exception:
        return None
    if not blob or len(blob) > MAX_IMAGE_BYTES:
        return None
    ext = "jpg" if mime == "image/jpeg" else "png"
    return ContentFile(blob, name=f"{field_name}.{ext}")


def _branding_payload(request, branding, school):
    def img_url(f):
        fobj = getattr(branding, f, None)
        if fobj:
            try:
                return request.build_absolute_uri(fobj.url)
            except Exception:
                return None
        return None

    return {
        "school_name": school.name,
        "motto": school.motto or "",
        "address": school.address or "",
        "phone": school.phone or "",
        "report_card_name": branding.report_card_name or "",
        "head_designation": branding.head_designation,
        "head_name": branding.head_name or "",
        "timetabler_name": branding.timetabler_name or "",
        "logo_url": img_url("logo"),
        "head_signature_url": img_url("head_signature"),
        "school_stamp_url": img_url("school_stamp"),
        "timetabler_signature_url": img_url("timetabler_signature"),
    }


@mobile_cors
@mobile_auth()
def mobile_branding(request):
    """GET the school's branding settings; POST updates them (admin only).

    Text fields come as strings; images may be sent as base64 (optionally a
    data-URI) so the app can pick a photo without multipart plumbing.
    """
    denied = _admin_denied(request)
    if denied:
        return denied
    school = request.user.school
    branding, _ = SchoolBranding.objects.get_or_create(school=school)

    if request.method == "GET":
        return JsonResponse({"branding": _branding_payload(request, branding, school)})

    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)

    for field in BRANDING_TEXT_FIELDS:
        if field in data:
            val = (data.get(field) or "").strip()[:255]
            setattr(branding, field, val or None)
    if data.get("head_designation") in dict(SchoolBranding.HeadDesignation.choices):
        branding.head_designation = data["head_designation"]

    for field in ("motto", "address", "phone"):
        if field in data:
            val = (data.get(field) or "").strip()[:255]
            setattr(school, field, val)
    school.save()

    for field in BRANDING_IMAGE_FIELDS:
        raw = data.get(field)
        if not raw:
            continue
        file = _decode_image_upload(raw, field)
        if file is None:
            return _error(f"{field.replace('_', ' ')} must be a PNG or JPEG under 3MB.", 400)
        setattr(branding, field, file)

    branding.save()
    log_activity(request, "Updated school branding via mobile app", category="UPDATE")
    return JsonResponse({"ok": True, "branding": _branding_payload(request, branding, school)})


# ----------------------------------------------------------------------
# Bulk marks upload (any staff member, scope-checked per learner/subject)
# ----------------------------------------------------------------------
@mobile_cors
@require_POST
@mobile_auth()
def mobile_marks_bulk(request):
    """Save a batch of single-score or multi-paper marks in one request.

    Body::
        {
          "assessment_id": 3, "subject_id": 7, "max_score": 100,
          "marks": [
            {"student_id": 12, "score": 78},
            {"admission_number": "ADM001", "score": "Y"},
            {"admission_number": "ADM002", "paper_scores": {"p1": 60, "p2": 50}}
          ]
        }
    """
    from .views import (
        calculate_subject_score, get_subject_assessment_config,
        save_subject_assessment_max_score,
    )

    data = _json_body(request)
    if data is None:
        return _error("Invalid JSON", 400)

    school = request.user.school
    scope = _Scope(request.user)

    assessment = Assessment.objects.filter(
        school=school, pk=data.get("assessment_id"), is_active=True).first()
    subject = Subject.objects.filter(school=school, pk=data.get("subject_id")).first()
    if not assessment or not subject:
        return _error("Pick a valid assessment and subject.", 400)

    rows = data.get("marks")
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        return _error("Provide between 1 and 500 mark rows.", 400)

    cfg = get_subject_assessment_config(school, assessment, subject)
    is_multi = cfg.get("is_multi_paper")
    try:
        max_score = int(data.get("max_score") or cfg.get("max_score") or 100)
    except (TypeError, ValueError):
        return _error("max_score must be a number.", 400)
    if not (1 <= max_score <= 1000):
        return _error("max_score must be between 1 and 1000.", 400)

    created = updated = 0
    skipped = []
    with transaction.atomic():
        for i, row in enumerate(rows):
            tag = row.get("admission_number") or row.get("student_id") or f"row {i + 1}"
            if not isinstance(row, dict):
                skipped.append({"row": str(tag), "reason": "not an object"})
                continue

            student = None
            if row.get("student_id") is not None:
                try:
                    student = Student.objects.get(
                        school=school, pk=int(row["student_id"]), is_alumni=False, is_removed=False)
                except (Student.DoesNotExist, ValueError, TypeError):
                    pass
            elif row.get("admission_number"):
                student = Student.objects.filter(
                    school=school,
                    admission_number__iexact=str(row["admission_number"]).strip(),
                    is_alumni=False, is_removed=False,
                ).first()
            if not student:
                skipped.append({"row": str(tag), "reason": "learner not found"})
                continue
            if not scope.can_mark_subject(subject.pk, student):
                skipped.append({"row": str(tag), "reason": "outside your assigned classes"})
                continue

            ps = row.get("paper_scores")
            if is_multi and isinstance(ps, dict):
                calc = calculate_subject_score(
                    ps, cfg.get("papers_config") or [], cfg.get("calculation_mode", "direct_sum"))
                if not calc or not calc.get("entered_papers"):
                    skipped.append({"row": str(tag), "reason": "no paper scores"})
                    continue
                score_val, mx, paper_scores = calc["total_raw"], calc["total_max"], ps
            else:
                raw = str(row.get("score", "")).strip().upper()
                if raw in ("", "X"):
                    skipped.append({"row": str(tag), "reason": "no score"})
                    continue
                if raw == "Y":
                    score_val = Decimal("-1")   # cancelled marker, matches web upload
                else:
                    try:
                        score_val = Decimal(raw)
                    except InvalidOperation:
                        skipped.append({"row": str(tag), "reason": "bad score"})
                        continue
                    if score_val < 0 or score_val > max_score:
                        skipped.append({"row": str(tag), "reason": f"score outside 0-{max_score}"})
                        continue
                mx, paper_scores = max_score, {}

            _, was = Mark.objects.update_or_create(
                school=school, student=student, assessment=assessment, subject=subject,
                defaults={"score": score_val, "max_score": mx, "paper_scores": paper_scores},
            )
            created += int(was)
            updated += int(not was)

        if not is_multi and (created or updated):
            save_subject_assessment_max_score(school, assessment, subject, max_score)

    log_activity(
        request, f"Mobile bulk marks: {created + updated} saved ({subject.name}, {assessment.name})",
        details=f"{created} new, {updated} updated, {len(skipped)} skipped",
        category="CREATE",
    )
    return JsonResponse({
        "ok": True, "created": created, "updated": updated, "skipped": skipped,
    })


# ----------------------------------------------------------------------
# Extra reports — same generators the site uses
# ----------------------------------------------------------------------
@mobile_cors
@require_GET
@mobile_auth()
def mobile_broadsheet(request):
    """Class scoreboard JSON from the site's broadsheet generator."""
    from .views import broadsheet_view

    denied = _paid_denied(request)
    if denied:
        return denied
    school = request.user.school
    scope = _Scope(request.user)
    stream_id = request.GET.get("stream_id", "")
    grade_id = request.GET.get("grade_id", "")

    params = QueryDict(mutable=True)
    params["format"] = "json"
    if request.GET.get("assessment_id"):
        params["assessment_id"] = request.GET["assessment_id"]
    if request.GET.get("pathway_id"):
        params["pathway_id"] = request.GET["pathway_id"]

    if stream_id.isdigit():
        stream = StreamDefinition.objects.filter(school=school, pk=stream_id).first()
        if not stream:
            return _error("Class not found.", 404)
        teacher = scope.teacher
        allowed = scope.is_admin or (
            teacher and (
                (teacher.is_class_teacher and teacher.assigned_stream_id == stream.id)
                or any(
                    a["stream_id"] == stream.id
                    or (a["stream_id"] is None and a["grade_id"] == stream.grade_id)
                    for a in scope.assignments
                )
            ))
        if not allowed:
            return _error("Only the class teacher, an assigned subject teacher or an admin can view this.", 403)
        params["stream_id"] = stream_id
        params["grade_id"] = str(stream.grade_id)  # broadsheet needs grade_id to bind the assessment
    elif grade_id.isdigit():
        grade = GradeDefinition.objects.filter(school=school, pk=grade_id).first()
        if not grade:
            return _error("Grade not found.", 404)
        teacher = scope.teacher
        allowed = scope.is_admin or (
            teacher and (
                (teacher.is_class_teacher and teacher.assigned_grade_id == grade.id)
                or any(a["grade_id"] == grade.id for a in scope.assignments)
            ))
        if not allowed:
            return _error("Only a teacher assigned to this grade or an admin can view this.", 403)
        params["grade_id"] = grade_id
    else:
        return _error("Pick a class or a grade.", 400)

    request.GET = params
    return broadsheet_view(request)


def _ranking_row(r):
    """Serialize one merit-list row for the app."""
    s = r["student"]
    stream = getattr(s, "stream", None)
    return {
        "id": s.id,
        "name": f"{s.first_name} {s.last_name}".strip(),
        "adm": s.admission_number,
        "stream": stream.name if stream else None,
        "overall_rank": r["overall_rank"],
        "stream_rank": r["stream_rank"],
        # subject_id -> "85 EE1" style display strings, keyed by str(id)
        "subjects": {str(k): v for k, v in r["subject_display"].items()},
        "avg": r["total_avg"],
        "prev_avg": r["prev_avg"],
        "deviation": r["deviation"],
        "avg_points": r["avg_points"],
        "prev_points": r["prev_points"],
        "deviation_points": r["deviation_points"],
        "grade": r["grade"],
        "missing": r["missing_count"],
    }


@mobile_cors
@require_GET
@mobile_auth()
def mobile_rankings(request):
    """Merit list JSON — the same engine as the site's /reports/view-rankings/.

    GET params: grade_id (required), assessments (repeatable) or a
    comma-separated `assessment_ids`, stream_id, pathway_id, system (CBC|844)
    and optional weight_<assessment_id> percentages.
    """
    from .views import _rankings_computed

    if request.user.role != User.Role.ADMIN:
        return _error("Only admins can view rankings.", 403)
    school = request.user.school

    grade_id = request.GET.get("grade_id") or request.GET.get("grade")
    if not grade_id or not str(grade_id).isdigit():
        return _error("Pick a grade.", 400)

    assessment_ids = request.GET.getlist("assessments") or request.GET.getlist("assessment_id")
    if request.GET.get("assessment_ids"):
        assessment_ids += [a for a in request.GET["assessment_ids"].split(",") if a.strip()]
    if not assessment_ids:
        return _error("Pick at least one assessment.", 400)

    params = QueryDict(mutable=True)
    params["grade"] = grade_id
    for aid in assessment_ids:
        params.appendlist("assessments", aid)
    for key in ("stream", "pathway", "grading_system"):
        if request.GET.get(key):
            params[key] = request.GET[key]
    if request.GET.get("stream_id"):
        params["stream"] = request.GET["stream_id"]
    if request.GET.get("pathway_id"):
        params["pathway"] = request.GET["pathway_id"]
    system = (request.GET.get("system") or "").upper()
    if system in ("CBC", "844"):
        params["grading_system"] = system
    for key in request.GET:
        if key.startswith("weight_"):
            params[key] = request.GET[key]

    request.GET = params
    computed = _rankings_computed(request)
    if computed["weights_error"]:
        return _error(computed["weights_error"], 400)

    summary = computed["summary"]
    subject_stats = []
    for sid, st in summary.get("subject_stats", {}).items():
        mi = st.get("most_improved")
        subject_stats.append({
            "id": st["id"],
            "name": st["name"],
            "avg": st["avg"],
            "max": st["max"],
            "teachers": st.get("teachers", []),
            "most_improved": {
                "name": f"{mi['student'].first_name} {mi['student'].last_name}".strip(),
                "adm": mi["student"].admission_number,
                "delta_pct": mi["delta_pct"],
                "delta_pts": mi["delta_pts"],
            } if mi else None,
        })
    subject_stats.sort(key=lambda s: -(s["avg"] or 0))

    grade = computed["grade"]
    return JsonResponse({
        "grade": {"id": grade.id, "name": grade.name},
        "grading_system": computed["grading_system"],
        "has_streams": computed["has_streams"],
        "subjects": [{"id": s.id, "name": s.name} for s in computed["subjects"]],
        "assessments": [
            {"id": a.id, "name": a.name}
            for a in Assessment.objects.filter(id__in=computed["valid_assessment_ids"])
        ],
        "prev_assessment": computed["prev_assessment"].name if computed["prev_assessment"] else None,
        "rankings": [_ranking_row(r) for r in computed["rankings"]],
        "pathway_rankings": [
            {
                "pathway": {"id": pr["pathway"].id, "name": pr["pathway"].name},
                "subjects": [{"id": s.id, "name": s.name} for s in pr["subjects"]],
                "rankings": [_ranking_row(r) for r in pr["rankings"]],
            }
            for pr in computed["pathway_rankings"]
        ],
        "subject_stats": subject_stats,
        "stream_stats": {str(k): v for k, v in summary.get("stream_stats", {}).items()},
        "grade_counts": summary.get("grade_counts", {}),
        "comparison": summary.get("comparison_data", []),
        "selected_pathway": computed["selected_pathway_context"],
    })


@mobile_cors
@require_GET
@mobile_auth()
def mobile_timetable_pdf(request):
    """Timetable PDFs generated by the site, downloadable for offline use."""
    from .views import (
        download_all_teachers_timetable_pdf, download_all_streams_timetable_pdf,
        download_master_timetable_pdf,
    )

    denied = _paid_denied(request)
    if denied:
        return denied
    school = request.user.school
    kind = request.GET.get("kind", "master")

    if kind == "teachers":
        if not scope_admin_or_teacher(request):
            return _error("Not allowed.", 403)
        response = download_all_teachers_timetable_pdf(request)
    elif kind == "streams":
        batch = TimetableBatch.objects.filter(school=school).order_by("-generated_at").first()
        if not batch:
            return _error("No timetable generated yet.", 404)
        response = download_all_streams_timetable_pdf(request, batch.id)
    else:
        response = download_master_timetable_pdf(request)

    if response.status_code != 200 or not response.get("Content-Type", "").startswith("application/pdf"):
        message = response.content.decode(errors="ignore")[:200] if hasattr(response, "content") else ""
        return _error(message or "Could not build the timetable PDF.", 400)
    return response


def scope_admin_or_teacher(request):
    return request.user.role in (User.Role.ADMIN, User.Role.TEACHER)


def _html_report_params(request):
    """Scope-checked params for the site's HTML report view.

    Returns a QueryDict ready for ``request.GET`` — or an error response to
    return directly. Shared by the HTML view and the PDF download endpoints.
    """
    school = request.user.school
    scope = _Scope(request.user)

    params = QueryDict(mutable=True)
    params.setlist("assessment_id", [a for a in request.GET.getlist("assessment_id") if a.isdigit()])
    if not params.getlist("assessment_id"):
        return _error("Pick an assessment.", 400)
    if Assessment.objects.filter(school=school, pk__in=params.getlist("assessment_id")).count() != len(params.getlist("assessment_id")):
        return _error("Pick a valid assessment.", 400)
    params["system"] = request.GET.get("system") if request.GET.get("system") in ("CBC", "844") else "CBC"
    if request.GET.get("ranking_mode") in ("rank", "deviation"):
        params["ranking_mode"] = request.GET["ranking_mode"]
    params["include_ranking"] = "on" if request.GET.get("include_ranking", "on") == "on" else ""
    if request.GET.get("include_fee_balances") == "on":
        params["include_fee_balances"] = "on"
    for aid in params.getlist("assessment_id"):
        if request.GET.get(f"weight_{aid}"):
            params[f"weight_{aid}"] = request.GET[f"weight_{aid}"]

    teacher = scope.teacher
    student_id, stream_id, grade_id = (request.GET.get(k, "") for k in ("student_id", "stream_id", "grade_id"))
    if student_id.isdigit():
        if not scope.students().filter(pk=student_id).exists():
            return _error("You cannot view this learner's report.", 403)
        params["student_id"] = student_id
    elif stream_id.isdigit():
        stream = StreamDefinition.objects.filter(school=school, pk=stream_id).first()
        if not stream:
            return _error("Class not found.", 404)
        if not scope.is_admin and not (teacher and teacher.is_class_teacher
                                       and teacher.assigned_stream_id == stream.id):
            return _error("Only the class teacher or an admin can view class reports.", 403)
        params["stream_id"] = stream_id
        params["grade_id"] = str(stream.grade_id)
    elif grade_id.isdigit():
        grade = GradeDefinition.objects.filter(school=school, pk=grade_id).first()
        if not grade:
            return _error("Grade not found.", 404)
        if not scope.is_admin and not (teacher and teacher.is_class_teacher
                                       and not teacher.assigned_stream_id
                                       and teacher.assigned_grade_id == grade.id):
            return _error("Only the class teacher or an admin can view class reports.", 403)
        params["grade_id"] = grade_id
    elif scope.is_admin:
        return _error("Pick a class or a learner.", 400)
    else:
        # class teachers get their own class automatically, like the site
        if not (teacher and teacher.is_class_teacher):
            return _error("Pick a class or a learner.", 400)
        if teacher.assigned_stream_id:
            params["stream_id"] = str(teacher.assigned_stream_id)
            params["grade_id"] = str(teacher.assigned_grade_id)
        else:
            params["grade_id"] = str(teacher.assigned_grade_id)
    return params


@mobile_cors
@require_GET
@mobile_auth()
def mobile_report_html(request):
    """The site's HTML report card (``generate_reports_html``) for the app."""
    params = _html_report_params(request)
    if not isinstance(params, QueryDict):
        return params
    request.GET = params
    denied = _learner_report_denied(request)
    if denied:
        return denied
    html, response = _site_report_html(request)
    if html is None:
        message = response.content.decode(errors="ignore")[:200] if hasattr(response, "content") else ""
        return _error(message or "Could not build the report.", response.status_code)
    return HttpResponse(html, content_type="text/html; charset=utf-8")


# ----------------------------------------------------------------------
# Timetable generation (admin) — solver runs on the phone
# ----------------------------------------------------------------------
@mobile_cors
@require_GET
@mobile_auth()
def mobile_timetable_options(request):
    """The same options the site's generate page shows: terms, classes,
    period sets per level, and the readiness blockers to clear first."""
    from .models import LearningStage, Room
    denied = _admin_denied(request)
    if denied:
        return denied
    school = request.user.school

    terms = list(AcademicTerm.objects.filter(school=school)
                 .order_by("-year", "name").values("id", "name", "year", "is_active"))
    streams = list(
        StreamDefinition.objects.filter(school=school).select_related("grade")
        .order_by("grade__sequence", "name")
        .values("id", "name", "grade__id", "grade__name", "grade__learning_stage")
    )
    for s in streams:
        s["label"] = f"{s.pop('grade__name')} - {s['name']}"
        s["grade_id"] = s.pop("grade__id")
        s["learning_stage"] = s.pop("grade__learning_stage")
    grades_with_streams = {s["grade_id"] for s in streams}
    for g in GradeDefinition.objects.filter(school=school).exclude(id__in=grades_with_streams):
        streams.append({
            "id": f"g{g.id}", "name": "Whole grade", "label": f"{g.name} - Whole grade",
            "grade_id": g.id, "learning_stage": g.learning_stage,
        })
    streams.sort(key=lambda s: (s.get("label") or "").lower())

    period_groups = {}
    for stage, group in (Period.objects.filter(school=school)
                         .values_list("learning_stage", "period_group")
                         .distinct().order_by("learning_stage", "period_group")):
        period_groups.setdefault(stage, []).append(group)

    blockers = []
    if not AcademicTerm.objects.filter(school=school, is_active=True).exists():
        blockers.append("No active academic term is set.")
    if not Room.objects.filter(school=school).exists():
        blockers.append("No rooms configured.")
    if not Period.objects.filter(school=school).exists():
        blockers.append("No daily periods configured.")
    if not SubjectAssignment.objects.filter(school=school, lessons_per_week__gt=0).exists():
        blockers.append("No lesson time allocations have been set.")
    if not streams:
        blockers.append("No classes or grades have been set up.")

    batches = list(
        TimetableBatch.objects.filter(school=school).order_by("-generated_at")
        .values("id", "learning_stage", "status", "academic_term__name", "generated_at")[:10]
    )
    for b in batches:
        b["term"] = b.pop("academic_term__name")
        b["generated_at"] = b["generated_at"].isoformat() if b["generated_at"] else None

    return JsonResponse({
        "terms": terms, "streams": streams,
        "period_groups": period_groups,
        "learning_stages": [[k, l] for k, l in LearningStage.choices],
        "blockers": blockers, "batches": batches,
    })


@mobile_cors
@require_GET
@mobile_auth()
def mobile_timetable_data(request):
    """Solver input JSON — same payload the site's generate page receives."""
    from .views import timetable_data

    denied = _admin_denied(request)
    if denied:
        return denied
    params = QueryDict(mutable=True)
    if request.GET.get("term_id"):
        params["term_id"] = request.GET["term_id"]
    params.setlist("stream_ids", request.GET.getlist("stream_ids"))
    for key, value in request.GET.items():
        if key.startswith("period_group_"):
            params[key] = value
    request.GET = params
    return timetable_data(request)


@mobile_cors
@require_POST
@mobile_auth()
def mobile_timetable_save(request):
    """Persist a phone-generated timetable batch (same payload as the site)."""
    from .views import save_generated_timetable

    denied = _admin_denied(request)
    if denied:
        return denied
    response = save_generated_timetable(request)
    if response.status_code == 200:
        log_activity(request, "Generated a timetable via the mobile app", category="CREATE")
    return response
