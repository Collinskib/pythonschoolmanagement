import json

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, login as django_login, logout as django_logout
from django.db import models
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from .models import BlogCategory, BlogPost, ContentOpportunity, \
    ContentPerformanceSnapshot, GradeDefinition, School, Student, \
    TeacherProfile, User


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


def _blog_token_ok(request):
    provided = request.headers.get("Authorization", "").replace("Bearer", "").strip()
    expected = getattr(settings, "BLOG_API_TOKEN", "")
    return bool(expected) and provided == expected


@require_http_methods(["GET"])
def blog_api_list(request):
    """Token-authed list of blog posts for agent dedupe.

    GET /api/blog/posts/            -> [{slug,title,category,status,updated_at}]
    GET /api/blog/posts/?slug=x     -> single post incl. content (for refresh)
    """
    if not _blog_token_ok(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    slug = request.GET.get("slug")
    if slug:
        try:
            p = BlogPost.objects.select_related("category").get(slug=slug)
        except BlogPost.DoesNotExist:
            return JsonResponse({"error": "not found"}, status=404)
        return JsonResponse({"post": {
            "slug": p.slug, "title": p.title, "content": p.content,
            "summary": p.summary, "category": p.category.name,
            "status": p.status,
            "updated_at": p.updated_at.isoformat(),
            "url": p.get_absolute_url()}})

    posts = [{
        "slug": p.slug, "title": p.title, "category": p.category.name,
        "status": p.status, "updated_at": p.updated_at.isoformat(),
        "url": p.get_absolute_url(),
    } for p in BlogPost.objects.select_related("category").order_by("-created_at")]
    return JsonResponse({"posts": posts})


@csrf_exempt
@require_POST
def blog_api_update(request, slug):
    """Update an existing post (refresh workflow). Same auth as create."""
    if not _blog_token_ok(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    try:
        post = BlogPost.objects.get(slug=slug)
    except BlogPost.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    changed = []
    if payload.get("title"):
        post.title = payload["title"].strip()[:255]
        changed.append("title")
    if payload.get("content"):
        post.content = payload["content"].strip()
        changed.append("content")
    if payload.get("summary"):
        post.summary = payload["summary"].strip()[:250]
        changed.append("summary")
    if payload.get("category"):
        post.category, _ = BlogCategory.objects.get_or_create(
            name=payload["category"].strip(),
            defaults={"slug": slugify(payload["category"].strip())})
        changed.append("category")
    if payload.get("status") in (BlogPost.Status.DRAFT,
                                 BlogPost.Status.PUBLISHED):
        post.status = payload["status"]
        changed.append("status")

    if not changed:
        return JsonResponse({"error": "nothing to update"}, status=400)
    post.save()
    return JsonResponse({"success": True, "slug": post.slug,
                         "changed": changed,
                         "url": post.get_absolute_url()})


_OPP_FIELDS = (
    "topic", "proposed_headline", "primary_keyword", "related_keywords",
    "search_intent", "target_audience", "pillar", "evidence",
    "competitor_urls", "content_gaps", "work_type", "product_feature",
    "authoritative_sources", "requires_verification", "scores",
    "priority_score", "target_url", "discovered_via", "key",
)


@csrf_exempt
@require_POST
def content_api_sync(request):
    """Bulk upsert of opportunities + GSC page snapshots from the engine."""
    if not _blog_token_ok(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    created = updated = skipped = 0
    for raw in (payload.get("opportunities") or [])[:1000]:
        key = str(raw.get("key") or "")[:180]
        if not key:
            skipped += 1
            continue
        defaults = {f: raw[f] for f in _OPP_FIELDS if f in raw and f != "key"}
        if "work_type" in defaults and \
                defaults["work_type"] not in ContentOpportunity.WorkType.values:
            defaults.pop("work_type")
        _, was_created = ContentOpportunity.objects.update_or_create(
            key=key, defaults=defaults)
        created += was_created
        updated += not was_created

    snaps = 0
    for s in (payload.get("snapshots") or [])[:2000]:
        if not s.get("page") or not s.get("date"):
            continue
        ContentPerformanceSnapshot.objects.update_or_create(
            page=s["page"][:255], date=s["date"],
            defaults={
                "clicks": int(s.get("clicks", 0)),
                "impressions": int(s.get("impressions", 0)),
                "ctr": float(s.get("ctr", 0)),
                "position": float(s.get("position", 0)),
                "queries": s.get("queries") or [],
            })
        snaps += 1

    return JsonResponse({"success": True, "created": created,
                         "updated": updated, "skipped": skipped,
                         "snapshots": snaps})


@require_http_methods(["GET"])
def content_api_next(request):
    """Best pending opportunity for a run.

    Order: approved first (manual override wins), then priority score.
    `work_type` filter optional. In-progress items older than a day are
    considered abandoned and become eligible again.
    """
    if not _blog_token_ok(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    stale = timezone.now() - timedelta(hours=24)
    qs = ContentOpportunity.objects.filter(
        Q(status=ContentOpportunity.Status.APPROVED) |
        Q(status=ContentOpportunity.Status.DISCOVERED) |
        Q(status=ContentOpportunity.Status.IN_PROGRESS,
          updated_at__lt=stale))
    wt = request.GET.get("work_type")
    if wt:
        qs = qs.filter(work_type=wt)
    opp = qs.order_by(
        models.Case(
            models.When(status=ContentOpportunity.Status.APPROVED, then=0),
            default=1),
        "-priority_score").first()
    if not opp:
        return JsonResponse({"opportunity": None})
    # Claim it so concurrent runs don't pick the same item; claims go
    # stale after 24h and become eligible again per the filter above.
    opp.status = ContentOpportunity.Status.IN_PROGRESS
    log = list(opp.log or [])
    log.append({"at": timezone.now().isoformat(), "event": "claimed",
                "detail": ""})
    opp.log = log[-50:]
    opp.save()
    return JsonResponse({"opportunity": _opp_payload(opp)})


def _opp_payload(o):
    return {
        "key": o.key, "topic": o.topic,
        "proposed_headline": o.proposed_headline,
        "primary_keyword": o.primary_keyword,
        "related_keywords": o.related_keywords,
        "search_intent": o.search_intent,
        "target_audience": o.target_audience, "pillar": o.pillar,
        "evidence": o.evidence, "competitor_urls": o.competitor_urls,
        "content_gaps": o.content_gaps, "work_type": o.work_type,
        "product_feature": o.product_feature,
        "authoritative_sources": o.authoritative_sources,
        "requires_verification": o.requires_verification,
        "scores": o.scores, "priority_score": o.priority_score,
        "status": o.status, "target_url": o.target_url,
        "discovered_via": o.discovered_via,
    }


@csrf_exempt
@require_POST
def content_api_mark(request, key):
    """Transition an opportunity's status and append to its log."""
    if not _blog_token_ok(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    try:
        opp = ContentOpportunity.objects.get(key=key)
    except ContentOpportunity.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    status_val = payload.get("status")
    if status_val not in ContentOpportunity.Status.values:
        return JsonResponse({"error": "bad status"}, status=400)

    opp.status = status_val
    if payload.get("published_url"):
        opp.published_url = payload["published_url"][:255]
    if payload.get("scores"):
        opp.scores = payload["scores"]
    if payload.get("priority_score") is not None:
        opp.priority_score = float(payload["priority_score"])

    entry = {"at": timezone.now().isoformat(),
             "event": payload.get("event") or status_val,
             "detail": (payload.get("detail") or "")[:500]}
    log = list(opp.log or [])
    log.append(entry)
    opp.log = log[-50:]
    opp.save()
    return JsonResponse({"success": True, "key": opp.key,
                         "status": opp.status})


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

    student_count = Student.objects.filter(school=school, is_alumni=False, is_removed=False).count()
    teacher_count = TeacherProfile.objects.filter(school=school).count()
    grade_count = GradeDefinition.objects.filter(school=school).count()

    recent_students = list(
        Student.objects.filter(school=school, is_alumni=False, is_removed=False)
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
