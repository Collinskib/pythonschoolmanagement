from datetime import date
from django.db import migrations
from django.utils import timezone


def seed(apps, schema_editor):
    Entry = apps.get_model('portal', 'PlatformUpdateEntry')
    rows = [
        ('v1.2-learning', 'Mwalimu Ease Learning', 'NEW_MODULE', 'Mwalimu Ease Learning added after Mwalimu Darasa', 'Dashboard, Learn, Assignments, Notes, Mwalimu Ease Academy, Examinations, My School and Saved Items are now grouped in one learning destination.'),
        ('v1.2-sidebar-lock', 'Navigation', 'APP_IMPROVEMENT', 'Navigation menu is green and can be locked or unlocked', 'Laptop and desktop users can keep the menu fixed open or collapse it to icons. The preference is remembered; the phone menu is unchanged.'),
        ('v1.2-student-recovery', 'Students', 'STUDENTS_FEES', 'Removed students can be restored', 'Removing a learner now keeps identity, admission number and history intact, with a restore path instead of re-entering the profile.'),
        ('v1.2-fee-uploads', 'Students and fees', 'STUDENTS_FEES', 'Fee statements can be uploaded with a clear result report', 'Administrators can upload balance statements, review row outcomes and inspect the latest balances.'),
        ('v1.2-career-guidance', 'System', 'OPPORTUNITIES', 'Career Guidance added under System', 'The KEMI career guidance service opens in a new tab without sharing school, teacher or student data.'),
    ]
    for key, module, category, title, summary in rows:
        Entry.objects.get_or_create(
            auto_key=key,
            defaults={
                'release_date': date(2026, 12, 4), 'version': '1.2', 'module': module,
                'category': category, 'title': title, 'summary': summary,
                'status': 'PUBLISHED', 'author_source': 'Platform Update Blueprint v1.2',
                'published_at': timezone.now(),
            },
        )


def unseed(apps, schema_editor):
    apps.get_model('portal', 'PlatformUpdateEntry').objects.filter(auto_key__startswith='v1.2-').delete()


class Migration(migrations.Migration):
    dependencies = [('portal', '0129_platform_update_entry')]
    operations = [migrations.RunPython(seed, unseed)]
