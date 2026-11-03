from datetime import datetime
from django.core.management.base import BaseCommand
from portal.models import School, Period, LearningStage


# Level-specific sensible Kenyan school days.
DEFAULT_PERIODS = {
    LearningStage.KINDERGARTEN: [
        {'name': 'Period 1', 'start_time': '08:20', 'end_time': '09:00', 'is_break': False, 'sequence': 0},
        {'name': 'Break', 'start_time': '09:00', 'end_time': '09:20', 'is_break': True, 'sequence': 1},
        {'name': 'Period 2', 'start_time': '09:20', 'end_time': '10:00', 'is_break': False, 'sequence': 2},
        {'name': 'Period 3', 'start_time': '10:00', 'end_time': '10:40', 'is_break': False, 'sequence': 3},
        {'name': 'Break 2', 'start_time': '10:40', 'end_time': '11:00', 'is_break': True, 'sequence': 4},
        {'name': 'Period 4', 'start_time': '11:00', 'end_time': '11:40', 'is_break': False, 'sequence': 5},
    ],
    LearningStage.PRIMARY: [
        {'name': 'Period 1', 'start_time': '08:20', 'end_time': '08:55', 'is_break': False, 'sequence': 0},
        {'name': 'Period 2', 'start_time': '08:55', 'end_time': '09:30', 'is_break': False, 'sequence': 1},
        {'name': 'Break 1', 'start_time': '09:30', 'end_time': '09:50', 'is_break': True, 'sequence': 2},
        {'name': 'Period 3', 'start_time': '09:50', 'end_time': '10:25', 'is_break': False, 'sequence': 3},
        {'name': 'Period 4', 'start_time': '10:25', 'end_time': '11:00', 'is_break': False, 'sequence': 4},
        {'name': 'Break 2', 'start_time': '11:00', 'end_time': '11:20', 'is_break': True, 'sequence': 5},
        {'name': 'Period 5', 'start_time': '11:20', 'end_time': '11:55', 'is_break': False, 'sequence': 6},
        {'name': 'Period 6', 'start_time': '11:55', 'end_time': '12:30', 'is_break': False, 'sequence': 7},
        {'name': 'Lunch', 'start_time': '12:30', 'end_time': '13:30', 'is_break': True, 'sequence': 8},
        {'name': 'Period 7', 'start_time': '13:30', 'end_time': '14:05', 'is_break': False, 'sequence': 9},
        {'name': 'Games', 'start_time': '14:05', 'end_time': '14:25', 'is_break': True, 'sequence': 10},
    ],
    LearningStage.JUNIOR_SCHOOL: [
        {'name': 'Period 1', 'start_time': '08:20', 'end_time': '09:00', 'is_break': False, 'sequence': 0},
        {'name': 'Period 2', 'start_time': '09:00', 'end_time': '09:40', 'is_break': False, 'sequence': 1},
        {'name': 'Break 1', 'start_time': '09:40', 'end_time': '09:50', 'is_break': True, 'sequence': 2},
        {'name': 'Period 3', 'start_time': '09:50', 'end_time': '10:30', 'is_break': False, 'sequence': 3},
        {'name': 'Period 4', 'start_time': '10:30', 'end_time': '11:10', 'is_break': False, 'sequence': 4},
        {'name': 'Break 2', 'start_time': '11:10', 'end_time': '11:30', 'is_break': True, 'sequence': 5},
        {'name': 'Period 5', 'start_time': '11:30', 'end_time': '12:10', 'is_break': False, 'sequence': 6},
        {'name': 'Period 6', 'start_time': '12:10', 'end_time': '12:50', 'is_break': False, 'sequence': 7},
        {'name': 'Lunch', 'start_time': '12:50', 'end_time': '13:50', 'is_break': True, 'sequence': 8},
        {'name': 'Period 7', 'start_time': '13:50', 'end_time': '14:30', 'is_break': False, 'sequence': 9},
        {'name': 'Games', 'start_time': '14:30', 'end_time': '14:50', 'is_break': True, 'sequence': 10},
    ],
    LearningStage.SENIOR_SCHOOL: [
        {'name': 'Period 1', 'start_time': '08:00', 'end_time': '08:40', 'is_break': False, 'sequence': 0},
        {'name': 'Period 2', 'start_time': '08:40', 'end_time': '09:20', 'is_break': False, 'sequence': 1},
        {'name': 'Period 3', 'start_time': '09:20', 'end_time': '10:00', 'is_break': False, 'sequence': 2},
        {'name': 'Break 1', 'start_time': '10:00', 'end_time': '10:30', 'is_break': True, 'sequence': 3},
        {'name': 'Period 4', 'start_time': '10:30', 'end_time': '11:10', 'is_break': False, 'sequence': 4},
        {'name': 'Period 5', 'start_time': '11:10', 'end_time': '11:50', 'is_break': False, 'sequence': 5},
        {'name': 'Break 2', 'start_time': '11:50', 'end_time': '12:00', 'is_break': True, 'sequence': 6},
        {'name': 'Period 6', 'start_time': '12:00', 'end_time': '12:40', 'is_break': False, 'sequence': 7},
        {'name': 'Period 7', 'start_time': '12:40', 'end_time': '13:20', 'is_break': False, 'sequence': 8},
        {'name': 'Lunch', 'start_time': '13:20', 'end_time': '14:00', 'is_break': True, 'sequence': 9},
        {'name': 'Period 8', 'start_time': '14:00', 'end_time': '14:40', 'is_break': False, 'sequence': 10},
        {'name': 'Period 9', 'start_time': '14:40', 'end_time': '15:20', 'is_break': False, 'sequence': 11},
        {'name': 'Period 10', 'start_time': '15:20', 'end_time': '16:00', 'is_break': False, 'sequence': 12},
        {'name': 'Games', 'start_time': '16:00', 'end_time': '16:30', 'is_break': True, 'sequence': 13},
    ],
}


