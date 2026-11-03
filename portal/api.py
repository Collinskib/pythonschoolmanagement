import json

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, login as django_login, logout as django_logout
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from .models import BlogCategory, BlogPost, GradeDefinition, School, Student, TeacherProfile, User


@csrf_exempt
@require_POST
def blog_api_create(request):
    """
    Token-authenticated API to create blog posts remotely.

    Header:
        Authorization: Bearer <BLOG_API_TOKEN>

    JSON body:
        {
            "title": "Post Title",
            "content": "Post content...",
            "category": "News",          // optional, defaults to 'News'
            "category_id": 1,            // optional
            "category_slug": "news",     // optional
            "summary": "Short summary",  // optional, defaults to first 250 chars of content
            "status": "published",       // optional, default 'published' ('draft' or 'published')
            "is_breaking": false         // optional
        }
    """
    provided_token = request.headers.get("Authorization", "").replace("Bearer", "").strip()
    expected_token = getattr(settings, "BLOG_API_TOKEN", "")

    if not expected_token or provided_token != expected_token:
        return JsonResponse({"error": "Unauthorized"}, status=401)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    title = (payload.get("title") or "").strip()
    content = (payload.get("content") or "").strip()

    if not title:
        return JsonResponse({"error": "title is required"}, status=400)
    if not content:
        return JsonResponse({"error": "content is required"}, status=400)

    # Resolve category
    category = None
    if payload.get("category_id"):
        try:
            category = BlogCategory.objects.get(pk=payload["category_id"])
        except BlogCategory.DoesNotExist:
            return JsonResponse({"error": "category_id not found"}, status=404)
    elif payload.get("category_slug"):
        try:
            category = BlogCategory.objects.get(slug=payload["category_slug"])
        except BlogCategory.DoesNotExist:
            return JsonResponse({"error": "category_slug not found"}, status=404)
    else:
        category_name = (payload.get("category") or "News").strip() or "News"
        category, _ = BlogCategory.objects.get_or_create(
            name=category_name,
            defaults={"slug": slugify(category_name)},
        )

    # Generate a unique slug
    base_slug = slugify(title) or "post"
    slug = base_slug
    counter = 1
    while BlogPost.objects.filter(slug=slug).exists():
        slug = f"{base_slug}-{counter}"
        counter += 1

    summary = (payload.get("summary") or content[:250]).strip()[:250]
    status_val = payload.get("status", BlogPost.Status.PUBLISHED)
    if status_val not in (BlogPost.Status.DRAFT, BlogPost.Status.PUBLISHED):
        status_val = BlogPost.Status.PUBLISHED

    post = BlogPost.objects.create(
        title=title,
        slug=slug,
        category=category,
        content=content,
        summary=summary,
        status=status_val,
        is_breaking=bool(payload.get("is_breaking", False)),
    )

    return JsonResponse(
        {
            "success": True,
            "post_id": post.pk,
            "title": post.title,
            "slug": post.slug,
            "url": post.get_absolute_url(),
        },
        status=201,
    )


# CORS helpers for the Next.js frontend
_ALLOWED_ORIGINS = {
    "http://127.0.0.1:3000",
    "http://localhost:3000",
}


def _cors_headers(response, request):
    origin = request.headers.get("Origin", "")
    # In DEBUG allow any local frontend origin (e.g. 10.18.5.100:3000).
    if settings.DEBUG and origin:
        response["Access-Control-Allow-Origin"] = origin
    elif origin in _ALLOWED_ORIGINS:
        response["Access-Control-Allow-Origin"] = origin
    response["Access-Control-Allow-Credentials"] = "true"
    response["Access-Control-Allow-Headers"] = "Content-Type"
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def _cors_json(data, request, status=200):
    response = JsonResponse(data, status=status)
    return _cors_headers(response, request)


def _cors_options(request):
    response = HttpResponse()
    return _cors_headers(response, request)


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
def api_login(request):
    if request.method == "OPTIONS":
        return _cors_options(request)

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        return _cors_json({"error": "Invalid JSON"}, request, 400)

    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""
    school_code = (payload.get("school_code") or "").upper().strip()

    user = authenticate(request, username=username, password=password)
    if not user:
        return _cors_json({"error": "Invalid credentials"}, request, 401)

    # Support staff log in without a school code
    if user.role == User.Role.SUPPORT_STAFF:
        if user.school:
            django_login(request, user)
        else:
            return _cors_json({"error": "No school linked"}, request, 403)
    else:
        if user.school and user.school.code == school_code:
            django_login(request, user)
        else:
            return _cors_json({"error": "School code does not match"}, request, 403)

    school = user.school
    if not school.is_paid and school.pro_expiry_date is None:
        try:
            school.is_paid = True
            school.pro_expiry_date = timezone.now().date() + timedelta(days=40)
            school.save(update_fields=["is_paid", "pro_expiry_date"])
        except Exception:
            pass

    return _cors_json(
        {
            "success": True,
            "user": {
                "username": user.username,
                "first_name": user.first_name,
                "role": user.get_role_display(),
                "is_admin": user.role == User.Role.ADMIN,
                "school": {
                    "name": school.name,
                    "code": school.code,
                    "is_paid": school.is_paid,
                    "pro_expiry_date": (
                        school.pro_expiry_date.isoformat()
                        if school.pro_expiry_date
                        else None
                    ),
                },
            },
        },
        request,
    )


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
def api_logout(request):
    if request.method == "OPTIONS":
        return _cors_options(request)
    django_logout(request)
    return _cors_json({"success": True}, request)


@require_http_methods(["GET", "OPTIONS"])
def api_dashboard(request):
    if request.method == "OPTIONS":
        return _cors_options(request)

    if not request.user.is_authenticated:
        return _cors_json({"error": "Not authenticated"}, request, 401)

    user = request.user
    if user.role in (User.Role.SUPPORT_STAFF, User.Role.PARENT):
        return _cors_json({"error": "Use the dedicated portal"}, request, 403)

    school = user.school
    if not school:
        return _cors_json({"error": "No school linked"}, request, 403)

    student_count = Student.objects.filter(school=school, is_alumni=False).count()
    teacher_count = TeacherProfile.objects.filter(school=school).count()
    grade_count = GradeDefinition.objects.filter(school=school).count()

    recent_students = list(
        Student.objects.filter(school=school, is_alumni=False)
        .order_by("-id")[:5]
        .values("first_name", "last_name", "admission_number", "gender")
    )

    return _cors_json(
        {
            "school": {
                "name": school.name,
                "code": school.code,
                "is_paid": school.is_paid,
                "pro_expiry_date": (
                    school.pro_expiry_date.isoformat()
                    if school.pro_expiry_date
                    else None
                ),
            },
            "user": {
                "username": user.username,
                "first_name": user.first_name,
                "role": user.get_role_display(),
                "is_admin": user.role == User.Role.ADMIN,
            },
            "student_count": student_count,
            "teacher_count": teacher_count,
            "grade_count": grade_count,
            "recent_students": recent_students,
        },
        request,
    )
