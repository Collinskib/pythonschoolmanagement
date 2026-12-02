from django.db import migrations

from portal.subject_presets import subject_code_for


def normalize_subject_codes(apps, schema_editor):
    """Re-resolve every subject's code through the KNEC map.

    Earlier seeds stored short local codes (AGR, ART, KDART, ENG, MAT …)
    and migration 0124 only filled blanks — so seeded subjects still show
    local codes on report cards. Wherever the KNEC map resolves a code we
    now overwrite, so Agriculture shows 910 and Creative Arts 912.
    Subjects with no KNEC match keep whatever code they already have.
    """
    Subject = apps.get_model('portal', 'Subject')
    batch = []
    for sub in Subject.objects.all().iterator():
        code = subject_code_for(sub.name, sub.system)
        if code and code != sub.code:
            sub.code = code
            batch.append(sub)
        if len(batch) >= 500:
            Subject.objects.bulk_update(batch, ['code'])
            batch = []
    if batch:
        Subject.objects.bulk_update(batch, ['code'])


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0124_subject_knec_codes'),
    ]

    operations = [
        migrations.RunPython(normalize_subject_codes, migrations.RunPython.noop),
    ]
