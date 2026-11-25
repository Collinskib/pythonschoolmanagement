import importlib

from django.apps import apps
from django.test import TestCase

from .models import BlogCategory, BlogPost

migration = importlib.import_module('portal.migrations.0122_nemis_to_kemis_records_post')


class NemisToKemisRecordsPostTests(TestCase):
    def setUp(self):
        self.category = BlogCategory.objects.create(name='School Management', slug='school-management')

    def _post(self, slug):
        return BlogPost.objects.create(
            title="How to Keep Your School's NEMIS Records Clean",
            slug=slug,
            category=self.category,
            summary='A termly hygiene routine for NEMIS',
            content='<p>NEMIS (National Education Management Information System) lives at '
                    '<strong>nemis.education.go.ke</strong>.</p>',
            status=BlogPost.Status.PUBLISHED,
        )

    def test_rewrites_target_post_and_keeps_slug(self):
        post = self._post(migration.SLUG)
        migration.forwards(apps, None)
        post.refresh_from_db()
        self.assertEqual(post.slug, migration.SLUG)
        for field in ('title', 'summary', 'content'):
            self.assertNotIn('NEMIS', getattr(post, field))
            self.assertIn('KEMIS', getattr(post, field))
        self.assertIn('Kenya Education Management Information System', post.content)
        self.assertIn('kemis.education.go.ke', post.content)

    def test_other_posts_untouched(self):
        other = self._post('some-other-nemis-post')
        migration.forwards(apps, None)
        other.refresh_from_db()
        self.assertIn('NEMIS', other.title)

    def test_missing_post_is_noop(self):
        migration.forwards(apps, None)
