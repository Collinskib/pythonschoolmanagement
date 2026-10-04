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
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET, require_POST

from .middleware import log_activity
from .models import (
    AcademicTerm, Assessment, AssessmentSubjectMaxScore, Attendance, GradeDefinition,
    Mark, MobileAuthToken, MobileSyncOp, Period, Referral, School, StreamDefinition,
    Student, StudentFee, Subject, SubjectAssignment, TimetableBatch,
    TimetableEntry, Transaction, User,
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
        response["Access-Control-Expose-Headers"] = "ETag, X-Server-Time"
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
        notify_cc = [e for e in getattr(settings, "SCHOOL_APPROVAL_NOTIFY_CC", [
            "collinskibowen@gmail.com", "wecarecenter790@gmail.com"
        ]) if e != notify_email]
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
        qs = Student.objects.filter(school=self.school, is_alumni=False)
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
        batches = TimetableBatch.objects.filter(
            school=school, academic_term=term, status=TimetableBatch.Status.PUBLISHED,
        )
        entries = TimetableEntry.objects.filter(school=school, batch__in=batches).select_related(
            "assignment__subject", "assignment__teacher", "elective_group_subject__subject",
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
            continue
        existing = current.get(student.id)
        if synced_at and existing and existing.date_modified > synced_at:
            conflicts.append(student.id)
            continue
        raw = rec.get("score")
        if raw in (None, ""):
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

    txn = Transaction.objects.create(
        school=scope.school, student_fee=fee, amount=amount, method=method,
        reference=(data.get("reference") or "")[:100],
    )
    fee.refresh_from_db()
    log_activity(request, f"Mobile: payment KSH {amount} for {fee.student}",
                 details=f"{method} {txn.reference}", category="CREATE")
    return {"transaction_id": txn.id, "paid": _num(fee.amount_paid), "status": fee.status}


OP_HANDLERS = {
    "attendance": _apply_attendance,
    "marks": _apply_marks,
    "payment": _apply_payment,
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
