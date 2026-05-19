#!/usr/bin/env python3
import re
from pathlib import Path

# Fix models.py
models_path = Path("portal/models.py")
if models_path.exists():
    content = models_path.read_text()
    # Replace the broken stream_mode line
    content = re.sub(
        r"stream_mode = models\.CharField\(.*?\)",
        '''stream_mode = models.CharField(
        max_length=20,
        choices=[('per_grade', 'Per-grade streams'), ('global', 'Same streams for all grades'), ('none', 'No streams')],
        default='per_grade',
    )''',
        content,
        flags=re.DOTALL
    )
    # Fix Stream model unique_together
    content = re.sub(
        r"unique_together = \[\(['\"]school['\"], ['\"]grade['\"], ['\"]name['\"]\)\]",
        "unique_together = [('school', 'grade', 'name')]",
        content
    )
    models_path.write_text(content)
    print("✅ Fixed models.py")

# Fix views.py - ensure Stream is imported and new views are added correctly
views_path = Path("portal/views.py")
if views_path.exists():
    content = views_path.read_text()
    # Add Stream to imports if missing
    if "from .models import" in content and "Stream" not in content:
        content = content.replace(
            "from .models import Attendance, Grade, GradeDefinition, School, Student, TeacherProfile, User",
            "from .models import Attendance, Grade, GradeDefinition, School, Stream, Student, TeacherProfile, User"
        )
    # Remove any backslash-escaped quotes in the newly added functions
    content = content.replace("\\'", "'")
    views_path.write_text(content)
    print("✅ Fixed views.py")

# Fix urls.py - remove duplicate patterns if any
urls_path = Path("portal/urls.py")
if urls_path.exists():
    content = urls_path.read_text()
    # Remove any duplicate lines (simple deduplication)
    lines = content.splitlines()
    seen = set()
    new_lines = []
    for line in lines:
        if "grade_streams_modal" in line and line in seen:
            continue
        if "add_grade_stream" in line and line in seen:
            continue
        if "remove_grade_stream" in line and line in seen:
            continue
        if "update_stream_mode" in line and line in seen:
            continue
        seen.add(line)
        new_lines.append(line)
    urls_path.write_text("\n".join(new_lines))
    print("✅ Fixed urls.py")

print("Done! Now run: python manage.py makemigrations")
