"""Enforce Darasa retention rules — run from cron daily.

    venv/bin/python manage.py darasa_retention

- Recordings past their retention window are deleted (file + row → DELETED).
- Access log rows older than 2 years are purged (safeguarding retention cap).
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from darasa.models import VcAccessLog, VcRecording


class Command(BaseCommand):
    help = 'Darasa: purge expired recordings and old access-log rows.'

    def handle(self, *args, **opts):
        today = timezone.localdate()
        n = 0
        for rec in VcRecording.objects.exclude(
                status=VcRecording.Status.DELETED).filter(expires_at__lt=today):
            if rec.file:
                rec.file.delete(save=False)
            rec.file = None
            rec.status = VcRecording.Status.DELETED
            rec.save(update_fields=['file', 'status'])
            n += 1

        cut = timezone.now() - timezone.timedelta(days=730)
        old, _ = VcAccessLog.objects.filter(created_at__lt=cut).delete()
        self.stdout.write(self.style.SUCCESS(
            f'darasa_retention: {n} recording(s) purged, '
            f'{old} old access-log row(s) removed'))
