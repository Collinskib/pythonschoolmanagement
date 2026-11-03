import os

from django.conf import settings
from django.core.management.base import BaseCommand

from portal.image_utils import optimize_image_path

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
MIN_SIZE_BYTES = 150 * 1024  # skip files already under 150KB


class Command(BaseCommand):
    help = "Recompress existing media images in place (same filename, same format)."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report savings without writing files.')

    def handle(self, *args, **options):
        media_root = settings.MEDIA_ROOT
        if not os.path.isdir(media_root):
            self.stdout.write(self.style.WARNING(f"MEDIA_ROOT not found: {media_root}"))
            return

        total_before = total_saved = processed = 0
        for dirpath, _, filenames in os.walk(media_root):
            for filename in filenames:
                if os.path.splitext(filename)[1].lower() not in IMAGE_EXTENSIONS:
                    continue
                path = os.path.join(dirpath, filename)
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                if size < MIN_SIZE_BYTES:
                    continue

                total_before += size
                processed += 1
                if options['dry_run']:
                    saved = 0
                    self.stdout.write(f"would compress {path} ({size // 1024}KB)")
                else:
                    saved = optimize_image_path(path)
                    total_saved += saved
                    if saved:
                        self.stdout.write(f"{path}: -{saved // 1024}KB")

        if options['dry_run']:
            self.stdout.write(f"{processed} files, {total_before // 1024 // 1024}MB total (dry run)")
        else:
            self.stdout.write(self.style.SUCCESS(
                f"Compressed {processed} files, saved {total_saved // 1024 // 1024}MB"
            ))
