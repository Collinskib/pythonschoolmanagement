from django.db import migrations, models

class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0043_school_motto_alter_mark_score'),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name='academicterm',
            unique_together={('school', 'name', 'year')},
        ),
    ]
