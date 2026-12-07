from django.db import migrations

from portal.subject_presets import subject_code_for


def backfill_subject_codes(apps, schema_editor):
    Subject = apps.get_model('portal', 'Subject')
    batch = []
    for sub in Subject.objects.filter(code='').iterator():
        code = subject_code_for(sub.name, sub.system)
        if code:
            sub.code = code
            batch.append(sub)
        if len(batch) >= 500:
            Subject.objects.bulk_update(batch, ['code'])
            batch = []
    if batch:
        Subject.objects.bulk_update(batch, ['code'])


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0123_content_intelligence'),
    ]

    operations = [
        migrations.RunPython(backfill_subject_codes, migrations.RunPython.noop),
    ]
