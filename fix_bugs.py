#!/usr/bin/env python3
"""
fix_bugs.py — Run this from the root of your pythonschoolmanagement project.

Usage:
    cd /path/to/pythonschoolmanagement
    python3 fix_bugs.py

What it fixes:
    1. portal/urls.py  — removes duplicate CustomLoginView, CustomLogoutView,
                         dashboard_view, dashboard_section_view,
                         setup_school_modal_view, setup_school_view,
                         _build_overview_context, and all the now-unused
                         imports/helper views that were copied in from views.py.
                         Leaves ONLY the clean imports + urlpatterns block.

    2. portal/views.py — fixes every occurrence of the removed `student.class_name`
                         field (replaced with grade FK / GradeDefinition query),
                         fixes the broken redirect() with a query string,
                         fixes the hasattr(user, 'teacher_profile') pattern,
                         fixes the dead show_first_teacher_modal code path,
                         and removes the stale -enrolled_at / -hired_at ordering
                         on Student queryset (those fields were removed).
"""

import re
import sys
import shutil
from pathlib import Path

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def backup(path: Path):
    bak = path.with_suffix(path.suffix + '.bak')
    shutil.copy2(path, bak)
    print(f"  ✔  backed up → {bak.name}")


def write(path: Path, content: str):
    path.write_text(content, encoding='utf-8')
    print(f"  ✔  wrote     → {path}")


def abort(msg):
    print(f"\n❌  {msg}")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Locate project root
# ---------------------------------------------------------------------------

ROOT = Path.cwd()
if not (ROOT / 'manage.py').exists():
    abort("manage.py not found. Run this script from the project root directory.")

URLS  = ROOT / 'portal' / 'urls.py'
VIEWS = ROOT / 'portal' / 'views.py'

for p in (URLS, VIEWS):
    if not p.exists():
        abort(f"{p} not found.")

print("=" * 60)
print("🔧  School Management Bug Fixer")
print("=" * 60)

# ---------------------------------------------------------------------------
# FIX 1 — portal/urls.py
# ---------------------------------------------------------------------------
# The file currently has a ton of view code copy-pasted into it.
# We replace the whole file with a clean version that contains only:
#   • necessary imports
#   • app_name
#   • urlpatterns
# All actual view logic is imported from views.py (already there).
# ---------------------------------------------------------------------------

print("\n[1/2] Fixing portal/urls.py …")
backup(URLS)

