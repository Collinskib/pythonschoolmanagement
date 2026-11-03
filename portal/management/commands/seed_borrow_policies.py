from django.core.management.base import BaseCommand

from portal.models import BorrowPolicy, School


class Command(BaseCommand):
    help = "Seed the default borrowing policy rules (max books, loan days, fines) for schools that have none."

    def add_arguments(self, parser):
        parser.add_argument(
            '--school', type=str, default='',
            help='School code to seed (default: every school without rules)',
        )
        parser.add_argument(
            '--force', action='store_true',
            help='Seed even when the school already has rules',
        )

    def handle(self, *args, **options):
        schools = School.objects.all()
        if options['school']:
            schools = schools.filter(code=options['school'])
        for school in schools:
            if not options['force'] and BorrowPolicy.objects.filter(school=school).exists():
                self.stdout.write(f"{school.code}: rules already exist, skipped")
                continue
            created = BorrowPolicy.seed_defaults(school)
            self.stdout.write(self.style.SUCCESS(f"{school.code}: seeded {created} rule(s)"))
