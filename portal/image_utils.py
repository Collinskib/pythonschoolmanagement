"""
Image optimization helpers for uploaded ImageField files.

`optimize_image_upload` should be called from a model's save() before
super().save(). It only processes *new* uploads (uncommitted files),
resizes them to a sane maximum, and re-encodes to WebP — typically
turning multi-megabyte phone photos into ~100-200KB files.
"""
import io
import logging
import os

from django.core.files.base import ContentFile

logger = logging.getLogger(__name__)

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass

MAX_DIMENSION = 1200
WEBP_QUALITY = 82


def optimize_image_upload(fieldfile, max_dimension=MAX_DIMENSION, quality=WEBP_QUALITY):
    """
    Return a compressed WebP ContentFile for a newly uploaded image,
    or None if there is nothing to do (no file / already-committed file /
    unreadable image). Caller assigns the result back to the field.
    """
    if not fieldfile or getattr(fieldfile, '_committed', True):
        return None

    try:
        from PIL import Image
        fieldfile.seek(0)
        img = Image.open(fieldfile)
        img.load()
    except Exception as e:
        logger.warning(f"Image optimization skipped for {fieldfile.name}: {e}")
        try:
            fieldfile.seek(0)
        except Exception:
            pass
        return None

    try:
        if max(img.size) > max_dimension:
            img.thumbnail((max_dimension, max_dimension), Image.LANCZOS)

        has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
        if has_alpha:
            if img.mode != 'RGBA':
                img = img.convert('RGBA')
        elif img.mode != 'RGB':
            img = img.convert('RGB')

        buf = io.BytesIO()
        img.save(buf, 'WEBP', quality=quality, method=4)
        buf.seek(0)

        base = os.path.splitext(fieldfile.name or 'image')[0]
        return ContentFile(buf.read(), name=f"{base}.webp")
    except Exception as e:
        logger.warning(f"Image optimization failed for {fieldfile.name}: {e}")
        try:
            fieldfile.seek(0)
        except Exception:
            pass
        return None


def optimize_image_path(path, max_dimension=MAX_DIMENSION, quality=82):
    """
    Recompress an existing media file in place, keeping its format and
    filename so stored DB references stay valid. Returns bytes saved.
    Used by the compress_media management command.
    """
    from PIL import Image

    original_size = os.path.getsize(path)
    ext = os.path.splitext(path)[1].lower()

    try:
        img = Image.open(path)
        img.load()
    except Exception:
        return 0

    changed = False
    if max(img.size) > max_dimension:
        img.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
        changed = True

    buf = io.BytesIO()
    try:
        if ext in ('.jpg', '.jpeg'):
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(buf, 'JPEG', quality=quality, optimize=True)
            changed = True
        elif ext == '.png':
            has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
            if not has_alpha and img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(buf, 'PNG', optimize=True)
        elif ext == '.webp':
            img.save(buf, 'WEBP', quality=quality, method=4)
            changed = True
        else:
            return 0
    except Exception:
        return 0

    if not changed or buf.tell() >= original_size:
        return 0

    with open(path, 'wb') as f:
        f.write(buf.getvalue())
    return original_size - buf.tell()


def optimize_avatar_upload(fieldfile, size=400, quality=WEBP_QUALITY):
    """Square-crop + resize a newly uploaded profile photo to `size` x `size`
    WebP (staff profile pictures per the upgrade blueprint: stored 400x400).
    Returns a ContentFile or None (same contract as optimize_image_upload)."""
    if not fieldfile or getattr(fieldfile, '_committed', True):
        return None

    try:
        from PIL import Image, ImageOps
        fieldfile.seek(0)
        img = Image.open(fieldfile)
        img.load()
    except Exception as e:
        logger.warning(f"Avatar optimization skipped for {fieldfile.name}: {e}")
        try:
            fieldfile.seek(0)
        except Exception:
            pass
        return None

    try:
        img = ImageOps.exif_transpose(img)
        if img.mode != 'RGB':
            img = img.convert('RGB')
        img = ImageOps.fit(img, (size, size), Image.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, 'WEBP', quality=quality, method=4)
        buf.seek(0)

        base = os.path.splitext(fieldfile.name or 'photo')[0]
        return ContentFile(buf.read(), name=f"{base}.webp")
    except Exception as e:
        logger.warning(f"Avatar optimization failed for {fieldfile.name}: {e}")
        try:
            fieldfile.seek(0)
        except Exception:
            pass
        return None
