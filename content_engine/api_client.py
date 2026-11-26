"""Site API client — token-authed JSON calls to mwalimuease.com.

Uses BLOG_API_TOKEN from the environment; all endpoints are read/update
of our own content, never third-party writes.
"""

import json
import os
import urllib.error
import urllib.request

from .taxonomy import SITE

TIMEOUT = 30


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def _call(method, path, payload=None):
    token = os.environ.get("BLOG_API_TOKEN", "")
    if not token:
        raise ApiError(0, "BLOG_API_TOKEN not set")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{SITE}{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read().decode("utf-8", "replace"))
    except urllib.error.URLError as e:
        raise ApiError(0, str(e.reason))


def list_posts():
    return _call("GET", "/api/blog/posts/")


def get_post(slug):
    return _call("GET", f"/api/blog/posts/?slug={slug}")


def create_post(title, content, category, summary, status="published"):
    return _call("POST", "/api/blog/create/", {
        "title": title, "content": content, "category": category,
        "summary": summary, "status": status})


def update_post(slug, title=None, content=None, summary=None,
                category=None, status=None):
    payload = {k: v for k, v in {
        "title": title, "content": content, "summary": summary,
        "category": category, "status": status}.items()
        if v is not None}
    return _call("POST", f"/api/blog/posts/{slug}/update/", payload)


def sync_opportunities(opportunities, snapshots=None):
    return _call("POST", "/api/content/sync/", {
        "opportunities": opportunities, "snapshots": snapshots or []})


def next_opportunity(work_type=None):
    path = "/api/content/next/"
    if work_type:
        path += f"?work_type={work_type}"
    return _call("GET", path)


def mark_opportunity(key, status, event=None, detail=None,
                     published_url=None, scores=None,
                     priority_score=None):
    return _call("POST", f"/api/content/{key}/mark/", {
        "status": status, "event": event, "detail": detail,
        "published_url": published_url, "scores": scores,
        "priority_score": priority_score})
