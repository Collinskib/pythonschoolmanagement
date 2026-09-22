from .settings import *

# Use an in-memory SQLite database for test runs when the MySQL user
# does not have permission to create a test database.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