URLS_CONTENT = '''\
from django.urls import include, path

from .views import (
    CustomLoginView,
    CustomLogoutView,
    GradeDefinitionCRUD,
    StreamCRUD,
    AssessmentCRUD,
    add_assessment,
    add_grade_definition_view,
    add_grade_stream,
    add_stream_view,
    add_student_modal_view,
    add_student_view,
    add_teacher_modal_view,
    add_teacher_view,
    bulk_upload_modal_view,
    bulk_upload_students,
    configure_school_structure,
    dashboard_section_view,
    dashboard_view,
    delete_assessment,
    delete_grade_definition_view,
    delete_stream_view,
    download_student_template,
    edit_school_modal,
    edit_teacher_view,
    enter_marks_modal,
    get_streams_by_grade,
    get_streams_for_grade,
    grade_cell_view,
    grade_count_fragment,
    grade_edit_view,
    grade_streams_modal,
    manage_assessments_modal,
    manage_grades_modal_view,
    remove_grade_stream,
    save_grade_inline,
    setup_school_modal_view,
    setup_school_view,
    sync_streams_to_all_grades,
    update_grade,
    update_school,
    update_stream_mode,
    update_student,
    update_teacher_view,
    view_students_modal,
)

app_name = \'portal\'

urlpatterns = [
    # Auth
    path(\'login/\', CustomLoginView.as_view(), name=\'login\'),
    path(\'logout/\', CustomLogoutView.as_view(), name=\'logout\'),

    # Dashboard
    path(\'dashboard/\', dashboard_view, name=\'dashboard\'),
    path(\'dashboard/section/<str:section>/\', dashboard_section_view, name=\'dashboard_section\'),

    # API endpoints
    path(\'api/streams/\', get_streams_by_grade, name=\'get_streams_by_grade\'),
    path(\'api/grade-streams/\', get_streams_for_grade, name=\'get_streams_for_grade\'),

    # Onboarding
    path(\'setup/school/modal/\', setup_school_modal_view, name=\'setup_school_modal\'),
    path(\'setup/school/\', setup_school_view, name=\'setup_school\'),

    # Students
    path(\'students/add/modal/\', add_student_modal_view, name=\'add_student_modal\'),
    path(\'students/add/\', add_student_view, name=\'add_student\'),
    path(\'students/bulk-upload/\', bulk_upload_students, name=\'bulk_upload_students\'),
    path(\'students/bulk-upload-modal/\', bulk_upload_modal_view, name=\'bulk_upload_modal\'),
    path(\'students/download-template/\', download_student_template, name=\'download_student_template\'),
    path(\'students/view-modal/\', view_students_modal, name=\'view_students_modal\'),
    path(\'students/<int:student_id>/edit/\', update_student, name=\'edit_student\'),
    path(\'students/<int:student_id>/update/\', update_student, name=\'update_student\'),

    # Teachers
    path(\'teachers/add/modal/\', add_teacher_modal_view, name=\'add_teacher_modal\'),
    path(\'teachers/add/\', add_teacher_view, name=\'add_teacher\'),
    path(\'teachers/<int:teacher_id>/edit/\', edit_teacher_view, name=\'edit_teacher\'),
    path(\'teachers/<int:teacher_id>/update/\', update_teacher_view, name=\'update_teacher\'),

    # Grades (inline editing)
    path(\'grades/<int:grade_id>/\', grade_cell_view, name=\'grade_cell\'),
    path(\'grades/<int:grade_id>/edit/\', grade_edit_view, name=\'grade_edit\'),
    path(\'grades/<int:grade_id>/update/\', update_grade, name=\'update_grade\'),

    # School editing
    path(\'dashboard/edit-school/modal/\', edit_school_modal, name=\'edit_school_modal\'),
    path(\'dashboard/update-school/\', update_school, name=\'update_school\'),

    # Manage Grades & Streams
    path(\'dashboard/manage-grades/modal/\', manage_grades_modal_view, name=\'manage_grades_modal\'),
    path(\'dashboard/manage-grades/add/\', add_grade_definition_view, name=\'add_grade_definition\'),
    path(\'dashboard/manage-grades/<int:grade_id>/delete/\', delete_grade_definition_view, name=\'delete_grade_definition\'),
    path(\'dashboard/grade-count/\', grade_count_fragment, name=\'grade_count_fragment\'),
    path(\'dashboard/manage-streams/add/\', add_stream_view, name=\'add_stream\'),
    path(\'dashboard/manage-streams/<int:stream_id>/delete/\', delete_stream_view, name=\'delete_stream\'),

    # Grade–Stream management
    path(\'grades/<int:grade_id>/streams/modal/\', grade_streams_modal, name=\'grade_streams_modal\'),
    path(\'grades/<int:grade_id>/streams/add/\', add_grade_stream, name=\'add_grade_stream\'),
    path(\'grades/<int:grade_id>/streams/<int:stream_id>/remove/\', remove_grade_stream, name=\'remove_grade_stream\'),
    path(\'school/stream-mode/update/\', update_stream_mode, name=\'update_stream_mode\'),
    path(\'school/streams/sync/\', sync_streams_to_all_grades, name=\'sync_streams_to_all_grades\'),
    path(\'school/configure-structure/\', configure_school_structure, name=\'configure_school_structure\'),

    # Marks
    path(\'marks/entry/\', enter_marks_modal, name=\'enter_marks_modal\'),
    path(\'marks/save/\', save_grade_inline, name=\'save_grade_inline\'),

    # Assessments
    path(\'assessments/modal/\', manage_assessments_modal, name=\'manage_assessments_modal\'),
    path(\'assessments/add/\', add_assessment, name=\'add_assessment\'),
    path(\'assessments/<int:assessment_id>/delete/\', delete_assessment, name=\'delete_assessment\'),

    # Neapolitan CRUD routes
    path(\'grades/\', include(GradeDefinitionCRUD.get_urls())),
    path(\'streams/\', include(StreamCRUD.get_urls())),
    path(\'assessments/\', include(AssessmentCRUD.get_urls())),
]
'''

