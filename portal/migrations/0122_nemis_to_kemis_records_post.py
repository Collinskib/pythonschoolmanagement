"""FB-2026-00121 / FB-2026-00122 — NEMIS was renamed KEMIS; update the
NEMIS-records article.

Rewrites the one named post (title, summary and content); the slug is kept
so existing links keep working. No-ops if the post or text is absent.
"""
from django.db import migrations


SLUG = 'how-to-keep-your-schools-nemis-records-clean-upis-registration-and-transfers'

PAIRS = [
    ('National Education Management Information System',
     'Kenya Education Management Information System'),
    ('nemis.education.go.ke', 'kemis.education.go.ke'),
    ('NEMIS', 'KEMIS'),
]


def forwards(apps, schema_editor):
    BlogPost = apps.get_model('portal', 'BlogPost')
    post = BlogPost.objects.filter(slug=SLUG).first()
    if not post:
        return
    changed = False
    for field in ('title', 'summary', 'content'):
        text = getattr(post, field) or ''
        new = text
        for old, repl in PAIRS:
            new = new.replace(old, repl)
        if new != text:
            setattr(post, field, new)
            changed = True
    if changed:
        post.save(update_fields=['title', 'summary', 'content', 'updated_at'])


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0121_activitylog_utf8mb4'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
