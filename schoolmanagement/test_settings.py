from .settings import *

# Use an in-memory SQLite database for test runs when the MySQL user
# does not have permission to create a test database.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}

# The global rate limiter (100 req/60s per IP) trips during full-suite runs
# since every test request comes from 127.0.0.1 — effectively disable it here.
RATE_LIMIT = 1000000

# Manifest staticfiles storage requires a collectstatic run to resolve
# {% static %} tags; plain storage serves directly from STATICFILES_DIRS.
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

# Keep test cases isolated from one another; performance tests opt back in explicitly.
PUBLIC_PAGE_CACHE_ENABLED = False
INDEXNOW_ENABLED = False
