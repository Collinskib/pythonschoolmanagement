from django.core.management.base import BaseCommand

from portal.notifications import send_assessment_deadline_reminders


class Command(BaseCommand):
    help = (
        "Notify teachers with missing marks for assessments whose marks-entry "
        "deadline is approaching. Idempotent — safe to run daily (e.g. via cron)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--days', type=int, default=3,
            help="Notify when the deadline is this many days away or fewer (default: 3).",
        )

    def handle(self, *args, **options):
        days = max(options['days'], 0)
        sent, count = send_assessment_deadline_reminders(days_ahead=days)
        self.stdout.write(self.style.SUCCESS(
            f"Checked {count} upcoming assessment deadline(s); sent {sent} reminder(s)."
        ))
