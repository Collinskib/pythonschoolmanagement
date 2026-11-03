from django.db import migrations, models
import django.db.models.deletion


def backfill_subject_max_scores(apps, schema_editor):
    Mark = apps.get_model('portal', 'Mark')
    AssessmentSubjectMaxScore = apps.get_model('portal', 'AssessmentSubjectMaxScore')

    seen = set()
    for mark in Mark.objects.exclude(assessment_id__isnull=True).exclude(subject_id__isnull=True).values(
        'school_id', 'assessment_id', 'subject_id', 'max_score'
    ):
        key = (mark['school_id'], mark['assessment_id'], mark['subject_id'])
        if key in seen:
            continue
        seen.add(key)
        AssessmentSubjectMaxScore.objects.get_or_create(
            school_id=mark['school_id'],
            assessment_id=mark['assessment_id'],
            subject_id=mark['subject_id'],
            defaults={'max_score': mark['max_score'] or 100},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0057_alter_pathway_name_no_choices'),
    ]

    operations = [
        migrations.CreateModel(
            name='AssessmentSubjectMaxScore',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('max_score', models.IntegerField(default=100)),
                ('assessment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='subject_max_scores', to='portal.assessment')),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='portal.school')),
                ('subject', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assessment_max_scores', to='portal.subject')),
            ],
            options={
                'unique_together': {('school', 'assessment', 'subject')},
            },
        ),
        migrations.RunPython(backfill_subject_max_scores, migrations.RunPython.noop),
    ]
