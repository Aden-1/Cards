"""Application configuration parsing and production validation."""

import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from limits import parse_many


DEFAULT_RATE_LIMITS = {
    'login': '10 per 15 minutes',
    'register': '5 per hour',
    'forgot_password': '5 per hour',
    'two_factor': '10 per 15 minutes',
    'reset_password': '10 per hour',
    'account': '10 per hour',
    'delete_account': '3 per hour',
    'admin_users': '30 per hour',
    'feedback': '10 per hour',
    'start_quiz': '10 per minute',
    'search': '60 per minute',
    'import_deck': '10 per hour',
    'public_copy': '20 per hour',
    'content_mutation': '120 per hour',
    # Each card can produce a rating during a long study session.
    'study_rating': '60 per minute',
    'quiz_answer_saves': '120 per minute',
    'api': '120 per minute',
}

_INSECURE_SECRET_MARKERS = (
    'change-me',
    'changeme',
    'dev-only',
    'replace-with',
    'your-secret',
)


def _validate_production_secret(name, value):
    """Reject missing, placeholder, and trivially guessable production keys."""
    if not isinstance(value, str) or len(value) < 32:
        raise RuntimeError(f'{name} must be at least 32 characters in production.')
    normalized = value.strip().lower()
    if any(marker in normalized for marker in _INSECURE_SECRET_MARKERS) or len(set(value)) < 4:
        raise RuntimeError(f'{name} must not use a placeholder or trivially weak value in production.')


def _env_bool(name, default=False):
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_int(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f'{name} must be an integer.') from exc


def _env_str(name, default=None):
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _env_list(name):
    value = os.environ.get(name)
    if not value:
        return None
    values = [item.strip() for item in value.split(',') if item.strip()]
    return values or None


def validate_rate_limit(name, value):
    """Validate one bounded Flask-Limiter policy."""
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f'{name} must be a non-empty rate limit expression.')
    try:
        items = parse_many(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f'{name} is not a valid rate limit expression.') from exc
    if len(items) != 1:
        raise RuntimeError(f'{name} must contain exactly one rate limit expression.')
    item = items[0]
    if not 1 <= item.amount <= 10_000 or not 1 <= item.get_expiry() <= 86_400:
        raise RuntimeError(f'{name} must allow 1-10000 requests over a window from 1 second to 24 hours.')
    return value.strip()


def validate_rate_limits(rate_limits):
    return {
        name: validate_rate_limit(f'RATE_LIMIT_{name.upper()}', value)
        for name, value in rate_limits.items()
    }


def rate_limit_storage_uri(require_shared_store):
    """Compatibility helper for callers that validate storage independently."""
    configured_uri = _env_str('RATELIMIT_STORAGE_URI') or _env_str('REDIS_URL')
    if require_shared_store and not configured_uri:
        raise RuntimeError('RATELIMIT_STORAGE_URI or REDIS_URL must be set to a shared Redis URL outside development/testing.')
    storage_uri = configured_uri or 'memory://'
    if require_shared_store and not storage_uri.startswith(('redis://', 'rediss://')):
        raise RuntimeError('RATELIMIT_STORAGE_URI must use redis:// or rediss:// outside development/testing.')
    return storage_uri


def normalize_database_url(url, require_ssl=False):
    if url.startswith('postgres://'):
        url = url.replace('postgres://', 'postgresql+psycopg://', 1)
    elif url.startswith('postgresql://'):
        url = url.replace('postgresql://', 'postgresql+psycopg://', 1)
    if require_ssl and url.startswith('postgresql+psycopg://'):
        # Read the actual connection option, not a substring in a password or
        # another parameter. Reject ambiguous modes and plaintext fallback.
        options = parse_qs(urlsplit(url).query, keep_blank_values=True)
        modes = options.get('sslmode', [])
        if not modes:
            url = f"{url}{'&' if '?' in url else '?'}sslmode=require"
        elif len(modes) != 1 or modes[0] not in {'require', 'verify-ca', 'verify-full'}:
            raise RuntimeError('Production DATABASE_URL must require PostgreSQL TLS.')
    return url


