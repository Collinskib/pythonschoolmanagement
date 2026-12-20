"""
Django settings for schoolmanagement project.
Optimized for Mwalimu Ease production deployment.
"""

import os
from pathlib import Path
from dotenv import load_dotenv
import pymysql
import environ  # Import django-environ

pymysql.install_as_MySQLdb()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from the .env file
load_dotenv()

# SECURITY WARNING: keep the secret key used in production secret!
# It will read from .env; falls back to a development key if .env doesn't exist locally
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'django-insecure-mk(&r&+_*-$pf^13x4fhfmbex8&d++ycbutf(xeqg%q&)morqo')

# SECURITY WARNING: don't run with debug turned on in production!
# It reads from .env. If 'False', DEBUG becomes False.
DEBUG = os.environ.get('DEBUG', 'True') == 'True'

env = environ.Env(
    # set casting and default values
    DEBUG=(bool, False)
)

# In production on shared hosting, allow your domain name and local routes
ALLOWED_HOSTS = ['.local', 'localhost', '127.0.0.1', '10.18.5.100', 'www.mwalimuease.com','mwalimuease.com', '10.11.179.25', '10.36.181.25', '192.168.118.6']

# If you want to temporarily use the wildcard for quick phone testing:
# ALLOWED_HOSTS = ['*']

# Production Security
CSRF_TRUSTED_ORIGINS = [
    'https://mwalimuease.com',
    'https://www.mwalimuease.com',
    'http://127.0.0.1:8000',
    'http://localhost:8000',
    'http://127.0.0.1:46201',
    'http://localhost:46201',
    'http://127.0.0.1:39007',
    'http://localhost:39007',
]
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = not DEBUG

# Cookie Security (Production Only)
# Security configurations
# Cookie & Authentication Security Configuration
if not DEBUG:
    # Production settings (Live Server)
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    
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

INSTALLED_APPS = [
    'whitenoise.runserver_nostatic',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'django.contrib.sites',
    'django.contrib.sitemaps',
          # ← required by allauth
    
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',  # ← Google provider
    
    'portal',
    'mwalimuhub',
    'certificates',
    'payroll',
    'swap',
    'elections',
    'assessments',
    'health',
    'meals',
    'staffops',
    'passkeys',
    'feedback',
    'darasa',
    'learning',
]

SITE_ID = 1
SOCIALACCOUNT_STORE_TOKENS = True
SOCIALACCOUNT_ADAPTER = 'portal.adapters.SafeSocialAccountAdapter'
SOCIALACCOUNT_LOGIN_ON_GET = True
# Unknown Google emails get an explicit confirmation screen instead of a
# silently-provisioned account — stops staff from one-click creating accounts.
SOCIALACCOUNT_AUTO_SIGNUP = False

MIDDLEWARE = [
    'django.middleware.gzip.GZipMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'portal.middleware.CanonicalHostMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'portal.middleware.SubscriptionMiddleware', # Subscription Expiry Check
    'portal.middleware.SchoolApprovalMiddleware', # Blocks unapproved schools
    'portal.middleware.PrivacyNoticeMiddleware', # Existing-user privacy notice review
    'portal.middleware.ActivityLogMiddleware', # Audit trail for member actions
    'portal.middleware.RateLimitMiddleware',  # Rate Limiting
    'portal.acquisition.AcquisitionAttributionMiddleware',
]

# Rate Limiting Configuration
RATE_LIMIT = 100  # 100 requests
RATE_LIMIT_WINDOW = 60  # per 60 seconds

# Caching Configuration
# LocMem is much faster than DatabaseCache for a single process.
# When Redis/Memcached becomes available, switch to django-redis and
# set REDIS_URL in your .env to override this.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

PUBLIC_PAGE_CACHE_ENABLED = os.environ.get('PUBLIC_PAGE_CACHE_ENABLED', 'True') == 'True'
INDEXNOW_ENABLED = os.environ.get('INDEXNOW_ENABLED', 'True') == 'True'

# Serve session reads from the cache; writes still go to the DB.
SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'

ROOT_URLCONF = 'schoolmanagement.urls'

