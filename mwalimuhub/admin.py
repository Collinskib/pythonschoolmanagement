from django.contrib import admin
from .models import Category, Product, export_categories, export_products


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        export_categories()


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'grade', 'price', 'has_image')
    list_filter = ('category', 'grade')
    search_fields = ('name', 'description')
    autocomplete_fields = ('category',)

    def has_image(self, obj):
        return bool(obj.image)
    has_image.boolean = True
    has_image.short_description = 'Image'

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        export_products()
