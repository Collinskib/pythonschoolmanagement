import re

from django.core.management.base import BaseCommand

from portal.models import Department, RoleClearance, School, Subject


# Standard Kenyan primary/secondary school clearance departments.
# keywords are matched (word-boundary, case-insensitive) against Subject names
# to auto-link subjects to the owning clearance department.
DEFAULT_DEPARTMENTS = [
    {
        'name': 'Languages', 'code': 'LANG', 'dept_type': Department.DeptType.ACADEMIC,
        'keywords': ['english', 'kiswahili', 'french', 'german', 'arabic', 'literature',
                     'sign language', 'indigenous language', 'mandarin'],
    },
    {
        'name': 'Sciences', 'code': 'SCI', 'dept_type': Department.DeptType.ACADEMIC,
        'keywords': ['biology', 'chemistry', 'physics', 'science', 'integrated science',
                     'general science'],
    },
    {
        'name': 'Mathematics', 'code': 'MATH', 'dept_type': Department.DeptType.ACADEMIC,
        'keywords': ['mathematics', 'maths', 'math', 'numeracy'],
    },
    {
        'name': 'Humanities', 'code': 'HUM', 'dept_type': Department.DeptType.ACADEMIC,
        'keywords': ['history', 'geography', 'cre', 'ire', 'hre', 'religious',
                     'social studies', 'citizenship', 'ethics'],
    },
    {
        'name': 'Technicals', 'code': 'TECH', 'dept_type': Department.DeptType.ACADEMIC,
        'keywords': ['business', 'computer', 'ict', 'home science', 'woodwork', 'metalwork',
                     'drawing', 'design', 'technical', 'electricity', 'aviation',
                     'building', 'power mechanics', 'music', 'art'],
    },
    {
        'name': 'Library', 'code': 'LIB',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.LIBRARIAN,
    },
    {
        'name': 'Finance', 'code': 'FIN',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.FINANCE,
    },
    {
        'name': 'Boarding/Hostel', 'code': 'BOARD',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.BOARDING,
    },
    {
        'name': 'Kitchen & Catering', 'code': 'KITCH',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.KITCHEN,
    },
    {
        'name': 'Farm/Agriculture', 'code': 'FARM',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.FARM,
        'is_conditional': True,
        'keywords': ['agriculture', 'agric', 'farming'],
    },
    {
        'name': 'Games & Sports', 'code': 'GAMES',
        'dept_type': Department.DeptType.OPERATIONAL,
        'role_key': RoleClearance.Role.GAMES,
        'keywords': ['physical education', 'pe', 'sports', 'games', 'swimming'],
    },
]


def _keyword_pattern(keyword):
    return re.compile(r'\b' + re.escape(keyword) + r'\b', re.IGNORECASE)


def seed_clearance_departments_for_school(school):
    """Create the standard clearance departments for a school (idempotent) and
    auto-link matching subjects. Returns (created_count, linked_subject_count)."""
    created_count = 0
    linked_count = 0
    subjects = list(Subject.objects.filter(school=school, is_active=True))

    for spec in DEFAULT_DEPARTMENTS:
        dept, created = Department.objects.get_or_create(
            school=school,
            code=spec['code'],
            defaults={
                'name': spec['name'],
                'dept_type': spec.get('dept_type', Department.DeptType.ACADEMIC),
                'role_key': spec.get('role_key', ''),
                'is_conditional': spec.get('is_conditional', False),
            },
        )
        if created:
            created_count += 1
        else:
            # Keep naming/type canonical without clobbering school customisations.
            updates = []
            if dept.name != spec['name']:
                dept.name = spec['name']
                updates.append('name')
            if updates:
                dept.save(update_fields=updates)

        keywords = spec.get('keywords') or []
        if keywords:
            patterns = [_keyword_pattern(kw) for kw in keywords]
            matched = [s for s in subjects if any(p.search(s.name or '') for p in patterns)]
            for subject in matched:
                if not dept.subjects.filter(pk=subject.pk).exists():
                    dept.subjects.add(subject)
                    linked_count += 1

    return created_count, linked_count


class Command(BaseCommand):
    help = 'Seed standard clearance departments (Languages, Sciences, Finance, Library, ...) for schools.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--school-code',
            dest='school_code',
            help='School code to seed departments for. If omitted, all schools are seeded.',
        )

    def handle(self, *args, **options):
        school_code = options.get('school_code')

        if school_code:
            school = School.objects.filter(code=school_code).first()
            if not school:
                self.stderr.write(self.style.ERROR(f'School with code "{school_code}" not found.'))
                return
            schools = [school]
        else:
            schools = School.objects.all().order_by('name')

        for school in schools:
            created, linked = seed_clearance_departments_for_school(school)
            if created or linked:
                self.stdout.write(self.style.SUCCESS(
                    f'{school.name}: {created} department(s) created, {linked} subject link(s) added.'
                ))
            else:
                self.stdout.write(self.style.NOTICE(f'{school.name}: departments already up to date.'))
