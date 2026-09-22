from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Merge the duplicate "Arts and Sports Science" (ARTS_SPORTS) pathway into "ARTS & SPORTS" (ARTS_AND_SPORTS)'

    def handle(self, *args, **options):
        from portal.models import Pathway, Track, SchoolEnabledPathway, Student

        src = Pathway.objects.filter(code='ARTS_SPORTS').first()
        dst = Pathway.objects.filter(code='ARTS_AND_SPORTS').first()

        if not src:
            self.stdout.write('Nothing to merge — ARTS_SPORTS pathway not found.')
            return
        if not dst:
            self.stdout.write('Canonical ARTS_AND_SPORTS pathway missing — run through the wizard/pathway selector first.')
            return

        for sep in SchoolEnabledPathway.objects.filter(pathway=src):
            obj, _ = SchoolEnabledPathway.objects.get_or_create(
                school=sep.school, pathway=dst, defaults={'enabled': sep.enabled})
            if sep.enabled and not obj.enabled:
                obj.enabled = True
                obj.save(update_fields=['enabled'])
            sep.delete()

        for t in Track.objects.filter(pathway=src):
            tgt = Track.objects.filter(
                pathway=dst,
                name='SPORTS & RECREATION' if t.name == 'SPORTS' else t.name
            ).first()
            if tgt:
                tgt.available_subjects = sorted(set((tgt.available_subjects or []) + (t.available_subjects or [])))
                tgt.compulsory_subjects = sorted(set((tgt.compulsory_subjects or []) + (t.compulsory_subjects or [])))
                tgt.save()
                t.delete()
            else:
                t.pathway = dst
                t.save()

        moved = Student.objects.filter(pathway=src).update(pathway=dst)
        src.delete()
        self.stdout.write(self.style.SUCCESS(f'Merged ARTS_SPORTS into ARTS_AND_SPORTS ({moved} students repointed).'))
