import json
import os
from django.db import models
from django.conf import settings
from django.core.files.storage import FileSystemStorage


hub_storage = FileSystemStorage(location=str(settings.BASE_DIR / 'uploads'))

GRADE_CHOICES = [
    ('PP1', 'PP1'),
    ('PP2', 'PP2'),
] + [(str(i), str(i)) for i in range(1, 13)] + [
    (f'Form {i}', f'Form {i}') for i in range(1, 5)
]


def data_dir():
    return str(settings.BASE_DIR / 'data')


def products_file():
    return os.path.join(data_dir(), 'products.json')


def categories_file():
    return os.path.join(data_dir(), 'categories.json')


def ensure_data_dir():
    os.makedirs(data_dir(), exist_ok=True)


def export_categories():
    ensure_data_dir()
    categories = list(Category.objects.values_list('name', flat=True).order_by('name'))
    with open(categories_file(), 'w') as f:
        json.dump(categories, f, indent=2)
    return categories


def export_products():
    ensure_data_dir()
    products = []
    for p in Product.objects.select_related('category').order_by('id'):
        products.append({
            'id': p.id,
            'name': p.name,
            'desc': p.description,
            'price': int(p.price),
            'image': p.image.name if p.image else '',
            'category': p.category.name if p.category else '',
            'grade': p.grade or '',
        })
    with open(products_file(), 'w') as f:
        json.dump(products, f, indent=2)
    return products


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name = 'Mwalimu Hub Category'
        verbose_name_plural = 'Mwalimu Hub Categories'
        ordering = ['name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        export_categories()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        export_categories()


class Product(models.Model):
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    price = models.PositiveIntegerField(default=0)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='products')
    grade = models.CharField(max_length=20, blank=True, choices=GRADE_CHOICES)
    image = models.FileField(storage=hub_storage, upload_to='', blank=True)

    class Meta:
        verbose_name = 'Mwalimu Hub Product'
        verbose_name_plural = 'Mwalimu Hub Products'
        ordering = ['name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        export_products()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        export_products()
