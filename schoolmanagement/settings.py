"""
Django settings for schoolmanagement project.
Optimized for Mwalimu Ease production deployment.
"""

import os
from pathlib import Path
from dotenv import load_dotenv
import pymysql
import environ  # Import django-environ
from django.core.exceptions import ImproperlyConfigured

pymysql.install_as_MySQLdb()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from the .env file
load_dotenv()

# SECURITY WARNING: keep the secret key used in production secret!
# Must be set via the DJANGO_SECRET_KEY environment variable.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    raise ImproperlyConfigured(
        'The DJANGO_SECRET_KEY environment variable is not set. '
        'Add it to your .env file or export it before running the server.'
    )

# SECURITY WARNING: don't run with debug turned on in production!
# Defaults to False for safety; set DEBUG=True in .env for local development.
DEBUG = os.environ.get('DEBUG', 'False') == 'True'

env = environ.Env(
    # set casting and default values
    DEBUG=(bool, False)
)

# In production on shared hosting, allow your domain name and local routes
ALLOWED_HOSTS = ['.local', 'localhost', '127.0.0.1', 'www.mwalimuease.com','mwalimuease.com', '10.11.179.25', '10.36.181.25']

# If you want to temporarily use the wildcard for quick phone testing:
# ALLOWED_HOSTS = ['*']

# Production Security
CSRF_TRUSTED_ORIGINS = ['https://mwalimuease.com', 'https://www.mwalimuease.com']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Cookie Security (Production Only)
# Security configurations
# Cookie & Authentication Security Configuration
if not DEBUG:
    # Production settings (Live Server)
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    
    # Force Allauth to use HTTPS only on the live production server
    ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'https'
else:
    # Local development settings (Your ThinkPad)
    SECURE_SSL_REDIRECT = False
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False
    
    # Allow local HTTP traffic for testing
    OAUTHLIB_INSECURE_TRANSPORT = 1
    ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'http'  # ← Force plain HTTP locally

# Cookie hardening (applies in all environments)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = True

INSTALLED_APPS = [
    'whitenoise.runserver_nostatic',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.sitemaps',
          # ← required by allauth
    
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',  # ← Google provider
    
    'portal',
    'swap',
]

SITE_ID = 1
SOCIALACCOUNT_STORE_TOKENS = True
SOCIALACCOUNT_ADAPTER = 'portal.adapters.SafeSocialAccountAdapter'
SOCIALACCOUNT_LOGIN_ON_GET = True

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'portal.middleware.SubscriptionMiddleware', # Subscription Expiry Check
    'portal.middleware.RateLimitMiddleware',  # Rate Limiting
]

# Rate Limiting Configuration
RATE_LIMIT = 100  # 100 requests
RATE_LIMIT_WINDOW = 60  # per 60 seconds

# Caching Configuration
# Switch to DatabaseCache for production to support multi-process workers (Passenger/Gunicorn)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache_table',
    }
}

ROOT_URLCONF = 'schoolmanagement.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': False,  # ← must be False
        'OPTIONS': {
            'loaders': [
                'django.template.loaders.filesystem.Loader',
                'django.template.loaders.app_directories.Loader',
            ],
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'portal.context_processors.academic_info',
                'portal.context_processors.school_info',
                'portal.context_processors.breadcrumbs',
            ],
        },
    },
]

WSGI_APPLICATION = 'schoolmanagement.wsgi.application'


#reset password 



# Email Settings
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'mail.mwalimuease.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 465))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', 'support@mwalimuease.com')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'True') == 'True'
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'False') == 'True'
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Mwalimu Ease Support <support@mwalimuease.com>')

# Optional: Link expiration time in seconds (e.g., 3 days = 259200 seconds)
PASSWORD_RESET_TIMEOUT = 259200

# Database Configuration
DATABASES = {
    'default': env.db()
}

if DATABASES['default'] and 'mysql' in DATABASES['default'].get('ENGINE', ''):
    DATABASES['default']['OPTIONS'] = {
        'init_command': "SET sql_mode='STRICT_TRANS_TABLES', time_zone='+03:00';",
        'charset': 'utf8mb4',
    }

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend', # Standard Django auth
    'allauth.account.auth_backends.AuthenticationBackend', # allauth specific auth
]

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Google Auth Providers - Pulls safely from Environment variables
SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'APP': {
            'client_id': os.environ.get('GOOGLE_CLIENT_ID', ''),
            'secret': os.environ.get('GOOGLE_SECRET'),
            'key': ''
        },
        'SCOPE': [
            'profile',
            'email',
        ],
        'AUTH_PARAMS': {
            'access_type': 'online',
        }
    }
}

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'  # Updated to local Kenyan time!
USE_I18N = True
USE_TZ = True



# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

# WhiteNoise storage configuration
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

WHITENOISE_MANIFEST_STRICT = False

# Media files (User uploads)
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
AUTH_USER_MODEL = 'portal.User'

# Login Configuration
LOGIN_URL = 'portal:login'
LOGIN_REDIRECT_URL = 'portal:dashboard'
LOGOUT_REDIRECT_URL = 'portal:login'

# Bulk Upload Settings
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000  # Increase to handle large bulk uploads
