from django.core.management.base import BaseCommand

from portal.activation import send_onboarding_reminders


class Command(BaseCommand):
    help = (
        "Send idempotent onboarding reminders to approved schools that still "
        "lack a first teacher after 24h or learners after 48h."
    )

    def handle(self, *args, **options):
        sent, checked = send_onboarding_reminders()
        self.stdout.write(self.style.SUCCESS(
            f"Checked {checked} inactive approved school(s); sent {sent} reminder(s)."
        ))
