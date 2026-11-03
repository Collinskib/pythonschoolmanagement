from django.core.management.base import BaseCommand
from django.db import transaction

from portal.models import (
    School,
    Subject,
    GradeDefinition,
    LearningStage,
    SeniorPathway,
)


class Command(BaseCommand):
    help = 'Seed basic Kenyan CBC subjects and grade definitions for a school.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--school-code',
            dest='school_code',
            help='School code to seed the curriculum for. Defaults to the first available school.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Validate the seed without saving changes.',
        )

    def handle(self, *args, **options):
        school_code = options.get('school_code')
        dry_run = options.get('dry_run')

        school = self.get_school(school_code)
        if not school:
            self.stderr.write(self.style.ERROR('No school found to seed.'))
            return

        self.stdout.write(self.style.NOTICE(f'Seeding CBC curriculum for school: {school.name}'))

        with transaction.atomic():
            kindergarten_subjects = [
                {'name': 'Language and Literacy', 'code': 'KDLIT', 'is_compulsory': True},
                {'name': 'Numeracy', 'code': 'KDNUM', 'is_compulsory': True},
                {'name': 'Creative Arts', 'code': 'KDART', 'is_compulsory': True},
                {'name': 'Physical Education', 'code': 'KDPE', 'is_compulsory': True},
                {'name': 'Environmental Awareness', 'code': 'KDENV', 'is_compulsory': True},
            ]

            primary_subjects = [
                {'name': 'English', 'code': 'ENG', 'is_compulsory': True},
                {'name': 'Kiswahili', 'code': 'KIS', 'is_compulsory': True},
                {'name': 'Mathematics', 'code': 'MAT', 'is_compulsory': True},
                {'name': 'Science', 'code': 'SCI', 'is_compulsory': True},
                {'name': 'Social Studies', 'code': 'SSA', 'is_compulsory': True},
                {'name': 'Creative Arts', 'code': 'ART', 'is_compulsory': True},
                {'name': 'Health Education', 'code': 'HED', 'is_compulsory': False},
                {'name': 'ICT', 'code': 'ICT', 'is_compulsory': False},
            ]

            junior_core = [
                {'name': 'English', 'code': 'ENG', 'is_compulsory': True},
                {'name': 'Kiswahili', 'code': 'KIS', 'is_compulsory': True},
                {'name': 'Mathematics', 'code': 'MAT', 'is_compulsory': True},
                {'name': 'Science', 'code': 'SCI', 'is_compulsory': True},
                {'name': 'Social Studies', 'code': 'SSA', 'is_compulsory': True},
                {'name': 'Creative Arts', 'code': 'ART', 'is_compulsory': True},
                {'name': 'Physical Education', 'code': 'PE', 'is_compulsory': True},
            ]
            junior_electives = [
                {'name': 'Business Studies', 'code': 'BUS', 'is_compulsory': False},
                {'name': 'French', 'code': 'FRN', 'is_compulsory': False},
                {'name': 'Home Science', 'code': 'HSC', 'is_compulsory': False},
                {'name': 'Agriculture', 'code': 'AGR', 'is_compulsory': False},
                {'name': 'ICT', 'code': 'ICT', 'is_compulsory': False},
            ]

            senior_stem = [
                {'name': 'Mathematics', 'code': 'MAT', 'is_compulsory': True},
                {'name': 'Biology', 'code': 'BIO', 'is_compulsory': True},
                {'name': 'Physics', 'code': 'PHY', 'is_compulsory': True},
                {'name': 'Chemistry', 'code': 'CHE', 'is_compulsory': True},
                {'name': 'Computer Studies', 'code': 'COM', 'is_compulsory': False},
                {'name': 'Engineering Drawing', 'code': 'ENGD', 'is_compulsory': False},
            ]

            senior_social = [
                {'name': 'English', 'code': 'ENG', 'is_compulsory': True},
                {'name': 'Kiswahili', 'code': 'KIS', 'is_compulsory': True},
                {'name': 'History and Government', 'code': 'HGS', 'is_compulsory': True},
                {'name': 'Geography', 'code': 'GEO', 'is_compulsory': True},
                {'name': 'Business Studies', 'code': 'BUS', 'is_compulsory': False},
                {'name': 'Economics', 'code': 'ECO', 'is_compulsory': False},
            ]

            senior_arts = [
                {'name': 'English', 'code': 'ENG', 'is_compulsory': True},
                {'name': 'Kiswahili', 'code': 'KIS', 'is_compulsory': True},
                {'name': 'Art and Design', 'code': 'ART', 'is_compulsory': True},
                {'name': 'Physical Education', 'code': 'PE', 'is_compulsory': True},
                {'name': 'Music', 'code': 'MUS', 'is_compulsory': False},
                {'name': 'Theatre Arts', 'code': 'THA', 'is_compulsory': False},
            ]

            saved_subjects = {}
            for subject_data in kindergarten_subjects + primary_subjects + junior_core + junior_electives + senior_stem + senior_social + senior_arts:
                subject, created = Subject.objects.update_or_create(
                    school=school,
                    code=subject_data['code'],
                    defaults={
                        'name': subject_data['name'],
                        'learning_stage': self.get_stage_for_subject(subject_data),
                        'pathway': self.get_pathway_for_subject(subject_data),
                        'is_compulsory': subject_data['is_compulsory'],
                        'description': f"CBC subject {subject_data['name']}",
                    },
                )
                saved_subjects[subject.code] = subject
                if created:
                    self.stdout.write(self.style.SUCCESS(f"Created subject: {subject.name}"))

            grade_definitions = [
                {
                    'name': 'Kindergarten',
                    'learning_stage': LearningStage.KINDERGARTEN,
                    'pathway': SeniorPathway.NONE,
                    'min_subjects': 5,
                    'max_subjects': 6,
                    'subject_codes': [s['code'] for s in kindergarten_subjects],
                },
                {
                    'name': 'Primary School',
                    'learning_stage': LearningStage.PRIMARY,
                    'pathway': SeniorPathway.NONE,
                    'min_subjects': 6,
                    'max_subjects': 8,
                    'subject_codes': [s['code'] for s in primary_subjects],
                },
                {
                    'name': 'Junior School',
                    'learning_stage': LearningStage.JUNIOR_SCHOOL,
                    'pathway': SeniorPathway.NONE,
                    'min_subjects': 7,
                    'max_subjects': 9,
                    'subject_codes': [s['code'] for s in junior_core + junior_electives],
                },
                {
                    'name': 'Senior School - STEM',
                    'learning_stage': LearningStage.SENIOR_SCHOOL,
                    'pathway': SeniorPathway.STEM,
                    'min_subjects': 7,
                    'max_subjects': 9,
                    'subject_codes': [s['code'] for s in senior_stem],
                },
                {
                    'name': 'Senior School - Social Sciences',
                    'learning_stage': LearningStage.SENIOR_SCHOOL,
                    'pathway': SeniorPathway.SOCIAL_SCIENCES,
                    'min_subjects': 7,
                    'max_subjects': 9,
                    'subject_codes': [s['code'] for s in senior_social],
                },
                {
                    'name': 'Senior School - Arts & Sports',
                    'learning_stage': LearningStage.SENIOR_SCHOOL,
                    'pathway': SeniorPathway.ARTS_SPORTS,
                    'min_subjects': 7,
                    'max_subjects': 9,
                    'subject_codes': [s['code'] for s in senior_arts],
                },
            ]

            for grade_data in grade_definitions:
                grade, created = GradeDefinition.objects.update_or_create(
                    school=school,
                    name=grade_data['name'],
                    defaults={
                        'learning_stage': grade_data['learning_stage'],
                        'pathway': grade_data['pathway'],
                        'min_subjects': grade_data['min_subjects'],
                        'max_subjects': grade_data['max_subjects'],
                    },
                )
                grade_subjects = [saved_subjects[code] for code in grade_data['subject_codes'] if code in saved_subjects]
                grade.available_subjects.set(grade_subjects)
                if created:
                    self.stdout.write(self.style.SUCCESS(f"Created grade definition: {grade.name}"))
                else:
                    self.stdout.write(self.style.NOTICE(f"Updated grade definition: {grade.name}"))

            if dry_run:
                transaction.set_rollback(True)
                self.stdout.write(self.style.NOTICE('Dry run complete. Rolling back all seed changes.'))

        self.stdout.write(self.style.SUCCESS('CBC curriculum seed completed.'))

    def get_school(self, school_code):
        if school_code:
            return School.objects.filter(code=school_code).first()
        return School.objects.first()

    def get_stage_for_subject(self, subject_data):
        code = subject_data['code']
        if code.startswith('KD'):
            return LearningStage.KINDERGARTEN
        if code in {'ENG', 'KIS', 'MAT', 'SCI', 'SSA', 'ART', 'HED', 'ICT'}:
            return LearningStage.PRIMARY
        if code in {'BUS', 'FRN', 'HSC', 'AGR'}:
            return LearningStage.JUNIOR_SCHOOL
        return LearningStage.SENIOR_SCHOOL

    def get_pathway_for_subject(self, subject_data):
        code = subject_data['code']
        if code in {'MAT', 'BIO', 'PHY', 'CHE', 'COM', 'ENGD'}:
            return SeniorPathway.STEM
        if code in {'BUS', 'ECO', 'HGS', 'GEO'}:
            return SeniorPathway.SOCIAL_SCIENCES
        if code in {'ART', 'PE', 'MUS', 'THA'}:
            return SeniorPathway.ARTS_SPORTS
        return SeniorPathway.NONE
