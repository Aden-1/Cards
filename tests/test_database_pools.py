"""Regression coverage for bounded PostgreSQL public-read pools."""

import os
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.engine import make_url

from cards import database
from cards.config import build_engine_options, load_config


POSTGRES_URL = (
    'postgresql+psycopg://testuser@localhost/testdb'
    '?sslmode=verify-full&options=-c%20statement_timeout%3D5000'
)


class _FakeEngine:
    def __init__(self, url, dialect='postgresql'):
        self.dialect = SimpleNamespace(name=dialect)
        self.url = make_url(url)


class _FakeApp:
    def __init__(self, config):
        self.config = config
        self.extensions = {}


class DatabasePoolTests(unittest.TestCase):
    def _config(self, **overrides):
        config = {
            'PUBLIC_READ_POOL': True,
            'SQLALCHEMY_ENGINE_OPTIONS': {
                'connect_args': {'connect_timeout': 5, 'sslmode': 'verify-full'},
                'pool_timeout': 10,
                'pool_size': 4,
                'max_overflow': 1,
            },
        }
        config.update(overrides)
        return config

    def test_reader_uses_four_persistent_connections_without_overflow(self):
        app = _FakeApp(self._config(PUBLIC_READ_POOL_SIZE=4))
        engine = _FakeEngine(POSTGRES_URL)
        reader = object()

        with mock.patch.object(database, 'create_engine', return_value=reader) as create:
            database.configure_public_reads(app, engine)

        self.assertIs(app.extensions['public_reads'], reader)
        call = create.call_args
        self.assertEqual(call.kwargs['pool_size'], 4)
        self.assertEqual(call.kwargs['max_overflow'], 0)
        self.assertEqual(call.kwargs['pool_size'] + call.kwargs['max_overflow'], 4)
        self.assertEqual(call.kwargs['isolation_level'], 'AUTOCOMMIT')
        self.assertTrue(call.kwargs['pool_use_lifo'])
        self.assertFalse(call.kwargs['pool_pre_ping'])
        self.assertEqual(
            call.kwargs['connect_args'],
            app.config['SQLALCHEMY_ENGINE_OPTIONS']['connect_args'],
        )
        self.assertEqual(call.kwargs['pool_timeout'], 10)

        url = str(call.args[0])
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query['sslmode'], ['verify-full'])
        self.assertIn('statement_timeout=5000', query['options'][0])
        self.assertIn('default_transaction_read_only=on', query['options'][0])

    def test_reader_falls_back_to_legacy_two_connection_ceiling(self):
        cases = (
            {},
            {'PUBLIC_READ_POOL_SIZE': None},
            {'PUBLIC_READ_POOL_SIZE': 0},
            {'PUBLIC_READ_POOL_SIZE': -2},
            {'PUBLIC_READ_POOL_SIZE': 'invalid'},
            {'PUBLIC_READ_POOL_SIZE': True},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                app = _FakeApp(self._config(**overrides))
                with mock.patch.object(database, 'create_engine', return_value=object()) as create:
                    database.configure_public_reads(app, _FakeEngine(POSTGRES_URL))
                self.assertEqual(create.call_args.kwargs['pool_size'], 2)
                self.assertEqual(create.call_args.kwargs['max_overflow'], 0)

    def test_reader_honors_configured_limit_without_using_orm_pool_values(self):
        app = _FakeApp(self._config(
            PUBLIC_READ_POOL_SIZE=6,
            DB_POOL_SIZE=7,
            DB_MAX_OVERFLOW=9,
        ))
        with mock.patch.object(database, 'create_engine', return_value=object()) as create:
            database.configure_public_reads(app, _FakeEngine(POSTGRES_URL))
        self.assertEqual(create.call_args.kwargs['pool_size'], 6)
        self.assertEqual(create.call_args.kwargs['max_overflow'], 0)

    def test_config_defaults_use_measured_orm_and_read_limits(self):
        with mock.patch.dict(os.environ, {'APP_ENV': 'testing'}, clear=True):
            options = build_engine_options('postgresql+psycopg://testuser@localhost/testdb')
            config = load_config()
        self.assertEqual((options['pool_size'], options['max_overflow']), (4, 1))
        self.assertEqual(config['PUBLIC_READ_POOL_SIZE'], 4)

    def test_config_explicit_pool_size_keeps_legacy_overflow_and_read_defaults(self):
        with mock.patch.dict(os.environ, {
            'APP_ENV': 'testing',
            'DB_POOL_SIZE': '6',
        }, clear=True):
            options = build_engine_options('postgresql+psycopg://testuser@localhost/testdb')
            config = load_config()
        self.assertEqual((options['pool_size'], options['max_overflow']), (6, 2))
        self.assertEqual(config['PUBLIC_READ_POOL_SIZE'], 2)

    def test_config_explicit_overflow_keeps_legacy_pool_and_read_defaults(self):
        with mock.patch.dict(os.environ, {
            'APP_ENV': 'testing',
            'DB_MAX_OVERFLOW': '3',
        }, clear=True):
            options = build_engine_options('postgresql+psycopg://testuser@localhost/testdb')
            config = load_config()
        self.assertEqual((options['pool_size'], options['max_overflow']), (5, 3))
        self.assertEqual(config['PUBLIC_READ_POOL_SIZE'], 2)

    def test_config_explicit_settings_override_legacy_defaults(self):
        with mock.patch.dict(os.environ, {
            'APP_ENV': 'testing',
            'DB_POOL_SIZE': '7',
            'DB_MAX_OVERFLOW': '4',
            'PUBLIC_READ_POOL_SIZE': '6',
        }, clear=True):
            options = build_engine_options('postgresql+psycopg://testuser@localhost/testdb')
            config = load_config()
        self.assertEqual((options['pool_size'], options['max_overflow']), (7, 4))
        self.assertEqual(config['PUBLIC_READ_POOL_SIZE'], 6)

    def test_config_explicit_read_pool_size_does_not_change_orm_defaults(self):
        with mock.patch.dict(os.environ, {
            'APP_ENV': 'testing',
            'PUBLIC_READ_POOL_SIZE': '5',
        }, clear=True):
            options = build_engine_options('postgresql+psycopg://testuser@localhost/testdb')
            config = load_config()
        self.assertEqual((options['pool_size'], options['max_overflow']), (4, 1))
        self.assertEqual(config['PUBLIC_READ_POOL_SIZE'], 5)

    def test_disabled_or_non_postgres_reader_is_not_created(self):
        cases = (
            (_FakeEngine(POSTGRES_URL), self._config(PUBLIC_READ_POOL=False)),
            (_FakeEngine('sqlite://', dialect='sqlite'), self._config(PUBLIC_READ_POOL_SIZE=4)),
        )
        for engine, config in cases:
            with self.subTest(dialect=engine.dialect.name, enabled=config['PUBLIC_READ_POOL']):
                app = _FakeApp(config)
                with mock.patch.object(database, 'create_engine') as create:
                    database.configure_public_reads(app, engine)
                create.assert_not_called()
                self.assertNotIn('public_reads', app.extensions)


if __name__ == '__main__':
    unittest.main()
