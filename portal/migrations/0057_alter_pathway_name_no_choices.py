from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [
        ('portal', '0056_backfill_requires_pathway'),
    ]
    operations = [
        migrations.AlterField(
            model_name='pathway',
            name='name',
            field=models.CharField(max_length=150, unique=True),
        ),
    ]