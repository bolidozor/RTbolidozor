import os

from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: os.path.join(BASE_DIR, ...)
#BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = "/data/"


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/2.2/howto/deployment/checklist/

# Secrets come from the environment, on the server from /data/bolidozor/.env. The repository is public.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    raise ImproperlyConfigured('Set DJANGO_SECRET_KEY, see the README')

DEBUG = os.environ.get('DJANGO_DEBUG') == '1'

# The public address, for links in e-mails and for forms sent through the HTTPS proxy
SITE_URL = os.environ.get('SITE_URL', 'https://rtbolidozor.astro.cz').rstrip('/')
CSRF_TRUSTED_ORIGINS = [SITE_URL]

ALLOWED_HOSTS = ['*']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_q',
    'rtbolidozor_backend.apps.RtbolidozorBackendConfig',
    'import_export',
    'rest_framework',
    'rest_framework.authtoken',
    'drf_spectacular',
    'drf_spectacular_sidecar',
    'corsheaders',
    'djoser',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.github',
    'channels',

    
]

REST_FRAMEWORK = {
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,  # Definuje počet položek na stránku
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}


SPECTACULAR_SETTINGS = {
    'TITLE': 'RTbolidozor API',
    'DESCRIPTION': "RTbolidozor data access API",
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': True,

    'SWAGGER_UI_DIST': 'SIDECAR',  # shorthand to use the sidecar instead
    'SWAGGER_UI_FAVICON_HREF': 'SIDECAR',
    'REDOC_DIST': 'SIDECAR',
    # OTHER SETTINGS
}


CORS_ALLOWED_ORIGINS = [
    "https://localhost:8080",
    "http://localhost:8080",
    "https://localhost:8888",
    "http://localhost:8888",
]

Q_CLUSTER = {

    'name': 'rtbolidozor_backend',
    'workers': 8,
    'recycle': 500,
    'timeout': 500,
    'retry': 3600,
    'compress': True,
    'save_limit': 250,
    'queue_limit': 500,
    'cpu_affinity': 1,
    'label': 'Django Q',
    'redis': {
        'host': 'redis',
        'port': 6379,
        'db': 0, },
    'orm': 'default',
}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'rtbolidozor_backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'rtbolidozor_backend.wsgi.application'


# Database
# https://docs.djangoproject.com/en/2.2/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DJANGO_DATABASE_NAME', ''),
        'USER': os.environ.get('DJANGO_DATABASE_USER', ''),
        'PASSWORD': os.environ.get('DJANGO_DATABASE_PASSWORD', ''),
        'HOST': 'db',
        'PORT': '5432',
    }
}


# Password validation
# https://docs.djangoproject.com/en/2.2/ref/settings/#auth-password-validators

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

AUTH_USER_MODEL = 'rtbolidozor_backend.BolidozorUser'

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]
LOGIN_URL = 'account'
LOGIN_REDIRECT_URL = '/portal/'

# New people sign in only with GitHub. Passwords remain for the admin and for API tokens.
# The callback address of the OAuth app is SITE_URL + /account/github/login/callback/, see urls.py
GITHUB_CLIENT_ID = os.environ.get('GITHUB_CLIENT_ID', '')
SOCIALACCOUNT_ONLY = True
SOCIALACCOUNT_QUERY_EMAIL = True
SOCIALACCOUNT_ADAPTER = 'rtbolidozor_backend.accounts.GitHubAdapter'
SOCIALACCOUNT_PROVIDERS = {'github': {
    'SCOPE': ['user:email'],
    'APPS': [{'client_id': GITHUB_CLIENT_ID, 'secret': os.environ.get('GITHUB_CLIENT_SECRET', '')}],
}}
ACCOUNT_EMAIL_VERIFICATION = 'none'
ACCOUNT_SIGNUP_FIELDS = ['username*', 'email']
ACCOUNT_DEFAULT_HTTP_PROTOCOL = SITE_URL.partition(':')[0]
ACCOUNT_LOGOUT_REDIRECT_URL = 'account'

# Registration through the API is closed, and nobody can make the server send e-mails
DJOSER = {'PERMISSIONS': {name: ['rest_framework.permissions.IsAdminUser'] for name in (
    'user_create', 'activation', 'password_reset', 'password_reset_confirm',
    'username_reset', 'username_reset_confirm')}}

# Without EMAIL_HOST no e-mails are sent or queued
MAIL_ENABLED = bool(os.environ.get('EMAIL_HOST'))
MAIL_SECURITY = os.environ.get('EMAIL_SECURITY', 'starttls')      # or ssl, none
DEFAULT_FROM_EMAIL = os.environ.get('EMAIL_FROM', '')
MAILERS = {'default': {
    'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
    'OPTIONS': {
        'host': os.environ.get('EMAIL_HOST', ''),
        'port': int(os.environ.get('EMAIL_PORT') or (465 if MAIL_SECURITY == 'ssl' else 587)),
        'username': os.environ.get('EMAIL_USER', ''),
        'password': os.environ.get('EMAIL_PASSWORD', ''),
        'use_tls': MAIL_SECURITY == 'starttls',
        'use_ssl': MAIL_SECURITY == 'ssl',
        'timeout': 20,
    },
}}


# Internationalization
# https://docs.djangoproject.com/en/2.2/topics/i18n/

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/2.2/howto/static-files/

STATIC_ROOT = os.path.join(BASE_DIR, 'static')
STATIC_URL = '/static/'
# Served straight from the installed packages, so that no collectstatic is needed
WHITENOISE_USE_FINDERS = True
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
MEDIA_URL = '/media/'


ASGI_APPLICATION = 'rtbolidozor_backend.asgi.application'

CHANNEL_LAYERS = {
    
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {
            "hosts": [("redis", 6379)],
        },
    },
}

# Without DEBUG Django would only e-mail the errors to ADMINS
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'loggers': {'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False}},
}
