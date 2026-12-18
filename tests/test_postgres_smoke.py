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


if __name__ == '__main__':
    unittest.main()
