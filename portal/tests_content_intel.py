"""Content intelligence API + dashboard tests.

Covers: token auth on all new endpoints, opportunity upsert/dedupe,
status transitions with log append, blog list/update for the refresh
workflow, superuser gating on the dashboard.
"""
import json

from django.test import TestCase
from django.test.utils import override_settings
from django.urls import reverse

from portal.models import (BlogCategory, BlogPost, ContentOpportunity,
                           ContentPerformanceSnapshot, School, User)

TOKEN = "test-blog-token"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}


@override_settings(BLOG_API_TOKEN=TOKEN)
class ContentApiBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='CI School', code='CI001',
            approval_status=School.ApprovalStatus.APPROVED)
        self.cat = BlogCategory.objects.create(name='School Fees',
                                               slug='school-fees')
        self.post = BlogPost.objects.create(
            title='How to manage fees', slug='how-to-manage-fees',
            category=self.cat, content='<p>body</p>',
            summary='a summary',
            status=BlogPost.Status.PUBLISHED)

    def _opp(self, **kw):
        base = {"key": "school-fees-calculator",
                "topic": "school fees calculator",
                "primary_keyword": "school fees calculator",
                "work_type": "tool", "pillar": "fees",
                "priority_score": 55.0,
                "evidence": {"gsc_impressions": 120}}
        base.update(kw)
        return base


class AuthTests(ContentApiBase):
    def test_list_requires_token(self):
        self.assertEqual(self.client.get('/api/blog/posts/').status_code, 401)

    def test_bad_token_rejected(self):
        r = self.client.get('/api/blog/posts/',
                            HTTP_AUTHORIZATION='Bearer wrong')
        self.assertEqual(r.status_code, 401)

    def test_sync_requires_token(self):
        r = self.client.post('/api/content/sync/', '{}',
                             content_type='application/json')
        self.assertEqual(r.status_code, 401)

    def test_next_requires_token(self):
        self.assertEqual(self.client.get('/api/content/next/').status_code,
                         401)


class BlogListUpdateTests(ContentApiBase):
    def test_list_posts(self):
        r = self.client.get('/api/blog/posts/', **AUTH)
        self.assertEqual(r.status_code, 200)
        posts = r.json()['posts']
        self.assertEqual(posts[0]['slug'], 'how-to-manage-fees')
        self.assertNotIn('content', posts[0])

    def test_get_single_post_includes_content(self):
        r = self.client.get('/api/blog/posts/?slug=how-to-manage-fees',
                            **AUTH)
        self.assertEqual(r.json()['post']['content'], '<p>body</p>')

    def test_update_post(self):
        r = self.client.post('/api/blog/posts/how-to-manage-fees/update/',
                             json.dumps({'title': 'Better title',
                                         'summary': 'new summary'}),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 200)
        self.post.refresh_from_db()
        self.assertEqual(self.post.title, 'Better title')
        self.assertEqual(self.post.summary, 'new summary')

    def test_update_missing_post_404(self):
        r = self.client.post('/api/blog/posts/nope/update/',
                             json.dumps({'title': 'x'}),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 404)

    def test_update_nothing_is_400(self):
        r = self.client.post('/api/blog/posts/how-to-manage-fees/update/',
                             '{}', content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 400)


class OpportunitySyncTests(ContentApiBase):
    def test_sync_creates_and_dedupes(self):
        payload = {'opportunities': [self._opp()],
                   'snapshots': [{'page': 'https://x/news/a/', 'date': '2026-11-26',
                                  'impressions': 40, 'clicks': 1,
                                  'position': 6.2}]}
        r = self.client.post('/api/content/sync/', json.dumps(payload),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['created'], 1)
        self.assertEqual(r.json()['snapshots'], 1)
        # re-sync same key = update, not duplicate
        r = self.client.post('/api/content/sync/', json.dumps(payload),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.json()['updated'], 1)
        self.assertEqual(ContentOpportunity.objects.count(), 1)
        self.assertEqual(ContentPerformanceSnapshot.objects.count(), 1)

    def test_sync_skips_keyless(self):
        r = self.client.post('/api/content/sync/',
                             json.dumps({'opportunities': [{'topic': 'x'}]}),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.json()['skipped'], 1)