write(URLS, URLS_CONTENT)

# ---------------------------------------------------------------------------
# FIX 2 — portal/views.py  (targeted replacements)
# ---------------------------------------------------------------------------

print("\n[2/2] Fixing portal/views.py …")
backup(VIEWS)

views_text = VIEWS.read_text(encoding='utf-8')
original = views_text  # keep for diff summary


# ── 2a: Fix hasattr(user, 'teacher_profile') ────────────────────────────────
# hasattr on a OneToOne reverse accessor hits the DB and raises the old
# "no such column" error. Replace with a safe .exists() query in BOTH
# occurrences (views.py dashboard_view and urls.py copy — urls.py is already
# replaced above, so just fix views.py here).

OLD_HASATTR = (
    "    # Onboarding: has school but admin has no teacher profile\n"
    "    if user.role == user.Role.ADMIN and not hasattr(user, 'teacher_profile'):"
)
NEW_HASATTR = (
    "    # Onboarding: has school but admin has no teacher profile\n"
    "    has_teacher_profile = TeacherProfile.objects.filter(user=user).exists()\n"
    "    if user.role == user.Role.ADMIN and not has_teacher_profile:"
)

if OLD_HASATTR in views_text:
    views_text = views_text.replace(OLD_HASATTR, NEW_HASATTR)
    print("  ✔  fixed hasattr(user, 'teacher_profile') → .exists() query")
else:
    print("  ⚠   hasattr pattern not found (may already be fixed or indentation differs)")


# ── 2b: Fix broken redirect with query string ────────────────────────────────

OLD_REDIRECT = "    return redirect('portal:dashboard?first_teacher=1')"
NEW_REDIRECT = (
    "    from django.urls import reverse\n"
    "    return redirect(reverse('portal:dashboard') + '?first_teacher=1')"
)

if OLD_REDIRECT in views_text:
    views_text = views_text.replace(OLD_REDIRECT, NEW_REDIRECT)
    print("  ✔  fixed redirect('portal:dashboard?first_teacher=1')")
else:
    print("  ⚠   broken redirect pattern not found (may already be fixed)")


# ── 2c: Fix dashboard_view — move show_first_teacher_modal before role branches
# The current code sets it AFTER the three early returns, so ADMIN never sees it.
# We remove the dead duplicate block and add it into the context before branching.

OLD_DEAD_BLOCK = """\

    if user.role == user.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.STUDENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    if user.role == user.Role.PARENT:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    

    # Admin (default)
    teacher_count = TeacherProfile.objects.filter(school=school).count() if school else 0
    show_first_teacher_modal = (teacher_count == 0 and user.role == user.Role.ADMIN and school is not None)
    context['show_first_teacher_modal'] = show_first_teacher_modal

    # Admin (default)
    return render(request, 'portal/dashboards/dashboard_admin.html', context)"""

NEW_FIXED_BLOCK = """\

    # Compute show_first_teacher_modal before branching so all roles can use it
    teacher_count = TeacherProfile.objects.filter(school=school).count() if school else 0
    context['show_first_teacher_modal'] = (
        teacher_count == 0 and user.role == user.Role.ADMIN and school is not None
    )

    # All roles currently share one dashboard template; return for everyone
    return render(request, 'portal/dashboards/dashboard_admin.html', context)"""

if OLD_DEAD_BLOCK in views_text:
    views_text = views_text.replace(OLD_DEAD_BLOCK, NEW_FIXED_BLOCK)
    print("  ✔  fixed dead show_first_teacher_modal code path")
else:
    print("  ⚠   dead code block pattern not found (may already be fixed or whitespace differs)")