def seed_default_periods_for_school(school, stage=None):
    """Seed default periods for a school. If stage is provided, only that stage is seeded."""
    if stage:
        stages = [stage]
    else:
        stages = list(DEFAULT_PERIODS.keys())

    total_created = 0
    for s in stages:
        if Period.objects.filter(school=school, learning_stage=s, period_group='default').exists():
            continue
        for period_data in DEFAULT_PERIODS[s]:
            Period.objects.update_or_create(
                school=school,
                learning_stage=s,
                period_group='default',
                name=period_data['name'],
                defaults={
                    'start_time': datetime.strptime(period_data['start_time'], '%H:%M').time(),
                    'end_time': datetime.strptime(period_data['end_time'], '%H:%M').time(),
                    'is_break': period_data['is_break'],
                    'sequence': period_data['sequence'],
                }
            )
            total_created += 1
    return total_created


class Command(BaseCommand):
    help = 'Seed sensible default school days per learning stage for schools with no Period rows.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--school-code',
            dest='school_code',
            help='School code to seed periods for. If omitted, all schools with zero periods are seeded.',
        )
        parser.add_argument(
            '--stage',
            dest='stage',
            help='Learning stage to seed (KINDERGARTEN, PRIMARY, JUNIOR_SCHOOL, SENIOR_SCHOOL). If omitted, all stages are seeded.',
        )

    def handle(self, *args, **options):
        school_code = options.get('school_code')
        stage = options.get('stage')

        if stage and stage not in DEFAULT_PERIODS:
            self.stderr.write(self.style.ERROR(f'Invalid stage "{stage}". Use one of: {", ".join(DEFAULT_PERIODS.keys())}.'))
            return

        if school_code:
            school = School.objects.filter(code=school_code).first()
            if not school:
                self.stderr.write(self.style.ERROR(f'School with code "{school_code}" not found.'))
                return
            count = seed_default_periods_for_school(school, stage=stage)
            if count:
                self.stdout.write(self.style.SUCCESS(f'Created {count} default periods for {school.name}.'))
            else:
                self.stdout.write(self.style.NOTICE(f'{school.name} already has periods for the requested stage(s); nothing seeded.'))
            return

        total = 0
        for school in School.objects.all().order_by('name'):
            count = seed_default_periods_for_school(school, stage=stage)
            if count:
                total += count
                self.stdout.write(self.style.SUCCESS(f'Created {count} default periods for {school.name}.'))

        if total:
            self.stdout.write(self.style.SUCCESS(f'Seeded {total} period(s) across schools.'))
        else:
            self.stdout.write(self.style.NOTICE('No schools needed default periods.'))
