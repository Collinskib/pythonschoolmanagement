import os
import sys

# Dynamically compute the project root directory (BASE_DIR)
# This allows the project to be moved between different hosting paths without code changes.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Insert the project root and the inner project settings folder into sys.path
# sys.path.insert(0, ...) gives priority to local modules over global packages
sys.path.insert(0, BASE_DIR)
sys.path.insert(1, os.path.join(BASE_DIR, 'schoolmanagement'))

# Set the Django settings module environment variable
os.environ['DJANGO_SETTINGS_MODULE'] = 'schoolmanagement.settings'

# Expose the WSGI application callable for Phusion Passenger
try:
    from schoolmanagement.wsgi import application
except ImportError:
    # Fallback in case of path resolution issues during initial setup
    from django.core.wsgi import get_wsgi_application
    application = get_wsgi_application()
