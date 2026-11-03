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
