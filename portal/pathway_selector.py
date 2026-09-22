import json
import os
import re
from functools import lru_cache

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render

from .models import GradeCategory, GradeDefinition, Pathway, SchoolEnabledPathway, Subject, Track


def _senior_pathway_files():
    """Map SeniorPathway codes to the Excel files in the /pathways directory."""
    return {
        'STEM': {
            'file': 'STEM.xlsx',
            'name': 'STEM',
            'code': 'STEM',
        },
        'SOCIAL_SCIENCES': {
            'file': 'Social_Sciences.xlsx',
            'name': 'Social Sciences',
            'code': 'SOCIAL_SCIENCES',
        },
        'ARTS_SPORTS': {
            'file': 'Arts_and_Sports_Science.xlsx',
            'name': 'Arts and Sports Science',
            'code': 'ARTS_SPORTS',
        },
    }


@lru_cache(maxsize=1)
def _load_excel_combinations():
    """Load the senior-school subject combinations from the Excel files."""
    from openpyxl import load_workbook

    base_dir = getattr(settings, 'BASE_DIR', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    result = {}

    for pathway_code, info in _senior_pathway_files().items():
        file_path = os.path.join(base_dir, 'pathways', info['file'])
        if not os.path.exists(file_path):
            continue

        wb = load_workbook(file_path, read_only=True)
        ws = wb.active
        tracks = {}

        # Columns: Track | Combination Code | Subject 1 | Subject 2 | Subject 3
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or len(row) < 5:
                continue
            track_name, combo_code, s1, s2, s3 = row[0], row[1], row[2], row[3], row[4]
            if not track_name or not combo_code:
                continue

            subjects = [s.strip() for s in (s1, s2, s3) if s and str(s).strip()]
            if not subjects:
                continue

            track_name = str(track_name).strip()
            combo_code = str(combo_code).strip()

            if track_name not in tracks:
                tracks[track_name] = []
            tracks[track_name].append({
                'code': combo_code,
                'subjects': subjects,
            })

        result[pathway_code] = {
            'name': info['name'],
            'code': info['code'],
            'tracks': tracks,
        }

    return result


def _load_json_combinations():
    """Load the senior-school subject combinations from a JSON file."""
    base_dir = getattr(settings, 'BASE_DIR', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    json_path = os.path.join(base_dir, 'pathways', 'extracted_data.json')
    if not os.path.exists(json_path):
        return None

    with open(json_path, 'r') as f:
        raw = json.load(f)

    result = {}
    mapping = _senior_pathway_files()
    for key, info in mapping.items():
        file_data = raw.get(info['file'])
        if not file_data:
            continue

        combinations = file_data.get('Subject Combinations', [])
        tracks = {}

        for row in combinations[1:]:  # skip header
            if not row or len(row) < 5:
                continue
            track_name, combo_code, s1, s2, s3 = row[0], row[1], row[2], row[3], row[4]
            if not track_name or not combo_code:
                continue

            subjects = [s.strip() for s in (s1, s2, s3) if s and str(s).strip()]
            if not subjects:
                continue

            track_name = str(track_name).strip()
            combo_code = str(combo_code).strip()

            if track_name not in tracks:
                tracks[track_name] = []
            tracks[track_name].append({
                'code': combo_code,
                'subjects': subjects,
            })

        result[key] = {
            'name': info['name'],
            'code': info['code'],
            'tracks': tracks,
        }

    return result if result else None


@lru_cache(maxsize=1)
def _load_combinations():
    """Load combinations, preferring the JSON file over the legacy Excel files."""
    data = _load_json_combinations()
    if data:
        return data
    return _load_excel_combinations()


def _subject_code(name):
    """Generate a short code from a subject name."""
    code = re.sub(r'[^A-Za-z0-9]+', '_', str(name)).strip('_').upper()
    return code[:20]


def _senior_grade_category():
    return GradeCategory.objects.get_or_create(
        code='SS_CBC',
        defaults={'name': 'Senior Secondary (CBE)'}
    )[0]


def _senior_grades(school):
    return GradeDefinition.objects.filter(school=school, requires_pathway=True)


def _ensure_senior_school_pathways():
    """Create/update Pathway and Track records from the extracted JSON."""
    data = _load_combinations()

    for pathway_code, info in data.items():
        pathway, _ = Pathway.objects.get_or_create(
            code=pathway_code,
            defaults={'name': info['name']}
        )
        if pathway.name != info['name']:
            pathway.name = info['name']
            pathway.save(update_fields=['name'])

        active_track_names = set(info['tracks'].keys())

        for track_name, combinations in info['tracks'].items():
            track_code = re.sub(r'[^A-Za-z0-9]+', '_', track_name).upper()[:20]

            # DB may be case-insensitive, so fetch by name and rename if needed
            track = Track.objects.filter(pathway=pathway, name=track_name).first()
            if track is None:
                track = Track.objects.create(
                    pathway=pathway,
                    name=track_name,
                    code=track_code,
                    description=f'{track_name} track in {pathway.name}',
                    suggested_subjects=combinations,
                )
            else:
                track.name = track_name
                track.code = track_code
                track.description = f'{track_name} track in {pathway.name}'
                track.suggested_subjects = combinations
                track.save(update_fields=['name', 'code', 'description', 'suggested_subjects'])

        # Remove stale tracks that no longer appear for this pathway
        Track.objects.filter(pathway=pathway).exclude(name__in=active_track_names).delete()

    # Remove stale pathways (e.g. ARTS_AND_SPORTS from old seed data)
    Pathway.objects.exclude(code__in=data.keys()).delete()


def _ensure_subject(school, name, track, pathway_code, is_compulsory=False):
    """Get or create a Subject for a school, avoiding duplicates by name/track."""
    name = str(name).strip()
    if not name:
        return None

    subject = Subject.objects.filter(
        school=school,
        name__iexact=name,
        track=track,
        pathway=pathway_code or 'NONE',
        learning_stage='SENIOR_SCHOOL',
    ).first()

    if not subject:
        subject = Subject.objects.create(
            school=school,
            name=name,
            code=_subject_code(name),
            system='CBC',
            learning_stage='SENIOR_SCHOOL',
            pathway=pathway_code or 'NONE',
            is_compulsory=is_compulsory,
            track=track,
        )
    else:
        # Make sure flags are up to date
        changed = False
        if subject.is_compulsory != is_compulsory:
            subject.is_compulsory = is_compulsory
            changed = True
        if pathway_code and subject.pathway == 'NONE' and pathway_code != 'NONE':
            subject.pathway = pathway_code
            changed = True
        if track and subject.track != track:
            subject.track = track
            changed = True
        if changed:
            subject.save(update_fields=['is_compulsory', 'pathway', 'track'])

    # Attach to the senior secondary grade category and all senior grades
    ss_cat = _senior_grade_category()
    if ss_cat not in subject.grade_categories.all():
        subject.grade_categories.add(ss_cat)

    for grade in _senior_grades(school):
        if not grade.available_subjects.filter(pk=subject.pk).exists():
            grade.available_subjects.add(subject)

    return subject


def _ensure_ict_subject(school, enabled):
    """Create/update a global ICT Skills subject and add/remove it from senior grades."""
    name = 'ICT Skills'
    subject = Subject.objects.filter(
        school=school,
        name__iexact=name,
        track=None,
        pathway='NONE',
        learning_stage='SENIOR_SCHOOL',
    ).first()

    if not subject:
        subject = Subject.objects.create(
            school=school,
            name=name,
            code=_subject_code(name),
            system='CBC',
            learning_stage='SENIOR_SCHOOL',
            pathway='NONE',
            is_compulsory=enabled,
            track=None,
        )
    elif subject.is_compulsory != enabled:
        subject.is_compulsory = enabled
        subject.save(update_fields=['is_compulsory'])

    ss_cat = _senior_grade_category()
    senior_grades = _senior_grades(school)

    if enabled:
        if ss_cat not in subject.grade_categories.all():
            subject.grade_categories.add(ss_cat)
        for grade in senior_grades:
            if not grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.add(subject)
    else:
        if ss_cat in subject.grade_categories.all():
            subject.grade_categories.remove(ss_cat)
        for grade in senior_grades:
            if grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.remove(subject)

    return subject


def _ensure_physical_education_subject(school, enabled):
    """Create/update a global Physical Education subject and add/remove it from senior grades."""
    name = 'Physical Education'
    subject = Subject.objects.filter(
        school=school,
        name__iexact=name,
        track=None,
        pathway='NONE',
        learning_stage='SENIOR_SCHOOL',
    ).first()

    if not subject:
        subject = Subject.objects.create(
            school=school,
            name=name,
            code=_subject_code(name),
            system='CBC',
            learning_stage='SENIOR_SCHOOL',
            pathway='NONE',
            is_compulsory=enabled,
            track=None,
        )
    elif subject.is_compulsory != enabled:
        subject.is_compulsory = enabled
        subject.save(update_fields=['is_compulsory'])

    ss_cat = _senior_grade_category()
    senior_grades = _senior_grades(school)

    if enabled:
        if ss_cat not in subject.grade_categories.all():
            subject.grade_categories.add(ss_cat)
        for grade in senior_grades:
            if not grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.add(subject)
    else:
        if ss_cat in subject.grade_categories.all():
            subject.grade_categories.remove(ss_cat)
        for grade in senior_grades:
            if grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.remove(subject)

    return subject


def _ensure_pastoral_studies_subject(school, enabled):
    """Create/update a global Pastoral Studies subject and add/remove it from senior grades."""
    name = 'Pastoral Studies'
    subject = Subject.objects.filter(
        school=school,
        name__iexact=name,
        track=None,
        pathway='NONE',
        learning_stage='SENIOR_SCHOOL',
    ).first()

    if not subject:
        subject = Subject.objects.create(
            school=school,
            name=name,
            code=_subject_code(name),
            system='CBC',
            learning_stage='SENIOR_SCHOOL',
            pathway='NONE',
            is_compulsory=enabled,
            track=None,
        )
    elif subject.is_compulsory != enabled:
        subject.is_compulsory = enabled
        subject.save(update_fields=['is_compulsory'])

    ss_cat = _senior_grade_category()
    senior_grades = _senior_grades(school)

    if enabled:
        if ss_cat not in subject.grade_categories.all():
            subject.grade_categories.add(ss_cat)
        for grade in senior_grades:
            if not grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.add(subject)
    else:
        if ss_cat in subject.grade_categories.all():
            subject.grade_categories.remove(ss_cat)
        for grade in senior_grades:
            if grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.remove(subject)

    return subject


def _ensure_custom_compulsory_subject(school, name):
    """Create/update a custom globally compulsory senior subject."""
    name = str(name).strip()
    if not name:
        return None
    return _ensure_subject(
        school=school,
        name=name,
        track=None,
        pathway_code='NONE',
        is_compulsory=True,
    )


def _ensure_compulsory_subjects(school, pathway_code):
    """Create the 4 compulsory senior subjects for a pathway."""
    compulsory = [
        ('English', 'NONE'),
        ('Kiswahili / Kenyan Sign Language (KSL)', 'NONE'),
        ('Community Service Learning (CSL)', 'NONE'),
    ]

    if pathway_code == 'STEM':
        compulsory.append(('Core Mathematics (STEM)', 'STEM'))
    else:
        # Social Sciences and Arts and Sports Science each get their own Essential Mathematics
        compulsory.append(('Essential Mathematics', pathway_code))

    for name, sub_pathway in compulsory:
        _ensure_subject(
            school=school,
            name=name,
            track=None,
            pathway_code=sub_pathway,
            is_compulsory=True,
        )


def _pathway_data_for_template():
    """Build the data structure the template expects from the DB."""
    data = {}
    for pathway in Pathway.objects.prefetch_related('tracks').all():
        tracks = {}
        for track in pathway.tracks.all():
            tracks[track.name] = track.suggested_subjects or []
        data[pathway.name] = tracks
    return data


@login_required
def senior_school_pathway_selector(request):
    """Senior School Pathway Selector for Grade 10, 11, 12 students."""
    school = request.user.school

    # Ensure the requires_pathway flag is current for this school's grades
    for grade in GradeDefinition.objects.filter(school=school):
        grade.save()

    has_senior_secondary = GradeDefinition.objects.filter(
        school=school,
        requires_pathway=True
    ).exists()

    if not has_senior_secondary:
        messages.warning(request, "Pathway selector is only available for Grade 10, 11, and 12.")
        return redirect('portal:subject_setup')

    _ensure_senior_school_pathways()

    # Enable all senior pathways for this school
    for pathway in Pathway.objects.all():
        SchoolEnabledPathway.objects.update_or_create(
            school=school,
            pathway=pathway,
            defaults={'enabled': True}
        )

    context = {
        'school': school,
        'pathway_data': _pathway_data_for_template(),
        'has_senior_secondary': has_senior_secondary,
    }

    return render(request, 'portal/senior_school_pathway_selector.html', context)


@login_required
def load_pathway_configuration(request):
    """Load the school's saved pathway subject selections."""
    school = request.user.school

    enabled_pathways = {}
    for sep in SchoolEnabledPathway.objects.filter(school=school, enabled=True).select_related('pathway'):
        enabled_pathways[sep.pathway.name] = True

    # Fallback: if no pathways are explicitly enabled, enable all
    if not enabled_pathways:
        for pathway in Pathway.objects.all():
            enabled_pathways[pathway.name] = True

    # Build enabled (elective) subjects by track from Subject records
    enabled_subjects = {}
    for subject in Subject.objects.filter(
        school=school,
        track__isnull=False,
        is_compulsory=False,
    ).select_related('track__pathway'):
        key = f"{subject.track.pathway.name}-{subject.track.name}"
        if key not in enabled_subjects:
            enabled_subjects[key] = []
        enabled_subjects[key].append(subject.name)

    ict_enabled = Subject.objects.filter(
        school=school,
        name__iexact='ICT Skills',
        is_compulsory=True,
        learning_stage='SENIOR_SCHOOL',
    ).exists()

    pe_enabled = Subject.objects.filter(
        school=school,
        name__iexact='Physical Education',
        is_compulsory=True,
        learning_stage='SENIOR_SCHOOL',
    ).exists()

    pastoral_enabled = Subject.objects.filter(
        school=school,
        name__iexact='Pastoral Studies',
        is_compulsory=True,
        learning_stage='SENIOR_SCHOOL',
    ).exists()

    base_global_compulsory = [
        'English',
        'Kiswahili / Kenyan Sign Language (KSL)',
        'Community Service Learning (CSL)',
        'ICT Skills',
        'Physical Education',
        'Pastoral Studies',
    ]
    custom_compulsory = list(Subject.objects.filter(
        school=school,
        learning_stage='SENIOR_SCHOOL',
        track=None,
        pathway='NONE',
        is_compulsory=True,
    ).exclude(
        name__in=base_global_compulsory
    ).values_list('name', flat=True))

    return JsonResponse({
        'success': True,
        'enabled_pathways': enabled_pathways,
        'enabled_subjects': enabled_subjects,
        'ict_enabled': ict_enabled,
        'pe_enabled': pe_enabled,
        'pastoral_enabled': pastoral_enabled,
        'custom_compulsory': custom_compulsory,
    })


@login_required
def save_pathway_configuration(request):
    """Save the school's pathway subject selections as Subject records."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid request method'})

    school = request.user.school

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'})

    enabled_subjects = data.get('enabled_subjects', {})
    enabled_pathways = data.get('enabled_pathways', {})
    ict_enabled = data.get('ict_enabled', False)
    pe_enabled = data.get('pe_enabled', False)
    pastoral_enabled = data.get('pastoral_enabled', False)
    custom_compulsory = [str(n).strip() for n in data.get('custom_compulsory', []) if str(n).strip()]

    # Ensure pathways exist and set enabled flags
    _ensure_senior_school_pathways()
    for pathway in Pathway.objects.all():
        SchoolEnabledPathway.objects.update_or_create(
            school=school,
            pathway=pathway,
            defaults={'enabled': enabled_pathways.get(pathway.name, True)}
        )

    # Determine which pathways are enabled for track-list updates
    enabled_pathway_names = [name for name, val in enabled_pathways.items() if val]
    enabled_pathway_objs = list(Pathway.objects.filter(name__in=enabled_pathway_names))

    # Save electives per track and prune removed ones
    for key, subject_names in enabled_subjects.items():
        parts = key.split('-', 1)
        if len(parts) != 2:
            continue
        pathway_name, track_name = parts

        pathway = Pathway.objects.filter(name__iexact=pathway_name).first()
        if not pathway:
            continue

        track = Track.objects.filter(pathway=pathway, name__iexact=track_name).first()
        if not track:
            continue

        # Normalize names
        desired_names = [str(n).strip() for n in subject_names if str(n).strip()]

        # Create/update selected subjects
        for name in desired_names:
            _ensure_subject(school, name, track, pathway.code, is_compulsory=False)

        # Remove unselected elective subjects for this track
        Subject.objects.filter(
            school=school,
            track=track,
            is_compulsory=False,
        ).exclude(name__in=desired_names).delete()

    # Ensure global optional compulsory subjects are configured
    _ensure_ict_subject(school, ict_enabled)
    _ensure_physical_education_subject(school, pe_enabled)
    _ensure_pastoral_studies_subject(school, pastoral_enabled)

    # Ensure custom global compulsory subjects
    for name in custom_compulsory:
        _ensure_custom_compulsory_subject(school, name)

    # Disable any global compulsory subjects that are no longer in the active lists
    base_global_compulsory = [
        'English',
        'Kiswahili / Kenyan Sign Language (KSL)',
        'Community Service Learning (CSL)',
        'ICT Skills',
        'Physical Education',
        'Pastoral Studies',
    ]
    protected_global = base_global_compulsory + custom_compulsory
    for subject in Subject.objects.filter(
        school=school,
        learning_stage='SENIOR_SCHOOL',
        track=None,
        pathway='NONE',
        is_compulsory=True,
    ).exclude(name__in=protected_global):
        subject.is_compulsory = False
        subject.save(update_fields=['is_compulsory'])
        ss_cat = _senior_grade_category()
        if ss_cat in subject.grade_categories.all():
            subject.grade_categories.remove(ss_cat)
        for grade in _senior_grades(school):
            if grade.available_subjects.filter(pk=subject.pk).exists():
                grade.available_subjects.remove(subject)

    # Auto-save compulsory subjects for every enabled pathway
    for pathway in enabled_pathway_objs:
        _ensure_compulsory_subjects(school, pathway.code)

    # Update track subject ID lists so marks entry and other places can read them
    for pathway in enabled_pathway_objs:
        compulsory_ids = set(Subject.objects.filter(
            school=school,
            is_compulsory=True,
            pathway__in=[pathway.code, 'NONE'],
            learning_stage='SENIOR_SCHOOL',
        ).exclude(
            name='Essential Mathematics',
            pathway='NONE',
        ).values_list('id', flat=True))

        for track in pathway.tracks.all():
            elective_ids = set(Subject.objects.filter(
                school=school,
                track=track,
                is_compulsory=False,
            ).values_list('id', flat=True))

            track.compulsory_subjects = list(compulsory_ids)
            track.available_subjects = list(compulsory_ids | elective_ids)
            track.save(update_fields=['compulsory_subjects', 'available_subjects'])

    return JsonResponse({'success': True, 'message': 'Configuration saved successfully'})
