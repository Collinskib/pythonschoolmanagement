from django.db import migrations


def convert_activitylog_to_utf8mb4(apps, schema_editor):
    # portal_activitylog predates the utf8mb4 connection charset — its char
    # columns reject 3-byte chars like '→'/'—' used in log messages
    # (MySQL error 1366 on /finance/payment/transfer/).
    if schema_editor.connection.vendor != 'mysql':
        return
    schema_editor.execute(
        "ALTER TABLE portal_activitylog "
        "CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )


class Migration(migrations.Migration):
    # ALTER TABLE on MySQL can't run inside the migration transaction.
    atomic = False

    dependencies = [
        ('portal', '0120_hubresource_category_hubresource_grade_and_more'),
    ]

    operations = [
        migrations.RunPython(
            convert_activitylog_to_utf8mb4,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
