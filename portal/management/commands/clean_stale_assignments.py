from django.core.management.base import BaseCommand

from portal.models import School
from portal.views import _cleanup_stale_subject_assignments


class Command(BaseCommand):
    help = 'Remove subject-teacher assignments whose subject no longer belongs to the stream\'s grade.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--school-id',
            type=int,
            help='Only clean assignments for the school with this ID.'
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Clean assignments for all schools.'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Report how many would be deleted without actually deleting.'
        )

    def handle(self, *args, **options):
        school_id = options['school_id']
        all_schools = options['all']

        if not school_id and not all_schools:
            self.stderr.write('Specify --school-id or --all.')
            return

        schools = School.objects.all()
        if school_id:
            schools = schools.filter(id=school_id)

        for school in schools:
            count = _cleanup_stale_subject_assignments(school, dry_run=options['dry_run'])
            action = 'would delete' if options['dry_run'] else 'deleted'
            self.stdout.write(f'{action} {count} stale assignments for {school.name}')
