"""Set up the headteacher and generate signature images.

Run:  venv/bin/python scripts/seed_signatures.py

- Creates a headteacher TeacherProfile + login for Kissawai Comprehensive
- Sets SchoolBranding.head_name / head_designation / head_signature
- Generates a script-font signature PNG for every teacher (class teachers
  included) and stores it on TeacherProfile.signature

Idempotent — re-running regenerates signatures but keeps accounts.
"""
import io
import math
import os
import random
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

from django.core.files.base import ContentFile  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from portal.models import (  # noqa: E402
    LearningStage, School, SchoolBranding, TeacherProfile, User,
)

SCHOOL_ID = 4
TEACHER_PASSWORD = 'Teacher@123'
HEAD_FIRST, HEAD_LAST = 'Elizabeth', 'Chepkemoi'

FONT_PATH = '/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf'
INK = (23, 37, 126, 255)  # dark blue ballpoint


def make_signature_png(name: str, seed: int) -> bytes:
    """Render a handwritten-looking signature: cursive name, slight tilt,
    and an underline flourish. Transparent background PNG."""
    rng = random.Random(seed)
    W, H = 640, 220
    img = Image.new('RGBA', (W, H), (0, 0, 0, 0))

    # --- name in cursive on its own layer so we can tilt it ---
    layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    size = 92
    font = ImageFont.truetype(FONT_PATH, size)
    bbox = ld.textbbox((0, 0), name, font=font)
    while bbox[2] - bbox[0] > W - 120 and size > 40:
        size -= 4
        font = ImageFont.truetype(FONT_PATH, size)
        bbox = ld.textbbox((0, 0), name, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    ld.text(((W - tw) // 2 - bbox[0], (H - th) // 2 - bbox[1] - 14),
            name, font=font, fill=INK)
    layer = layer.rotate(rng.uniform(-7, -3), resample=Image.BICUBIC,
                         center=(W // 2, H // 2))
    img.alpha_composite(layer)

    # --- flourish: sweeping underline with tapered ends ---
    draw = ImageDraw.Draw(img)
    x0, x1 = 70, W - 70 - rng.randint(0, 60)
    y0 = H * 0.74
    pts = []
    for x in range(x0, x1, 5):
        t = (x - x0) / (x1 - x0)
        y = y0 + math.sin(t * math.pi * 1.4) * 16 * (1 - t * 0.5) \
            + rng.uniform(-1.6, 1.6)
        pts.append((x, y))
    draw.line(pts, fill=INK, width=3, joint='curve')
    # second lighter pass for an ink-variation look
    pts2 = [(x, y + 2) for x, y in pts]
    draw.line(pts2, fill=(23, 37, 126, 140), width=1, joint='curve')

    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return buf.getvalue()


def assign_signature(field_owner, field_name: str, name: str, seed: int):
    png = make_signature_png(name, seed)
    setattr(field_owner, field_name,
            ContentFile(png, name=f"{field_name}_{uuid.uuid4()}.png"))


school = School.objects.get(id=SCHOOL_ID)
print(f"School: {school.name}")

# --- 1. Headteacher profile + login ---------------------------------------
head = TeacherProfile.objects.filter(
    school=school, first_name=HEAD_FIRST, last_name=HEAD_LAST,
).first()
if head is None:
    head = TeacherProfile(
        school=school, first_name=HEAD_FIRST, last_name=HEAD_LAST,
        assigned_level=LearningStage.JUNIOR_SCHOOL,
    )
    head.save()  # auto-creates user
head.must_change_password = False
head.save()
u = head.user
u.set_password(TEACHER_PASSWORD)
u.role = User.Role.TEACHER
u.first_name, u.last_name = HEAD_FIRST, HEAD_LAST
u.save()
print(f"Headteacher login: {u.username} / {TEACHER_PASSWORD}")

# --- 2. Signatures for every teacher (incl. class teachers) ----------------
teachers = list(TeacherProfile.objects.filter(school=school).order_by('id'))
for i, tp in enumerate(teachers):
    assign_signature(tp, 'signature', f"{tp.first_name} {tp.last_name}", seed=1000 + i)
    tp.save(update_fields=['signature'])
    print(f"  signature -> {tp.first_name} {tp.last_name}"
          f"{' (class teacher)' if tp.is_class_teacher else ''}")

# --- 3. School branding: head name + signature ------------------------------
branding, _ = SchoolBranding.objects.get_or_create(school=school)
branding.head_designation = SchoolBranding.HeadDesignation.PRINCIPAL
branding.head_name = f"{HEAD_FIRST} {HEAD_LAST}"
assign_signature(branding, 'head_signature', f"{HEAD_FIRST} {HEAD_LAST}", seed=42)
branding.timetabler_name = branding.timetabler_name or 'Daniel Wekesa'
branding.save()
print(f"Branding: {branding.head_name} ({branding.get_head_designation_display()}),"
      f" head_signature={branding.head_signature.name}")

print("\nDone.")