_TEMPLATE_LOADERS = [
    'django.template.loaders.filesystem.Loader',
    'django.template.loaders.app_directories.Loader',
]

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': False,  # ← must be False
        'OPTIONS': {
            # In production, cache compiled templates instead of re-reading
            # them from disk on every render.
            'loaders': (
                _TEMPLATE_LOADERS if DEBUG
                else [('django.template.loaders.cached.Loader', _TEMPLATE_LOADERS)]
            ),
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'portal.seo.canonical_context',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'portal.context_processors.academic_info',
                'portal.context_processors.school_info',
                'portal.context_processors.breadcrumbs',
                'portal.context_processors.nav_intro',
                'portal.context_processors.page_index',
                'portal.context_processors.notification_info',
                'portal.context_processors.show_elective_groups',
                'staffops.context_processors.ops_context',
                'feedback.context_processors.feedback_flags',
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

# New-school registration notifications (site ops).
SCHOOL_APPROVAL_NOTIFY_EMAIL = os.environ.get('SCHOOL_APPROVAL_NOTIFY_EMAIL', '')
SCHOOL_APPROVAL_NOTIFY_CC = [
    "collinskibowen@gmail.com",
    "wecarecenter790@gmail.com",
]
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Mwalimu Ease Support <support@mwalimuease.com>')

# Optional: Link expiration time in seconds (e.g., 3 days = 259200 seconds)
PASSWORD_RESET_TIMEOUT = 259200

# External services linked from the portal navigation.
KEMI_GUIDANCE_URL = os.environ.get('KEMI_GUIDANCE_URL', 'https://guidance.kemi.ac.ke')

# Mwalimu Darasa — live-room media provider (LiveKit).
# Leave unset to run the module without live audio/video.
LIVEKIT_URL = os.environ.get('LIVEKIT_URL', '')
LIVEKIT_API_KEY = os.environ.get('LIVEKIT_API_KEY', '')
LIVEKIT_API_SECRET = os.environ.get('LIVEKIT_API_SECRET', '')
LIVEKIT_WEBHOOK_SECRET = os.environ.get('LIVEKIT_WEBHOOK_SECRET', '')

# Database Configuration
# Prefer DATABASE_URL; fall back to DB_* variables if it is missing.
try:
    DATABASES = {
        'default': env.db()
    }
except Exception:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': os.environ.get('DB_NAME'),
            'USER': os.environ.get('DB_USER'),
            'PASSWORD': os.environ.get('DB_PASSWORD'),
            'HOST': os.environ.get('DB_HOST', '127.0.0.1'),
            'PORT': os.environ.get('DB_PORT', '3306'),
        }
    }

if DATABASES['default'] and 'mysql' in DATABASES['default'].get('ENGINE', ''):
    DATABASES['default']['OPTIONS'] = {
        'init_command': "SET sql_mode='STRICT_TRANS_TABLES', time_zone='+03:00';",
        'charset': 'utf8mb4',
    }

# Reuse DB connections for 10 minutes instead of opening/closing on every request
DATABASES['default']['CONN_MAX_AGE'] = 600

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend', # Standard Django auth
    'allauth.account.auth_backends.AuthenticationBackend', # allauth specific auth
    'passkeys.backend.PasskeyModelBackend', # FIDO2/WebAuthn biometric login
]

# WebAuthn / Passkeys (biometric login)
# RP ID must match the site domain — derive from the request host so it works
# on localhost, staging, and production without changes.
FIDO_SERVER_ID = lambda request: request.get_host().split(':')[0]
FIDO_SERVER_NAME = 'Mwalimu Ease'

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
            'client_id': os.environ.get('GOOGLE_CLIENT_ID', 'REMOVED_GOOGLE_CLIENT_ID.apps.googleusercontent.com'),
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
# public/static is served directly by Apache under the cPanel Passenger
# layout (DocumentRoot = <app>/public), so static assets never consume a
# Passenger entry-process slot — WhiteNoise remains as the in-app fallback.
STATIC_ROOT = BASE_DIR / 'public' / 'static'
STATICFILES_DIRS = [BASE_DIR / 'static']

# WhiteNoise storage configuration
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "portal.storage.LenientCompressedManifestStaticFilesStorage",
    },
}

WHITENOISE_MANIFEST_STRICT = False
WHITENOISE_MAX_AGE = 31536000  # 1 year for versioned/hashed static files

# Media files (User uploads)
MEDIA_URL = '/media/'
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
# Allow large document/media uploads (hub resources, bulk imports) — default 2.5MB rejects them
DATA_UPLOAD_MAX_MEMORY_SIZE = 60 * 1024 * 1024  # 60 MB request body cap
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # stream files >10MB via temp files

# Mwalimu Hub external marketplace URL (set in environment to override the default hub subdomain)
MWALIMU_HUB_URL = os.environ.get('MWALIMU_HUB_URL', '')

# Token for the remote blog-post creation API
# Set a strong secret in production .env: BLOG_API_TOKEN=your-random-token
BLOG_API_TOKEN = os.environ.get('BLOG_API_TOKEN', '')
