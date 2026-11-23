from django.test import TestCase
from django.urls import reverse

from .models import BlogCategory, BlogPost, School, User


class BrochurePageTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Brochure School", code="BRC01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@brc", password="password",
            role=User.Role.ADMIN, school=self.school,
        )

    def test_anonymous_can_view(self):
        resp = self.client.get(reverse('portal:brochure'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Twelve books')

    def test_logged_in_not_redirected(self):
        # The whole point of the page: existing schools can read it too.
        self.client.login(username="admin@brc", password="password")
        resp = self.client.get(reverse('portal:brochure'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Your shelf is already stocked')

    def test_landing_still_redirects_logged_in(self):
        self.client.login(username="admin@brc", password="password")
        resp = self.client.get(reverse('portal:landing'))
        self.assertEqual(resp.status_code, 302)

    def test_referral_code_captured(self):
        resp = self.client.get(reverse('portal:brochure') + '?ref=abc123')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.client.session.get('referral_code'), 'ABC123')

    def test_sitemap_includes_brochure(self):
        resp = self.client.get('/sitemap.xml')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '/brochure/')


class BlogPostPdfTests(TestCase):
    """The article PDF keeps the post's formatting and carries the site
    watermark (FB-2026-00106/107)."""

    def setUp(self):
        cat = BlogCategory.objects.create(name="EdTech", slug="edtech")
        self.post = BlogPost.objects.create(
            title="Test Post", slug="test-post", category=cat,
            summary="A summary.",
            content="<p>Intro.</p><ol><li>One</li><li>Two</li></ol>"
                    "<blockquote><p>Quote.</p></blockquote>"
                    '<p>Link <a href="https://example.com">here</a>.</p>',
            status=BlogPost.Status.PUBLISHED)

    def test_pdf_downloads(self):
        resp = self.client.get(reverse('portal:blog_post_pdf',
                                       kwargs={'slug': self.post.slug}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        body = b''.join(resp.streaming_content) if resp.streaming else resp.content
        self.assertTrue(body.startswith(b'%PDF'))

    def test_parser_preserves_lists_quotes_links(self):
        from html import unescape
        from portal.views import _BlogHtmlParser
        p = _BlogHtmlParser()
        p.feed(unescape(self.post.content))
        p.close()
        kinds = [k for k, _ in p.parts]
        self.assertEqual(kinds, ['p', 'oli', 'oli', 'q', 'p'])
        self.assertIn('link href', p.parts[-1][1])
