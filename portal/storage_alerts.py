"""Disk-space monitoring for uploaded media.

Surfaces a warning in the Django admin and on the Hub manage page when the
volume holding MEDIA_ROOT is running low, nudging superusers to host large
files on an external service and paste a link instead of uploading them.
"""
import os
import shutil

from django.conf import settings
from django.core.cache import cache

_GIB = 1024 ** 3

_STATUS_KEY = 'portal:storage_status'
_MEDIA_SIZE_KEY = 'portal:media_size_bytes'
_MISSING = object()


def _setting(name, default):
    return getattr(settings, name, default)


def _media_size_bytes(root):
    """Total size of MEDIA_ROOT, cached — walking the tree on every admin
    page load would get expensive as uploads grow."""
    cached = cache.get(_MEDIA_SIZE_KEY, _MISSING)
    if cached is not _MISSING:
        return cached
    total = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                try:
                    total += os.path.getsize(os.path.join(dirpath, fname))
                except OSError:
                    continue
    except OSError:
        total = None
    if total is not None:
        cache.set(_MEDIA_SIZE_KEY, total,
                  _setting('STORAGE_MEDIA_SIZE_TTL', 3600))
    return total


def _hub_upload_count():
    """Files superusers have uploaded to the Mwalimu Hub (resources + member
    documents). These are platform-wide, so heavy use eats storage that
    paying schools rely on — counted separately from the disk check."""
    try:
        from portal.models_portals import HubMemberDocument, HubResource
        return (HubResource.objects.exclude(document='').count()
                + HubMemberDocument.objects.exclude(file='').count())
    except Exception:
        return None


def _compute_status():
    media_root = getattr(settings, 'MEDIA_ROOT', None)
    probe = media_root or settings.BASE_DIR
    try:
        usage = shutil.disk_usage(probe)
    except (OSError, TypeError, ValueError):
        return None

    total, free = usage.total, usage.free
    free_ratio = free / total if total else 0.0

    warn_bytes = _setting('STORAGE_WARN_FREE_BYTES', 5 * _GIB)
    crit_bytes = _setting('STORAGE_CRIT_FREE_BYTES', 1 * _GIB)
    warn_ratio = _setting('STORAGE_WARN_FREE_RATIO', 0.10)
    crit_ratio = _setting('STORAGE_CRIT_FREE_RATIO', 0.03)

    if free < crit_bytes or free_ratio < crit_ratio:
        level = 'critical'
    elif free < warn_bytes or free_ratio < warn_ratio:
        level = 'warning'
    else:
        level = 'ok'

    media_bytes = _media_size_bytes(media_root) if media_root else None

    upload_count = _hub_upload_count()
    upload_warn_count = _setting('HUB_UPLOAD_WARN_COUNT', 5)
    over_quota = (upload_count is not None
                  and upload_count > upload_warn_count)

    return {
        'level': level,
        'over_quota': over_quota,
        'upload_count': upload_count,
        'upload_warn_count': upload_warn_count,
        'free_bytes': free,
        'total_bytes': total,
        'used_pct': round(100 * (1 - free_ratio)),
        'free_gb': round(free / _GIB, 1),
        'total_gb': round(total / _GIB, 1),
        'media_bytes': media_bytes,
        'media_gb': (round(media_bytes / _GIB, 2)
                     if media_bytes is not None else None),
    }


def get_storage_status():
    """Disk status of the MEDIA_ROOT volume, or None if it can't be read.
    Cached briefly — statvfs is cheap but the media tree walk is not."""
    cached = cache.get(_STATUS_KEY, _MISSING)
    if cached is not _MISSING:
        return cached or None
    status = _compute_status()
    cache.set(_STATUS_KEY, status if status is not None else False,
              _setting('STORAGE_STATUS_TTL', 300))
    return status