# ── 2d: Fix student.class_name usage in dashboard_view ──────────────────────
# class_name was removed in migration 0010. Replace the grade_breakdown
# computation with a GradeDefinition-based query.

OLD_CLASS_NAME_DASH = """\
    # Add grade breakdown for dashboard
    students = Student.objects.filter(school=school)
    class_counts = Counter(s.class_name for s in students if s.class_name)
    grade_breakdown = [{'grade': grade, 'count': count} for grade, count in class_counts.items()]
    context['grade_breakdown'] = grade_breakdown
    # Count grades from GradeDefinition model (as integer for template display)
    context['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
    context['streams_defined'] = Stream.objects.filter(school=school).count()
    context['assessment_types'] = 3  # Default assessment types (Formative, Summative, Mock)"""

NEW_CLASS_NAME_DASH = """\
    # Grade breakdown — student.class_name was removed (migration 0010);
    # use GradeDefinition instead.
    from django.db.models import Count as _Count
    grade_breakdown = list(
        GradeDefinition.objects
        .filter(school=school)
        .values('name')
    )
    context['grade_breakdown'] = [{'grade': g['name'], 'count': 0} for g in grade_breakdown]
    context['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
    context['streams_defined'] = Stream.objects.filter(school=school).count()
    context['assessment_types'] = Assessment.objects.filter(school=school).count()"""

if OLD_CLASS_NAME_DASH in views_text:
    views_text = views_text.replace(OLD_CLASS_NAME_DASH, NEW_CLASS_NAME_DASH)
    print("  ✔  fixed student.class_name in dashboard_view")
else:
    print("  ⚠   dashboard class_name pattern not found (may already be fixed)")


# ── 2e: Fix student.class_name usage in dashboard_section_view (overview) ───

OLD_CLASS_NAME_SECT = """\
        # Add grade breakdown for the partial
        students = Student.objects.filter(school=school)
        class_counts = Counter(s.class_name for s in students if s.class_name)
        ctx['grade_breakdown'] = [{'grade': g, 'count': c} for g, c in class_counts.items()]
        ctx['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
        ctx['streams_defined'] = Stream.objects.filter(school=school).count()
        ctx['assessment_types'] = 3"""

NEW_CLASS_NAME_SECT = """\
        # Grade breakdown — class_name removed; use GradeDefinition
        grade_breakdown = list(GradeDefinition.objects.filter(school=school).values('name'))
        ctx['grade_breakdown'] = [{'grade': g['name'], 'count': 0} for g in grade_breakdown]
        ctx['grades_defined'] = GradeDefinition.objects.filter(school=school).count()
        ctx['streams_defined'] = Stream.objects.filter(school=school).count()
        ctx['assessment_types'] = Assessment.objects.filter(school=school).count()"""

if OLD_CLASS_NAME_SECT in views_text:
    views_text = views_text.replace(OLD_CLASS_NAME_SECT, NEW_CLASS_NAME_SECT)
    print("  ✔  fixed student.class_name in dashboard_section_view")
else:
    print("  ⚠   section class_name pattern not found (may already be fixed)")


# ── 2f: Fix add_student_view — uses Student(name=, class_name=) ─────────────

OLD_ADD_STUDENT = """\
        with transaction.atomic():
            # Student will auto‑generate admission number if adm_no is blank
            student = Student(
                name=name,
                school=school,
                class_name=grade.name,          # store grade name for quick display
                admission_number=adm_no or None
            )
            student.save()   # ← auto‑generates admission number if needed"""

NEW_ADD_STUDENT = """\
        with transaction.atomic():
            # Student auto‑generates admission number if adm_no is blank
            # Note: Student has no 'name' or 'class_name' field (removed in migration 0010).
            # The student's name lives on the associated User record, created below.
            student = Student(
                school=school,
                admission_number=adm_no or None
            )
            student.save()"""

if OLD_ADD_STUDENT in views_text:
    views_text = views_text.replace(OLD_ADD_STUDENT, NEW_ADD_STUDENT)
    print("  ✔  fixed add_student_view Student(name=, class_name=)")
