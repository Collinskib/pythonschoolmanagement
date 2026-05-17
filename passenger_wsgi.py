import os
import sys

# 1. Point to your application root directory
sys.path.insert(0, '/home/jxfkouen/mwalimu_ease')

# 2. Tell Django which settings module to load
os.environ['DJANGO_SETTINGS_MODULE'] = 'schoolmanagement.settings'

# 3. Expose the WSGI application callable for Phusion Passenger
from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
