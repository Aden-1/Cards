"""Database connection safety and small cross-backend helpers."""

from flask import current_app
from sqlalchemy import create_engine, event, text

from .extensions import db


def configure_public_reads(app, engine):
    """Keep autocommit off the ORM pool and cap the extra connections per process."""
    if engine.dialect.name != 'postgresql' or not app.config['PUBLIC_READ_POOL']:
        return

    # Reuse the exact database and TLS settings. PostgreSQL enforces read-only
    # transactions even if a future caller accidentally includes a writable CTE.
    options = engine.url.query.get('options', '')
    url = engine.url.update_query_dict({'options': f'{options} -c default_transaction_read_only=on'.strip()})
    app.extensions['public_reads'] = create_engine(
        url, isolation_level='AUTOCOMMIT', pool_size=2, max_overflow=0,
        pool_timeout=app.config['SQLALCHEMY_ENGINE_OPTIONS']['pool_timeout'],
        pool_use_lifo=True, pool_pre_ping=True,
    )


def public_rows(statement):
    """Run one independent SELECT. Always respect an existing transaction."""
    if not statement.is_select:
        raise ValueError('Public reads require a SELECT.')
    reader = current_app.extensions.get('public_reads')
    if reader is None or db.session().in_transaction():
        return db.session.execute(statement).all()

    # Consume the result before returning the connection to the pool.
    with reader.connect() as connection:
        return connection.execute(statement).all()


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
