from django.core.management.base import BaseCommand

from portal.notifications import purge_old_notifications


class Command(BaseCommand):
    help = (
        "Delete notifications older than N days (default: 14 / two weeks). "
        "Safe to run daily via cron. The notifications page also purges "
        "opportunistically per school."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--days', type=int, default=14,
            help="Delete notifications older than this many days (default: 14).",
        )

    def handle(self, *args, **options):
        days = max(options['days'], 1)
        deleted = purge_old_notifications(days=days)
        self.stdout.write(self.style.SUCCESS(
            f"Purged {deleted} notification(s) older than {days} days."
        ))
