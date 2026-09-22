import json
import os

from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _seed_mwalimuhub_data(**kwargs):
    from .models import Category, Product, categories_file, products_file

    try:
        if Category.objects.exists() or Product.objects.exists():
            return
    except Exception:
        return

    if os.path.exists(categories_file()):
        try:
            with open(categories_file()) as f:
                categories = json.load(f)
            for name in categories:
                if name:
                    Category.objects.get_or_create(name=name)
        except Exception:
            pass

    if os.path.exists(products_file()):
        try:
            with open(products_file()) as f:
                products = json.load(f)
            for p in products:
                category_name = p.get('category', '')
                category = None
                if category_name:
                    category, _ = Category.objects.get_or_create(name=category_name)
                Product.objects.get_or_create(
                    id=p.get('id'),
                    defaults={
                        'name': p.get('name', ''),
                        'description': p.get('desc', ''),
                        'price': p.get('price', 0) or 0,
                        'category': category,
                        'grade': p.get('grade', ''),
                    }
                )
        except Exception:
            pass


def _post_migrate_receiver(sender, **kwargs):
    if sender.name == 'mwalimuhub':
        _seed_mwalimuhub_data(**kwargs)


class MwalimuhubConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'mwalimuhub'

    def ready(self):
        post_migrate.connect(_post_migrate_receiver, sender=self)
