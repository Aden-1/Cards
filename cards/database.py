"""Database connection safety and small cross-backend helpers."""

from flask import current_app
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from .extensions import db


PUBLIC_READ_POOL_FALLBACK_SIZE = 2


def _public_read_pool_limit(app):
    """Return the validated public read ceiling, keeping the legacy two fallback."""
    configured = app.config.get('PUBLIC_READ_POOL_SIZE', PUBLIC_READ_POOL_FALLBACK_SIZE)
    if isinstance(configured, bool):
        return PUBLIC_READ_POOL_FALLBACK_SIZE
    try:
        limit = int(configured)
    except (TypeError, ValueError):
        return PUBLIC_READ_POOL_FALLBACK_SIZE
    return limit if limit > 0 else PUBLIC_READ_POOL_FALLBACK_SIZE


def configure_public_reads(app, engine):
    """Keep autocommit off the ORM pool and cap the extra connections per process."""
    if engine.dialect.name != 'postgresql' or not app.config['PUBLIC_READ_POOL']:
        return

    # Keep the measured read ceiling entirely in persistent sockets so busy
    # public reads do not repeatedly open overflow connections and redo TLS.
    # An omitted setting still falls back to the old two-connection ceiling.
    limit = _public_read_pool_limit(app)
    pool_size = limit
    max_overflow = 0

    # Reuse the exact database and TLS settings. PostgreSQL enforces read-only
    # transactions even if a future caller accidentally includes a writable CTE.
    options = engine.url.query.get('options', '')
    url = engine.url.update_query_dict({'options': f'{options} -c default_transaction_read_only=on'.strip()})
    app.extensions['public_reads'] = create_engine(
        url, isolation_level='AUTOCOMMIT',
        pool_size=pool_size, max_overflow=max_overflow,
        connect_args=app.config['SQLALCHEMY_ENGINE_OPTIONS']['connect_args'],
        pool_timeout=app.config['SQLALCHEMY_ENGINE_OPTIONS']['pool_timeout'],
        # The SELECT itself verifies this connection. The ORM still pre-pings.
        pool_use_lifo=True, pool_pre_ping=False,
    )


def warm_public_reader(app):
    """Pay for one TLS handshake before the first guest arrives."""
    reader = app.extensions.get('public_reads')
    if reader is None or not app.config['IS_PRODUCTION']:
        return
    try:
        with reader.connect() as connection:
            connection.exec_driver_sql('SELECT 1')
    except SQLAlchemyError:
        # A transient failure can recover on the next checkout. Never log the URL.
        app.logger.warning('Public database warmup deferred until first use.')


def public_rows(statement):
    """Load a public SELECT and any explicitly requested relationships. Always respect an existing transaction."""
    if not statement.is_select:
        raise ValueError('Public reads require a SELECT.')
    reader = current_app.extensions.get('public_reads')
    if reader is None or db.session().in_transaction():
        return db.session.execute(statement).all()

    # A stale socket can be replaced once because this pool is read-only and
    # no results have been returned. Never replay writes or ordinary SQL errors.
    for attempt in range(2):
        try:
            # Detach fully loaded previews before the template runs. A new
            # session per request keeps one visitor's objects out of others.
            with Session(reader) as session:
                return session.execute(statement).all()
        except DBAPIError as error:
            if attempt or not error.connection_invalidated:
                raise


def configure_engine(engine):
    """Install per-connection SQLite safety checks on one application engine."""
    if engine.dialect.name != 'sqlite':
        return

    def _enable_foreign_keys(dbapi_connection, connection_record):
        del connection_record
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute('PRAGMA foreign_keys = ON')
            cursor.execute('PRAGMA foreign_keys')
            enabled = cursor.fetchone()[0]
        finally:
            cursor.close()
        if enabled != 1:
            raise RuntimeError('SQLite foreign-key enforcement could not be enabled.')

    def _verify_foreign_keys(dbapi_connection, connection_record, connection_proxy):
        del connection_record, connection_proxy
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute('PRAGMA foreign_keys')
            enabled = cursor.fetchone()[0]
            if enabled != 1:
                cursor.execute('PRAGMA foreign_keys = ON')
                cursor.execute('PRAGMA foreign_keys')
                enabled = cursor.fetchone()[0]
        finally:
            cursor.close()
        if enabled != 1:
            raise RuntimeError('SQLite foreign-key enforcement is disabled.')

    event.listen(engine, 'connect', _enable_foreign_keys, insert=True)
    event.listen(engine, 'checkout', _verify_foreign_keys, insert=True)


def assert_sqlite_foreign_keys(connection):
    """Fail loudly when a test or operational check receives an unsafe handle."""
    if connection.dialect.name == 'sqlite':
        enabled = connection.execute(text('PRAGMA foreign_keys')).scalar()
        if enabled != 1:
            raise AssertionError('SQLite foreign-key enforcement is disabled.')