def _custom_orm_pool():
    # Keep the previous budget when operators set either ORM pool option.
    return 'DB_POOL_SIZE' in os.environ or 'DB_MAX_OVERFLOW' in os.environ


def build_engine_options(database_url):
    if database_url.startswith('sqlite'):
        return {}
    # psycopg gives connect_args precedence over URL parameters. Keep any
    # explicit operator settings and supply defaults only for missing options.
    supplied = parse_qs(urlsplit(database_url).query, keep_blank_values=True)
    defaults = {
        'keepalives': 1, 'keepalives_idle': 60,
        'keepalives_interval': 15, 'keepalives_count': 4,
        'connect_timeout': 5,
    }
    return {
        'pool_pre_ping': True,
        # Reuse the most recently healthy socket. Leave TLS options in the URL.
        'pool_use_lifo': True,
        'pool_recycle': _env_int('DB_POOL_RECYCLE', 1800),
        'connect_args': {key: value for key, value in defaults.items() if key not in supplied},
        'pool_size': _env_int('DB_POOL_SIZE', 5 if _custom_orm_pool() else 4),
        'max_overflow': _env_int('DB_MAX_OVERFLOW', 2 if _custom_orm_pool() else 1),
        'pool_timeout': _env_int('DB_POOL_TIMEOUT', 10),
    }


class JsonLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
        }
        if record.exc_info:
            payload['exception'] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(is_production):
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO if is_production else logging.WARNING)


