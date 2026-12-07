"""FB-2026-00161/00162 — replace rights-risk people images in blog posts.

The affected posts embedded Wikimedia photos of people/children. Replace those
image tags with the locally generated generic education illustration. No-ops
when the legacy URLs are absent.
"""
from django.db import migrations

from portal.blog_images import sanitize_blog_images


def forwards(apps, schema_editor):
    BlogPost = apps.get_model('portal', 'BlogPost')
    for post in BlogPost.objects.all().iterator():
        cleaned = sanitize_blog_images(post.content)
        if cleaned != post.content:
            post.content = cleaned
            post.save(update_fields=['content', 'updated_at'])


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0126_student_guardian_phone'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