class NextAndMarkTests(ContentApiBase):
    def test_next_prefers_approved_then_score(self):
        ContentOpportunity.objects.create(**self._opp(
            key='a-low', priority_score=90))
        ContentOpportunity.objects.create(**self._opp(
            key='b-approved', priority_score=10,
            status=ContentOpportunity.Status.APPROVED))
        r = self.client.get('/api/content/next/', **AUTH)
        self.assertEqual(r.json()['opportunity']['key'], 'b-approved')

    def test_next_empty(self):
        r = self.client.get('/api/content/next/', **AUTH)
        self.assertIsNone(r.json()['opportunity'])

    def test_next_claims_opportunity(self):
        ContentOpportunity.objects.create(**self._opp())
        r = self.client.get('/api/content/next/', **AUTH)
        self.assertEqual(
            r.json()['opportunity']['key'], 'school-fees-calculator')
        opp = ContentOpportunity.objects.get(key='school-fees-calculator')
        self.assertEqual(opp.status, 'in_progress')
        self.assertEqual(opp.log[-1]['event'], 'claimed')
        # a second run in the same window picks a different item, not
        # the one just claimed
        r2 = self.client.get('/api/content/next/', **AUTH)
        self.assertIsNone(r2.json()['opportunity'])

    def test_mark_status_and_log(self):
        ContentOpportunity.objects.create(**self._opp())
        r = self.client.post('/api/content/school-fees-calculator/mark/',
                             json.dumps({'status': 'in_progress',
                                         'event': 'claimed',
                                         'detail': 'run #1'}),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 200)
        opp = ContentOpportunity.objects.get(key='school-fees-calculator')
        self.assertEqual(opp.status, 'in_progress')
        self.assertEqual(opp.log[-1]['event'], 'claimed')

    def test_mark_published_records_url(self):
        ContentOpportunity.objects.create(**self._opp())
        self.client.post('/api/content/school-fees-calculator/mark/',
                         json.dumps({'status': 'published',
                                     'published_url': '/news/x/'}),
                         content_type='application/json', **AUTH)
        opp = ContentOpportunity.objects.get(key='school-fees-calculator')
        self.assertEqual(opp.published_url, '/news/x/')

    def test_mark_rejected_no_longer_next(self):
        ContentOpportunity.objects.create(**self._opp())
        self.client.post('/api/content/school-fees-calculator/mark/',
                         json.dumps({'status': 'rejected'}),
                         content_type='application/json', **AUTH)
        r = self.client.get('/api/content/next/', **AUTH)
        self.assertIsNone(r.json()['opportunity'])

    def test_bad_status_rejected(self):
        ContentOpportunity.objects.create(**self._opp())
        r = self.client.post('/api/content/school-fees-calculator/mark/',
                             json.dumps({'status': 'bogus'}),
                             content_type='application/json', **AUTH)
        self.assertEqual(r.status_code, 400)


class DashboardGateTests(ContentApiBase):
    def setUp(self):
        super().setUp()
        self.super = User.objects.create_superuser(
            username='root@ci', password='x')
        self.normal = User.objects.create_user(
            username='admin@ci', password='x', role=User.Role.ADMIN,
            school=self.school)

    def test_anonymous_redirected(self):
        r = self.client.get('/manage/content/')
        self.assertEqual(r.status_code, 302)

    def test_non_superuser_forbidden(self):
        self.client.force_login(self.normal)
        r = self.client.get('/manage/content/')
        self.assertEqual(r.status_code, 403)

    def test_superuser_sees_board(self):
        ContentOpportunity.objects.create(**self._opp())
        self.client.force_login(self.super)
        r = self.client.get('/manage/content/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'school fees calculator')

    def test_approve_via_dashboard(self):
        opp = ContentOpportunity.objects.create(**self._opp())
        self.client.force_login(self.super)
        r = self.client.post('/manage/content/',
                             {'pk': opp.pk, 'action': 'approve'})
        self.assertEqual(r.status_code, 302)
        opp.refresh_from_db()
        self.assertEqual(opp.status, 'approved')
