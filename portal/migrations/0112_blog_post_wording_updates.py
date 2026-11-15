"""FB-2026-00054/55/56 — published-post wording updates.

NEMIS was renamed to KEMIS (Kenya Education Management Information
System), and the product surface now calls report cards "assessment
reports". Rewrites only the two named posts; no-ops if the text is not
present.
"""
from django.db import migrations


KEMIS_SLUG = 'student-admission-records-management-a-practical-guide-for-kenyan-schools'
CHECKLIST_SLUG = 'what-to-look-for-when-buying-school-management-software-a-kenyan-schools-checklist'

KEMIS_PAIRS = [
    ('National Education Management Information System (NEMIS)',
     'Kenya Education Management Information System (KEMIS)'),
    ('National Education Management Information System',
     'Kenya Education Management Information System'),
    ('NEMIS', 'KEMIS'),
]

REPORT_PAIRS = [
    ('report cards', 'assessment reports'),
    ('Report cards', 'Assessment reports'),
    ('Report Cards', 'Assessment Reports'),
    ('report card', 'assessment report'),
    ('Report card', 'Assessment report'),
    ('Report Card', 'Assessment Report'),
]


def _rewrite(post, pairs):
    changed = False
    for field in ('title', 'summary', 'content'):
        text = getattr(post, field) or ''
        new = text
        for old, repl in pairs:
            new = new.replace(old, repl)
        if new != text:
            setattr(post, field, new)
            changed = True
    if changed:
        post.save(update_fields=['title', 'summary', 'content', 'updated_at'])


def forwards(apps, schema_editor):
    BlogPost = apps.get_model('portal', 'BlogPost')
    for slug, pairs in ((KEMIS_SLUG, KEMIS_PAIRS), (CHECKLIST_SLUG, REPORT_PAIRS)):
        post = BlogPost.objects.filter(slug=slug).first()
        if post:
            _rewrite(post, pairs)


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0111_seed_pro_feature'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
