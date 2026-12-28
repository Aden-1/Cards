"""Regression coverage for copying public curated collections."""

from unittest.mock import patch
import unittest

from models import CuratedCollection, CuratedCollectionDeck, Deck, User, db
from services import copy_public_collection_to_user, create_deck, create_user
from tests.support import CardsTestCase


class CollectionCopyTests(CardsTestCase):
    def _user(self, username):
        with self.app.app_context():
            return create_user(username, 'password12345').user_id

    def _deck(self, owner_id, name, *, is_public=True):
        with self.app.app_context():
            deck = create_deck(owner_id, name, is_public=is_public)
            return deck.deck_id

    def _collection(self, owner_id, title, deck_ids, *, description='A review plan.',
                    tags='History, Finals', is_public=True):
        with self.app.app_context():
            collection = CuratedCollection(
                owned_by=owner_id, title=title, description=description,
                tags=tags, is_public=is_public,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add_all([
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=deck_id,
                    position=position,
                )
                for position, deck_id in enumerate(deck_ids, start=1)
            ])
            db.session.commit()
            return collection.collection_id, collection.slug

    def test_copy_keeps_metadata_order_and_only_currently_public_active_owner_decks(self):
        owner = self._user('collection-copy-owner')
        copier = self._user('collection-copy-copier')
        inactive_owner = self._user('collection-copy-inactive')
        external_owner = self._user('collection-copy-external')
        public_one = self._deck(owner, 'Public One')
        public_two = self._deck(owner, 'Public Two')
        private = self._deck(owner, 'Private One', is_public=False)
        suspended = self._deck(owner, 'Suspended One')
        inactive_deck = self._deck(inactive_owner, 'Inactive Owner Deck')
        external = self._deck(external_owner, 'External Public')
        with self.app.app_context():
            db.session.get(Deck, suspended).is_suspended = True
            db.session.get(User, inactive_owner).is_active = False
            db.session.commit()
        source_id, source_slug = self._collection(
            owner,
            'Review Plan',
            [external, private, public_one, suspended, inactive_deck, public_two],
        )

        with self.app.app_context():
            copied = copy_public_collection_to_user(source_id, copier)
            self.assertIsNotNone(copied)
            copied_id = copied.collection_id
            self.assertEqual(copied.owned_by, copier)
            self.assertFalse(copied.is_public)
            self.assertEqual(copied.title, 'Review Plan')
            self.assertEqual(copied.description, 'A review plan.')
            self.assertEqual(copied.tags, 'History, Finals')
            self.assertNotEqual(copied.slug, source_slug)
            entries = CuratedCollectionDeck.query.filter_by(
                collection_id=copied_id,
            ).order_by(CuratedCollectionDeck.position).all()
            self.assertEqual(
                [(entry.deck_id, entry.position) for entry in entries],
                [(external, 1), (public_one, 2), (public_two, 3)],
            )
            source = db.session.get(CuratedCollection, source_id)
            self.assertTrue(source.is_public)
            self.assertEqual(
                CuratedCollectionDeck.query.filter_by(collection_id=source_id).count(), 6,
            )
            # Independent copy edits do not touch the source metadata.
            copied.title = 'Independent Copy'
            db.session.commit()
            self.assertEqual(db.session.get(CuratedCollection, source_id).title, 'Review Plan')

    def test_copy_includes_all_public_decks_beyond_first_page(self):
        owner = self._user('collection-copy-pages-owner')
        copier = self._user('collection-copy-pages-copier')
        deck_ids = [self._deck(owner, f'Paged Deck {index:02d}') for index in range(12)]
        source_id, _slug = self._collection(owner, 'Paged Collection', deck_ids)
        with self.app.app_context():
            copied = copy_public_collection_to_user(source_id, copier)
            entries = CuratedCollectionDeck.query.filter_by(
                collection_id=copied.collection_id,
            ).order_by(CuratedCollectionDeck.position).all()
            self.assertEqual([entry.deck_id for entry in entries], deck_ids)
            self.assertEqual([entry.position for entry in entries], list(range(1, 13)))

    def test_copy_rejects_private_or_inactive_source_and_respects_deck_limit(self):
        owner = self._user('collection-copy-guard-owner')
        copier = self._user('collection-copy-guard-copier')
        deck_ids = [self._deck(owner, f'Guard Deck {index}') for index in range(3)]
        private_id, _ = self._collection(
            owner, 'Private Source', deck_ids, is_public=False,
        )
        public_id, _ = self._collection(owner, 'Public Source', deck_ids, is_public=True)
        with self.app.app_context():
            self.assertIsNone(copy_public_collection_to_user(private_id, copier))
            with patch('cards.services.core.MAX_COLLECTION_DECKS', 2):
                with self.assertRaises(ValueError):
                    copy_public_collection_to_user(public_id, copier)
            self.assertEqual(CuratedCollection.query.filter_by(owned_by=copier).count(), 0)
            db.session.get(User, owner).is_active = False
            db.session.commit()
            self.assertIsNone(copy_public_collection_to_user(public_id, copier))

    def test_copy_route_page_actions_and_later_access_recheck(self):
        owner = self._user('collection-copy-route-owner')
        keep = self._deck(owner, 'Still Public Deck')
        changed = self._deck(owner, 'Turns Private Deck')
        suspended = self._deck(owner, 'Turns Suspended Deck')
        inactive_owner = self._user('collection-copy-route-inactive')
        inactive = self._deck(inactive_owner, 'Inactive Owner Deck')
        source_id, source_slug = self._collection(
            owner, 'Route Collection', [keep, changed, suspended, inactive],
        )

        guest = self.app.test_client()
        guest_page = guest.get(f'/collections/{source_slug}').get_data(as_text=True)
        self.assertIn('Log in to copy collection', guest_page)
        self.assertIn('/login?next=', guest_page)
        self.assertNotIn('action="/copy_public_collection"', guest_page)
        with guest.session_transaction() as guest_session:
            guest_session['csrf_token'] = 'guest-copy-token'
        guest_post = guest.post(
            '/copy_public_collection',
            data={'collection_id': source_id},
            headers={'X-CSRFToken': 'guest-copy-token'},
        )
        self.assertEqual(guest_post.status_code, 302)
        self.assertIn('/login', guest_post.headers['Location'])

        copier = self.user_session('collection-copy-route-copier')
        authenticated_page = self.client.get(
            f'/collections/{source_slug}',
        ).get_data(as_text=True)
        self.assertIn('action="/copy_public_collection"', authenticated_page)
        self.assertIn('name="collection_id"', authenticated_page)
        self.assertIn('>Copy collection</button>', authenticated_page)
        self.assertTrue(hasattr(
            self.app.view_functions['copy_public_collection'], '__wrapped__',
        ))
        missing_csrf = self.client.post(
            '/copy_public_collection', data={'collection_id': source_id},
        )
        self.assertEqual(missing_csrf.status_code, 400)
        response = self.client.post(
            '/copy_public_collection',
            data={'collection_id': source_id},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIn('/collections?collection_id=', payload['edit_url'])
        with self.app.app_context():
            copied = CuratedCollection.query.filter_by(owned_by=copier).one()
            copied_id = copied.collection_id
            copied_slug = copied.slug
            self.assertFalse(copied.is_public)
            db.session.get(Deck, changed).is_public = False
            db.session.get(Deck, suspended).is_suspended = True
            db.session.get(User, inactive_owner).is_active = False
            db.session.commit()
        page = self.client.get(f'/collections/{copied_slug}').get_data(as_text=True)
        self.assertIn('Still Public Deck', page)
        self.assertNotIn('Turns Private Deck', page)
        self.assertNotIn('Turns Suspended Deck', page)
        self.assertNotIn('Inactive Owner Deck', page)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(CuratedCollection, copied_id))


if __name__ == '__main__':
    unittest.main()
