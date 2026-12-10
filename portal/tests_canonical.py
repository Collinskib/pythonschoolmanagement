"""Tests for canonical-host redirects and canonical URL generation."""
from django.test import TestCase, override_settings

from portal.models import School


@override_settings(DEBUG=False, CANONICAL_HOST='mwalimuease.com',
                   ALLOWED_HOSTS=['www.mwalimuease.com', 'mwalimuease.com',
                                  'testserver', 'localhost'])
class CanonicalHostTests(TestCase):
    def test_www_redirects_to_apex(self):
        r = self.client.get('/', HTTP_HOST='www.mwalimuease.com')
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r['Location'], 'https://mwalimuease.com/')

    def test_www_preserves_path_and_query(self):
        r = self.client.get('/login/?next=/elections/', HTTP_HOST='www.mwalimuease.com')
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r['Location'], 'https://mwalimuease.com/login/?next=/elections/')

    def test_apex_not_redirected(self):
        r = self.client.get('/', HTTP_HOST='mwalimuease.com', follow=False)
        self.assertNotEqual(r.status_code, 301)
        self.assertNotEqual(r.status_code, 302)

    def test_unrelated_host_not_redirected(self):
        # Local/test hosts must keep working (phone testing, health checks)
        r = self.client.get('/', HTTP_HOST='testserver')
        self.assertNotIn(r.status_code, (301, 302))

    def test_canonical_tag_strips_query_string(self):
        r = self.client.get('/login/?next=/elections/', HTTP_HOST='mwalimuease.com')
        content = r.content.decode()
        self.assertIn('<link rel="canonical" href="https://mwalimuease.com/login/">', content)
        self.assertNotIn('canonical" href="https://mwalimuease.com/login/?next=', content)

    def test_canonical_tag_uses_apex_on_www_pages(self):
        # Even if something renders on www (belt & braces), canonical points at apex
        r = self.client.get('/login/', HTTP_HOST='www.mwalimuease.com', follow=True)
        content = r.content.decode()
        self.assertIn('rel="canonical" href="https://mwalimuease.com/login/"', content)

    def test_canonical_keeps_pagination(self):
        from portal.seo import canonical_url
        from django.test import RequestFactory
        req = RequestFactory().get('/blog/', {'page': '3'}, HTTP_HOST='mwalimuease.com')
        self.assertEqual(canonical_url(req), 'https://mwalimuease.com/blog/?page=3')
        req = RequestFactory().get('/blog/', {'page': '1'}, HTTP_HOST='mwalimuease.com')
        self.assertEqual(canonical_url(req), 'https://mwalimuease.com/blog/')

    def test_verify_page_has_canonical(self):
        r = self.client.get('/verify/assessment-report/', HTTP_HOST='mwalimuease.com')
        if r.status_code == 200:
            self.assertIn('rel="canonical" href="https://mwalimuease.com/verify/assessment-report/"',
                          r.content.decode())