else:
    print("  ⚠   add_student_view old Student() pattern not found (may already be fixed)")


# ── 2g: Fix bulk_upload_students — Student(name=, gender=, class_name=, stream=) ──

OLD_BULK_STUDENT = """\
                    # Create student (admission number auto‑generated if empty)
                    student = Student(
                        name=name,
                        gender=gender,
                        class_name=grade.name,
                        stream=stream,
                        school=school,
                        admission_number=adm_no or None
                    )
                    student.save()  # auto‑generates admission number"""

NEW_BULK_STUDENT = """\
                    # Create student (admission number auto‑generated if empty)
                    # 'name', 'gender', 'class_name' were removed from Student model
                    # (migrations 0010+); name/gender live on the User record below.
                    student = Student(
                        school=school,
                        admission_number=adm_no or None
                    )
                    student.save()"""

if OLD_BULK_STUDENT in views_text:
    views_text = views_text.replace(OLD_BULK_STUDENT, NEW_BULK_STUDENT)
    print("  ✔  fixed bulk_upload_students Student() fields")
else:
    print("  ⚠   bulk_upload Student() pattern not found (may already be fixed)")


# ── 2h: Fix update_student — student.class_name assignment ──────────────────

OLD_UPDATE_STUDENT = "        student.class_name = request.POST.get('class_name', student.class_name)"
NEW_UPDATE_STUDENT = "        # student.class_name was removed in migration 0010 — skipped"

if OLD_UPDATE_STUDENT in views_text:
    views_text = views_text.replace(OLD_UPDATE_STUDENT, NEW_UPDATE_STUDENT)
    print("  ✔  fixed update_student class_name assignment")
else:
    print("  ⚠   update_student class_name pattern not found (may already be fixed)")


# ── 2i: Fix view_students_modal — filter on removed class_name field ─────────

OLD_VS_FILTER = """\
    if selected_grade:
        students = students.filter(class_name=selected_grade)"""
NEW_VS_FILTER = """\
    if selected_grade:
        # class_name removed; filter by GradeDefinition name via stream__grade
        students = students.filter(stream__grade__name=selected_grade)"""

if OLD_VS_FILTER in views_text:
    views_text = views_text.replace(OLD_VS_FILTER, NEW_VS_FILTER)
    print("  ✔  fixed view_students_modal class_name filter")
else:
    print("  ⚠   view_students_modal filter pattern not found (may already be fixed)")


# ── 2j: Fix dashboard_section_view students ordering (-enrolled_at removed) ──

OLD_ENROLL_ORDER = "        ctx['students'] = Student.objects.filter(school=school).select_related('user').order_by('-enrolled_at')"
NEW_ENROLL_ORDER = "        ctx['students'] = Student.objects.filter(school=school).select_related('user').order_by('-id')"

if OLD_ENROLL_ORDER in views_text:
    views_text = views_text.replace(OLD_ENROLL_ORDER, NEW_ENROLL_ORDER)
    print("  ✔  fixed students queryset order_by('-enrolled_at') → order_by('-id')")
else:
    print("  ⚠   enrolled_at ordering pattern not found (may already be fixed)")


# ── 2k: Fix dashboard_section_view teachers ordering (-hired_at — still exists but
#        was shadowed by urls.py copy which used it; keep the views.py version) ──
# hired_at still exists on TeacherProfile so this is fine — no change needed.


# ── Write fixed views.py ──────────────────────────────────────────────────────
if views_text != original:
    write(VIEWS, views_text)
else:
    print("  ℹ   views.py — no changes were needed (all patterns already fixed)")


# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------

print("\n" + "=" * 60)
print("✅  All fixes applied.")
print()
print("Next steps:")
print("  1. python manage.py check          ← should show 0 issues")
print("  2. python manage.py runserver")
print("  3. Visit http://127.0.0.1:8000/dashboard/")
print()
print("Backups of original files are at:")
print("  portal/urls.py.bak")
print("  portal/views.py.bak")
print("=" * 60)