def load_config(overrides=None):
    """Build an independent config mapping from env defaults plus overrides."""
    overrides = dict(overrides or {})
    environment_name = str(
        overrides.get('APP_ENV', os.environ.get('APP_ENV', os.environ.get('FLASK_ENV', 'development')))
    ).lower()
    if overrides.get('TESTING') and 'APP_ENV' not in overrides:
        environment_name = 'testing'
    is_production = environment_name == 'production'
    allows_memory = environment_name in ('development', 'testing')
    secret_key = overrides.get('SECRET_KEY', os.environ.get('SECRET_KEY'))
    if is_production and not secret_key:
        raise RuntimeError('SECRET_KEY must be set in production.')

    explicit_storage_uri = (
        overrides.get('RATELIMIT_STORAGE_URI')
        if 'RATELIMIT_STORAGE_URI' in overrides
        else _env_str('RATELIMIT_STORAGE_URI')
    )
    heroku_redis_uri = _env_str('REDIS_URL')
    storage_uri = explicit_storage_uri or heroku_redis_uri
    if not storage_uri:
        storage_uri = 'memory://'
    if not allows_memory and not storage_uri.startswith(('redis://', 'rediss://')):
        raise RuntimeError('RATELIMIT_STORAGE_URI must use redis:// or rediss:// outside development/testing.')

    config = {
        'APP_ENV': environment_name,
        # A local SQLite database starts empty. Apply the checked-in schema
        # migrations automatically in development so restarting the app cannot
        # leave it serving an uninitialized database file.
        'AUTO_MIGRATE_LOCAL': _env_bool('AUTO_MIGRATE_LOCAL', default=environment_name == 'development'),
        'SECRET_KEY': secret_key or 'dev-only-change-me',
        'SESSION_COOKIE_HTTPONLY': True,
        'SESSION_COOKIE_SAMESITE': 'Lax',
        'SESSION_COOKIE_SECURE': is_production or _env_bool('SESSION_COOKIE_SECURE'),
        'PERMANENT_SESSION_LIFETIME': timedelta(days=_env_int('SESSION_LIFETIME_DAYS', 7)),
        'IS_PRODUCTION': is_production,
        'PREFERRED_URL_SCHEME': 'https' if is_production else 'http',
        'MAX_CONTENT_LENGTH': _env_int('MAX_CONTENT_LENGTH', 2 * 1024 * 1024),
        # Set to zero to bypass the small per-process homepage cache.
        # A small, separate pool keeps read-only queries out of write transactions.
        'PUBLIC_READ_POOL': _env_bool('PUBLIC_READ_POOL', default=True),
        # Four read connections plus five ORM connections keep the ceiling at nine.
        'PUBLIC_READ_POOL_SIZE': _env_int('PUBLIC_READ_POOL_SIZE', 2 if _custom_orm_pool() else 4),
        'HOMEPAGE_CACHE_SECONDS': _env_int('HOMEPAGE_CACHE_SECONDS', 300 if is_production else 0),
        'PRECOMPRESS_STATIC': _env_bool('PRECOMPRESS_STATIC', default=is_production),
        'COMPRESS_ALGORITHM': ['br', 'gzip'],
        'COMPRESS_ALGORITHM_STREAMING': ['br', 'gzip'],
        'COMPRESS_BR_LEVEL': _env_int('COMPRESS_BR_LEVEL', 6),
        'COMPRESS_MIN_SIZE': _env_int('COMPRESS_MIN_SIZE', 500),
        'PASSWORD_RESET_TOKEN_MAX_AGE_SECONDS': _env_int('PASSWORD_RESET_TOKEN_MAX_AGE_SECONDS', 3600),
        'QUIZ_ATTEMPT_MAX_AGE_SECONDS': _env_int('QUIZ_ATTEMPT_MAX_AGE_SECONDS', 7200),
        'MAX_ACTIVE_QUIZ_ATTEMPTS': _env_int('MAX_ACTIVE_QUIZ_ATTEMPTS', 5),
        'MAX_QUIZ_QUESTIONS': _env_int('MAX_QUIZ_QUESTIONS', 50),
        'PUBLIC_REGISTRATION_ENABLED': _env_bool('PUBLIC_REGISTRATION_ENABLED', default=not is_production),
        'SENTRY_DSN': _env_str('SENTRY_DSN'),
        'SENTRY_TRACES_SAMPLE_RATE': float(_env_str('SENTRY_TRACES_SAMPLE_RATE', '0') or 0),
        'SAMPLE_OWNER_ID': _env_str('SAMPLE_OWNER_ID'),
        'RELEASE_VERSION': _env_str('RELEASE_VERSION'),
        'MAIL_SERVER': _env_str('MAIL_SERVER'),
        'MAIL_PORT': _env_int('MAIL_PORT', 587),
        'MAIL_USERNAME': _env_str('MAIL_USERNAME'),
        'MAIL_PASSWORD': _env_str('MAIL_PASSWORD'),
        'MAIL_USE_TLS': _env_bool('MAIL_USE_TLS', default=True),
        'MAIL_USE_SSL': _env_bool('MAIL_USE_SSL'),
        'MAIL_DEFAULT_SENDER': _env_str('MAIL_DEFAULT_SENDER'),
        'PASSWORD_RESET_URL_BASE': _env_str('PASSWORD_RESET_URL_BASE'),
        'PASSWORD_RESET_LOOKUP_KEY': _env_str('PASSWORD_RESET_LOOKUP_KEY') or secret_key or 'dev-only-change-me',
        'PASSWORD_RESET_KEY_PREFIX': _env_str('PASSWORD_RESET_KEY_PREFIX', 'cards-password-reset'),
        'PASSWORD_RESET_QUEUE_URL': _env_str('PASSWORD_RESET_QUEUE_URL'),
        'PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS': _env_int('PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS', 2),
        'PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS': _env_int('PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS', 10),
        'EMAIL_VERIFICATION_URL_BASE': _env_str('EMAIL_VERIFICATION_URL_BASE'),
        'EMAIL_VERIFICATION_TOKEN_MAX_AGE_SECONDS': _env_int('EMAIL_VERIFICATION_TOKEN_MAX_AGE_SECONDS', 86400),
        'TWO_FACTOR_ENCRYPTION_KEY': _env_str('TWO_FACTOR_ENCRYPTION_KEY'),
        'TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS': _env_int('TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS', 600),
        'TWO_FACTOR_CHALLENGE_MAX_AGE_SECONDS': _env_int('TWO_FACTOR_CHALLENGE_MAX_AGE_SECONDS', 600),
        'RATELIMIT_STORAGE_URI': storage_uri,
        'RATELIMIT_KEY_PREFIX': _env_str('RATELIMIT_KEY_PREFIX', 'cards'),
        'RATELIMIT_HEADERS_ENABLED': True,
        'RATELIMIT_HEADER_RETRY_AFTER_VALUE': 'delta-seconds',
        'RATELIMIT_STRATEGY': 'cards-fixed-window',
        'RATELIMIT_SWALLOW_ERRORS': False,
        # Keep crawlers on one domain even when the app also has a Heroku hostname.
        'SITE_ORIGIN': _env_str('SITE_ORIGIN', 'https://cardslearning.app'),
        'TRUSTED_HOSTS': _env_list('TRUSTED_HOSTS'),
        'TRUST_PROXY_HOPS': _env_int('TRUST_PROXY_HOPS', 0),
    }
    config['PASSWORD_RESET_EMAILS_ENABLED'] = _env_bool('PASSWORD_RESET_EMAILS_ENABLED', default=is_production) and bool(
        config['MAIL_SERVER'] and config['MAIL_DEFAULT_SENDER']
    )
    config['RATE_LIMITS'] = {
        name: _env_str(f'RATE_LIMIT_{name.upper()}', default)
        for name, default in DEFAULT_RATE_LIMITS.items()
    }
    config.update(overrides)
    if config['PUBLIC_READ_POOL'] and config['PUBLIC_READ_POOL_SIZE'] < 1:
        raise RuntimeError('PUBLIC_READ_POOL_SIZE must be positive.')
    config['IS_PRODUCTION'] = str(config.get('APP_ENV', environment_name)).lower() == 'production'

    if config['IS_PRODUCTION']:
        _validate_production_secret('SECRET_KEY', config.get('SECRET_KEY'))
        _validate_production_secret(
            'PASSWORD_RESET_LOOKUP_KEY', config.get('PASSWORD_RESET_LOOKUP_KEY'),
        )
        if config.get('TWO_FACTOR_ENCRYPTION_KEY'):
            _validate_production_secret(
                'TWO_FACTOR_ENCRYPTION_KEY', config['TWO_FACTOR_ENCRYPTION_KEY'],
            )

    for name in ('QUIZ_ATTEMPT_MAX_AGE_SECONDS', 'MAX_ACTIVE_QUIZ_ATTEMPTS', 'MAX_QUIZ_QUESTIONS'):
        if config[name] < 1:
            raise RuntimeError(f'{name} must be greater than zero.')
    if not re.fullmatch(r'[A-Za-z0-9:_-]{1,64}', config['PASSWORD_RESET_KEY_PREFIX']):
        raise RuntimeError('PASSWORD_RESET_KEY_PREFIX must be 1-64 letters, numbers, colons, underscores, or dashes.')
    if not re.fullmatch(r'[A-Za-z0-9:_-]{1,64}', config['RATELIMIT_KEY_PREFIX']):
        raise RuntimeError('RATELIMIT_KEY_PREFIX must be 1-64 letters, numbers, colons, underscores, or dashes.')
    for name, maximum in (('PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS', 5), ('PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS', 30)):
        if not 1 <= config[name] <= maximum:
            raise RuntimeError(f'{name} must be between 1 and {maximum}.')
    if not 0 <= config['SENTRY_TRACES_SAMPLE_RATE'] <= 1:
        raise RuntimeError('SENTRY_TRACES_SAMPLE_RATE must be between 0 and 1.')
    if not 60 <= config['EMAIL_VERIFICATION_TOKEN_MAX_AGE_SECONDS'] <= 604800:
        raise RuntimeError('EMAIL_VERIFICATION_TOKEN_MAX_AGE_SECONDS must be between 60 seconds and 7 days.')
    if not 60 <= config['TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS'] <= 3600:
        raise RuntimeError('TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS must be between 60 seconds and 1 hour.')
    if not 60 <= config['TWO_FACTOR_CHALLENGE_MAX_AGE_SECONDS'] <= 3600:
        raise RuntimeError('TWO_FACTOR_CHALLENGE_MAX_AGE_SECONDS must be between 60 seconds and 1 hour.')
    if config['TWO_FACTOR_ENCRYPTION_KEY'] and len(config['TWO_FACTOR_ENCRYPTION_KEY']) < 32:
        raise RuntimeError('TWO_FACTOR_ENCRYPTION_KEY must be at least 32 characters.')
    config['RATE_LIMITS'] = validate_rate_limits(config['RATE_LIMITS'])
    if not config['PASSWORD_RESET_QUEUE_URL'] and storage_uri.startswith(('redis://', 'rediss://')):
        config['PASSWORD_RESET_QUEUE_URL'] = storage_uri
    # Heroku KVS uses self-signed TLS. A separate queue must never inherit
    # the limiter's exception, and REDIS_URL alone does not identify Heroku.
    def redis_options(uri):
        if _env_str('DYNO') and uri and uri == heroku_redis_uri and uri.startswith('rediss://'):
            return {'ssl_cert_reqs': None}
        return {}

    config.setdefault('RATELIMIT_STORAGE_OPTIONS', redis_options(storage_uri))
    config.setdefault('PASSWORD_RESET_REDIS_OPTIONS', redis_options(config['PASSWORD_RESET_QUEUE_URL']))
    if config['PASSWORD_RESET_EMAILS_ENABLED'] and not config['PASSWORD_RESET_QUEUE_URL']:
        raise RuntimeError('PASSWORD_RESET_QUEUE_URL or RATELIMIT_STORAGE_URI must be set when email is enabled.')
    if config['IS_PRODUCTION'] and config['PASSWORD_RESET_EMAILS_ENABLED'] and not config['PASSWORD_RESET_URL_BASE']:
        raise RuntimeError('PASSWORD_RESET_URL_BASE must be set when email is enabled in production.')
    if config['PASSWORD_RESET_QUEUE_URL'] and not config['PASSWORD_RESET_QUEUE_URL'].startswith(('redis://', 'rediss://')):
        raise RuntimeError('PASSWORD_RESET_QUEUE_URL must use redis:// or rediss://.')
    if config['IS_PRODUCTION'] and not config['TRUSTED_HOSTS']:
        raise RuntimeError('TRUSTED_HOSTS must be set in production.')
    if not 0 <= config['TRUST_PROXY_HOPS'] <= 5:
        raise RuntimeError('TRUST_PROXY_HOPS must be between 0 and 5.')

    # The Heroku cutover setting must never redirect local tests or migrations
    # away from the database explicitly selected for development or testing.
    external_database = None if allows_memory else _env_str('CARDS_DATABASE_URL')
    database_url = (
        config.get('SQLALCHEMY_DATABASE_URI') or config.get('DATABASE_URL')
        or external_database or _env_str('DATABASE_URL')
    )
    if config['IS_PRODUCTION'] and not database_url:
        raise RuntimeError('DATABASE_URL must be set in production.')
    database_url = normalize_database_url(database_url or 'sqlite:///cards.db', require_ssl=config['IS_PRODUCTION'])
    if config['IS_PRODUCTION'] and not database_url.startswith('postgresql+psycopg://'):
        raise RuntimeError('DATABASE_URL must use PostgreSQL in production.')
    config['SQLALCHEMY_DATABASE_URI'] = database_url
    config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    config['SQLALCHEMY_ENGINE_OPTIONS'] = build_engine_options(database_url)
    config['DATABASE_SSL_REQUIRED'] = config['IS_PRODUCTION'] and database_url.startswith('postgresql+psycopg://')
    return config
