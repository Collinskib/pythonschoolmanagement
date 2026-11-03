# Generated migration for assessment deadline field

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0059_merge_20260629_2105'),
    ]

    operations = [
        migrations.AddField(
            model_name='assessment',
            name='deadline',
            field=models.DateField(blank=True, help_text='Deadline for marks entry', null=True),
        ),
    ]
