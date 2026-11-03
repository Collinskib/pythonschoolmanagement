from django.db import migrations

def backfill_requires_pathway(apps, schema_editor):
    GradeDefinition = apps.get_model('portal', 'GradeDefinition')
    # Set requires_pathway=True for any grade with name Grade 10/11/12
    GradeDefinition.objects.filter(
        name__in=['Grade 10', 'Grade 11', 'Grade 12']
    ).update(requires_pathway=True)
    # Also set it for any grade in SS_CBC category
    GradeDefinition.objects.filter(
        category__code='SS_CBC'
    ).update(requires_pathway=True)

class Migration(migrations.Migration):
    dependencies = [
        ('portal', '0055_school_phone'),
    ]
    operations = [
        migrations.RunPython(backfill_requires_pathway, migrations.RunPython.noop),
    ]