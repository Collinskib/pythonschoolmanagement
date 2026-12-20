import json
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.activation import record_activation_event
from portal.models import ActivationEvent, BlogCategory, BlogPost, School, User


@override_settings(PUBLIC_PAGE_CACHE_ENABLED=True)
class PublicNewsCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.category = BlogCategory.objects.create(name='Updates', slug='updates')
        self.post = BlogPost.objects.create(
            title='Original placement headline', slug='placement-guide',
            category=self.category, content='Body', summary='Summary',
            status=BlogPost.Status.PUBLISHED,
        )

    def tearDown(self):
        cache.clear()

    def test_anonymous_article_hits_use_the_server_cache(self):
        url = reverse('portal:blog_detail', kwargs={'slug': self.post.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Original placement headline')
        self.assertNotIn('csrftoken', response.cookies)

        self.post.title = 'Updated placement headline'
        self.post.save(update_fields=['title'])

        cached_response = self.client.get(url)
        self.assertEqual(cached_response.status_code, 200)
        self.assertContains(cached_response, 'Original placement headline')
        self.assertNotContains(cached_response, 'Updated placement headline')

    def test_cached_article_hit_avoids_database_queries(self):
        url = reverse('portal:blog_detail', kwargs={'slug': self.post.slug})
        self.client.get(url)

        with self.assertNumQueries(0):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_authenticated_users_bypass_the_public_cache(self):
        url = reverse('portal:blog_detail', kwargs={'slug': self.post.slug})
        self.client.get(url)

        school = School.objects.create(
            name='Cache School', code='CACHE1',
            approval_status=School.ApprovalStatus.APPROVED,
        )
        user = User.objects.create_user(
            username='cache-admin', password='password',
            role=User.Role.ADMIN, school=school,
        )
        self.post.title = 'Updated placement headline'
        self.post.save(update_fields=['title'])

        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Updated placement headline')

    def test_blog_home_cache_varies_by_page_number(self):
        for index in range(12):
            BlogPost.objects.create(
                title=f'Extra post {index:02d}', slug=f'extra-post-{index:02d}',
                category=self.category, content='Body', summary='Summary',
                status=BlogPost.Status.PUBLISHED,
            )
        first = self.client.get(reverse('portal:blog_home'), {'page': 1})
        second = self.client.get(reverse('portal:blog_home'), {'page': 2})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(first.content, second.content)


class ManifestRegressionTests(TestCase):
    def test_static_desktop_and_mobile_manifests_match_except_start_url(self):
        static_dir = Path(settings.BASE_DIR) / 'static'
        desktop = json.loads((static_dir / 'manifest.json').read_text())
        mobile = json.loads((static_dir / 'manifest-mobile.json').read_text())

        self.assertEqual(desktop['start_url'], '/')
        self.assertEqual(mobile['start_url'], '/dashboard/')
        desktop_start = desktop.pop('start_url')
        mobile_start = mobile.pop('start_url')
        self.assertEqual(desktop, mobile)
        self.assertNotEqual(desktop_start, mobile_start)

    def test_dynamic_manifest_fallback_still_varies_by_user_agent(self):
        static_dir = Path(settings.BASE_DIR) / 'static'
        mobile_manifest = json.loads((static_dir / 'manifest-mobile.json').read_text())
        desktop_manifest = json.loads((static_dir / 'manifest.json').read_text())

        response = self.client.get(
            '/manifest.json', HTTP_USER_AGENT='Mozilla/5.0 (Linux; Android 14; Mobile)')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), mobile_manifest)

        response = self.client.get(
            '/manifest.json', HTTP_USER_AGENT='Mozilla/5.0 (X11; Linux x86_64)')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), desktop_manifest)

    def test_service_worker_does_not_precache_dynamic_pages_or_manifest(self):
        source = (Path(settings.BASE_DIR) / 'static' / 'sw.js').read_text()
        start = source.index('const PRECACHE_ASSETS')
        end = source.index('];', start)
        block = source[start:end]
        self.assertNotIn("'/'", block)
        self.assertNotIn("'/manifest.json'", block)

    def test_shared_public_html_does_not_embed_a_csrf_token(self):
        response = self.client.get(reverse('portal:blog_home'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('csrftoken=', html)
        self.assertNotRegex(html, r"X-CSRFToken'\]\s*=\s*'[A-Za-z0-9]")


class StaticAssetPerformanceTests(TestCase):
    def test_preline_is_scoped_to_the_timetable_page(self):
        base = Path(settings.BASE_DIR) / 'templates' / 'portal' / 'base.html'
        timetable = Path(settings.BASE_DIR) / 'templates' / 'portal' / 'timetable_generate.html'
        self.assertNotIn("vendor/preline.js", base.read_text())
        self.assertIn("vendor/preline.js", timetable.read_text())

    def test_anonymous_news_pages_do_not_load_preline(self):
        response = self.client.get(reverse('portal:blog_home'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'vendor/preline')
        self.assertContains(response, 'vendor/htmx.min')
        self.assertContains(response, 'closeHsDropdowns')

    def test_deploy_enables_apache_compression_for_text_static_assets(self):
        deploy = Path(settings.BASE_DIR) / 'deploy.sh'
        source = deploy.read_text()
        self.assertIn('mod_deflate.c', source)
        self.assertIn('AddOutputFilterByType DEFLATE', source)
        self.assertIn('text/css', source)
        self.assertIn('text/javascript', source)


class SchoollessAdminRegressionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='schoolless-admin', password='password',
            role=User.Role.ADMIN, school=None,
        )
        self.client.force_login(self.user)

    def test_school_scoped_admin_pages_redirect_to_setup_instead_of_crashing(self):
        for url in (
            reverse('portal:add_student'),
            reverse('portal:bulk_upload'),
            reverse('portal:borrowing_policies'),
        ):
            response = self.client.get(url)
            self.assertRedirects(
                response, reverse('portal:school_setup'),
                fetch_redirect_response=False,
            )

    def test_activation_events_are_safe_without_a_school(self):
        event, created = record_activation_event(
            None, ActivationEvent.EventType.STUDENT_CREATION_STARTED,
            actor=self.user,
        )
        self.assertIsNone(event)
        self.assertFalse(created)
        self.assertFalse(ActivationEvent.objects.exists())
