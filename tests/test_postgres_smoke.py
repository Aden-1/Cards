import os
import uuid
import unittest


os.environ.setdefault('APP_ENV', 'testing')
os.environ.setdefault('SECRET_KEY', 'test-only-secret-key')
os.environ.setdefault('DATABASE_URL', 'sqlite://')

import app as cards_app
from models import db


class PostgresSmokeTests(unittest.TestCase):
    def setUp(self):
        # Never use the website's database settings as permission to run a write test.
        test_url = os.environ.get('TEST_POSTGRES_URL')
        if not test_url:
            self.skipTest('Set TEST_POSTGRES_URL to run the PostgreSQL smoke test.')
        application = cards_app.create_app({
            'TESTING': True, 'SQLALCHEMY_DATABASE_URI': test_url, 'REGISTER_ROUTES': False,
        })
        self.enterContext(application.app_context())
        engine = db.engine
        self.assertEqual(engine.dialect.name, 'postgresql')
        self.addCleanup(engine.dispose)

        # Bind the test session to an outer transaction so even service-level
        # commits are rolled back on cleanup. Leave the migrated tables intact.
        connection = self.enterContext(engine.connect())
        transaction = connection.begin()
        self.addCleanup(transaction.rollback)
        db.engines[None] = connection
        self.addCleanup(db.session.remove)

    def test_can_create_public_deck_and_search_it(self):
        suffix = uuid.uuid4().hex[:10]
        user = cards_app.create_user(f'smoke_{suffix}', 'password12345')
        deck = cards_app.create_deck(
            user.user_id,
            f'Postgres Search Deck {suffix}',
            is_public=True,
            tags='postgres,smoke',
        )

        # Exercise PostgreSQL's grouped preview and tag queries on real rows.
        deck.is_featured = True
        db.session.commit()
        home = cards_app.get_homepage_public_data(user_id=user.user_id)
        self.assertTrue(home['featured_decks'])
        self.assertTrue(home['featured_tags'])
        self.assertTrue(cards_app.get_homepage_public_data()['deck_preview_state'])

        cards_app._rebuild_content_fts_index()
        # A fallback would mask PostgreSQL-specific query errors.
        from unittest.mock import patch
        with patch('cards.services.core._fallback_search_public_content', side_effect=AssertionError):
            results = cards_app.search_public_content(suffix, user_id=user.user_id)

        self.assertEqual([item['deck_id'] for item in results['decks']], [deck.deck_id])


class PublicReadTests(unittest.TestCase):
    def setUp(self):
        # Run only on an explicitly supplied disposable PostgreSQL database.
        url = os.environ.get('TEST_POSTGRES_URL')
        if not url:
            self.skipTest('Set TEST_POSTGRES_URL for PostgreSQL read tests.')
        app = cards_app.create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': url,
                                    'PUBLIC_READ_POOL': True})
        self.enterContext(app.app_context())
        self.app = app
        self.reader = app.extensions['public_reads']
        self.addCleanup(self.reader.dispose)
        self.addCleanup(db.engine.dispose)
        self.addCleanup(db.session.remove)

    def test_web_warmup_returns_a_read_only_connection_to_the_pool(self):
        from unittest.mock import patch
        from cards.database import warm_public_reader

        # Production-only warmup must not hold a checkout or start a session.
        with patch.dict(self.app.config, IS_PRODUCTION=True):
            warm_public_reader(self.app)
        self.assertEqual(self.reader.pool.checkedout(), 0)
        self.assertEqual(self.reader.pool.checkedin(), 1)
        self.assertFalse(db.session().in_transaction())

    def test_concurrent_guests_get_independent_responses(self):
        from concurrent.futures import ThreadPoolExecutor

        # Separate clients and CSP nonces catch accidental sharing of rendered HTML.
        self.app.config['HOMEPAGE_CACHE_SECONDS'] = 300

        def visit(_):
            response = self.app.test_client().get('/')
            self.assertEqual(response.status_code, 200)
            return response.headers['Content-Security-Policy']

        with ThreadPoolExecutor(max_workers=4) as pool:
            headers = list(pool.map(visit, range(4)))
        self.assertEqual(len(set(headers)), 4)
        self.assertEqual(self.reader.pool.checkedout(), 0)

    def test_stale_connection_recovers_and_invalid_sql_is_not_replayed(self):
        from cards.database import public_rows
        from sqlalchemy import event
        from sqlalchemy.exc import DBAPIError

        # Close only the disposable test reader's idle socket.
        with self.reader.connect() as connection:
            driver = connection.connection.driver_connection
        driver.close()
        self.assertEqual(public_rows(db.select(42))[0][0], 42)

        statements = []
        event.listen(self.reader, 'before_cursor_execute', lambda *args: statements.append(args[2]))
        with self.assertRaises(DBAPIError):
            public_rows(db.select(db.func.cards_missing_function()))
        self.assertEqual(len(statements), 1)
        self.assertEqual(public_rows(db.select(1))[0][0], 1)

    def test_autocommit_is_read_only_and_does_not_escape_into_an_orm_transaction(self):
        from cards.database import public_rows
        from sqlalchemy import text

        with self.reader.connect() as connection:
            self.assertTrue(connection.connection.driver_connection.autocommit)
            self.assertEqual(connection.exec_driver_sql('SHOW transaction_read_only').scalar(), 'on')
        self.assertEqual(public_rows(db.select(1))[0][0], 1)
        self.assertFalse(db.session().in_transaction())
        with self.assertRaises(ValueError):
            public_rows(db.delete(cards_app.Deck))

        # An existing transaction must keep its own connection and isolation.
        pid = db.session.execute(text('SELECT pg_backend_pid()')).scalar()
        self.assertEqual(public_rows(db.select(db.func.pg_backend_pid()))[0][0], pid)
        self.assertFalse(db.session.connection().connection.driver_connection.autocommit)


if __name__ == '__main__':
    unittest.main()
