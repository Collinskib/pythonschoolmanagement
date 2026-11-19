"""FB-2026-00117 — NEMIS was renamed KEMIS; update the teacher-portals post.

Rewrites the one named published post (title, summary and content);
no-ops if the text is not present.
"""
from django.db import migrations


SLUG = 'the-official-portals-every-kenyan-teacher-should-know-tsc-tpad-t-pay-knec-nemis'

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
        ('portal', '0114_credittransfer'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
