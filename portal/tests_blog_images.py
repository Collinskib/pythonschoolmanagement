"""Regression tests for FB-2026-00161/00162 — rights-safe blog imagery."""
from django.test import TestCase
from django.urls import reverse

from portal.blog_images import (
    GENERIC_BLOG_IMAGE_ALT, GENERIC_BLOG_IMAGE_SRC, sanitize_blog_images,
)
from portal.models import BlogCategory, BlogPost


PEOPLE_IMAGE = (
    'https://upload.wikimedia.org/wikipedia/commons/2/2d/'
    'Girls_using_a_computer_in_Kenya.jpg'
)
CHILDREN_IMAGE = (
    'https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ea/'
    'Class_at_school.jpg/1280px-Class_at_school.jpg'
)


class BlogImageSanitizerTests(TestCase):
    def test_reported_people_photo_is_replaced_and_alt_rewritten(self):
        html = (
            f'<p><img src="{PEOPLE_IMAGE}" '
            'alt="Kenyan schoolgirls using a computer" '
            'style="width:100%;height:auto"></p>'
        )
        cleaned = sanitize_blog_images(html)
        self.assertIn(GENERIC_BLOG_IMAGE_SRC, cleaned)
        self.assertIn(GENERIC_BLOG_IMAGE_ALT, cleaned)
        self.assertIn('style="width:100%;height:auto"', cleaned)
        self.assertNotIn('Girls_using_a_computer_in_Kenya', cleaned)
        self.assertNotIn('schoolgirls', cleaned)

    def test_reported_children_photo_thumb_variant_is_replaced(self):
        html = f'<img src="{CHILDREN_IMAGE}" alt="Children in class">'
        cleaned = sanitize_blog_images(html)
        self.assertIn(GENERIC_BLOG_IMAGE_SRC, cleaned)
        self.assertNotIn('Class_at_school.jpg', cleaned)

    def test_unrelated_images_are_left_untouched(self):
        html = '<img src="https://images.unsplash.com/example" alt="Books">'
        self.assertEqual(sanitize_blog_images(html), html)


class BlogPostImageSafetyTests(TestCase):
    def setUp(self):
        self.category = BlogCategory.objects.create(name='Updates')

    def test_blogpost_save_sanitizes_blocklisted_content_image(self):
        post = BlogPost.objects.create(
            title='Placement guide', slug='placement-guide',
            category=self.category,
            content=f'<p><img src="{PEOPLE_IMAGE}" alt="Learners"></p>',
            summary='Summary', status=BlogPost.Status.PUBLISHED,
        )
        self.assertIn(GENERIC_BLOG_IMAGE_SRC, post.content)
        self.assertNotIn(PEOPLE_IMAGE, post.content)

    def test_homepage_listing_uses_generic_image_for_flagged_post(self):
        BlogPost.objects.create(
            title='Placement guide', slug='placement-guide',
            category=self.category,
            content=f'<p><img src="{PEOPLE_IMAGE}" alt="Learners"></p>',
            summary='Summary', status=BlogPost.Status.PUBLISHED,
        )
        resp = self.client.get(reverse('portal:blog_home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, GENERIC_BLOG_IMAGE_SRC)
        self.assertNotContains(resp, PEOPLE_IMAGE)
        self.assertNotContains(resp, 'upload.wikimedia.org')

    def test_detail_page_renders_generic_image_not_external_photo(self):
        BlogPost.objects.create(
            title='Course list', slug='course-list', category=self.category,
            content=f'<p><img src="{CHILDREN_IMAGE}" alt="Children"></p>',
            summary='Summary', status=BlogPost.Status.PUBLISHED,
        )
        resp = self.client.get(
            reverse('portal:blog_detail', kwargs={'slug': 'course-list'}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, GENERIC_BLOG_IMAGE_SRC)
        self.assertNotContains(resp, CHILDREN_IMAGE)
        self.assertNotContains(resp, 'thumb.wikimedia.org')
