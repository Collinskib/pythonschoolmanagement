import json

from django.core.management.base import BaseCommand

from portal.activation import activation_metrics


class Command(BaseCommand):
    help = "Print aggregate school onboarding/activation funnel metrics as JSON."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(activation_metrics(), indent=2, sort_keys=True))
