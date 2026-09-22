# portal/sitemaps.py
from django.contrib.sitemaps import Sitemap
from django.urls import reverse
from portal.models import BlogPost
  # Assuming you have a blog model or swap model

class StaticViewSitemap(Sitemap):
    priority = 0.8
    changefreq = 'weekly'

    def items(self):
        # List of the named URL patterns that you want crawled publicly
        return ['landing', 'about', 'support', 'upgrade', 'privacy', 'terms', 'login', 'swap_home', 'swap_standards','swap']

    def location(self, item):
        return reverse(item)

class BlogSitemap(Sitemap):
    changefreq = "daily"
    priority = 0.7

    def items(self):
        # Only return published blog posts for public indexing
        return BlogPost.objects.filter(status='published')  # adjust filter matching your models.py

    def lastmod(self, obj):
        return obj.updated_at  # or obj.created_at