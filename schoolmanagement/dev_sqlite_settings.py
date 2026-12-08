"""Local dev/verification settings: file-based SQLite, no MySQL needed.
Usage: DJANGO_SETTINGS_MODULE=schoolmanagement.dev_sqlite_settings venv/bin/python manage.py runserver"""
from .settings import *

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'dev_dashboard.sqlite3',
    }
}

RATE_LIMIT = 1000000

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

DEBUG = True
ALLOWED_HOSTS = ['*']
