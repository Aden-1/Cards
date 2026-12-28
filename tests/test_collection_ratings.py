"""Independent public collection star ratings: access, validation and summaries."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Barrier

from sqlalchemy.exc import IntegrityError

from app import create_app
from cards.services.collection_ratings import rate_public_collection
from models import (
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckRating,
    User,
    db,
)
from services import create_user
from tests.support import CardsTestCase


class CollectionRatingTests(CardsTestCase):
    def _make_collection(self, owner_id, title='Public Study Collection', is_public=True):
        with self.app.app_context():
            collection = CuratedCollection(
                owned_by=owner_id, title=title, is_public=is_public,
            )
            db.session.add(collection)
            db.session.commit()
            return collection.collection_id, collection.slug

    def _login(self, user_id):
        with self.app.app_context():
            auth_version = db.session.get(User, user_id).auth_version
        with self.client.session_transaction() as current_session:
            current_session.clear()
            current_session.update({
                'user_id': user_id,
                'auth_version': auth_version,
                'csrf_token': 'contract-csrf-token',
            })

    def _summary_html(self, page):
        match = re.search(
            r'<span class="deck-fact deck-rating-summary">.*?\n\s*</span>',
            page,
            re.S,
        )
        self.assertIsNotNone(match)
        return match.group(0)

    def test_public_page_uses_shared_rating_macro_and_labels(self):
        owner_id = self.user_session('collection-rating-owner')
        collection_id, slug = self._make_collection(owner_id)

        response = self.client.get(f'/collections/{slug}')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('Collection rating', page)
        self.assertIn('Not rated yet', page)
        self.assertIn('action="/collections/rate"', page)
        self.assertIn('data-ajax="rating"', page)
        self.assertIn(
            'aria-label="Rate this collection from 1 to 5 stars"', page,
        )
        self.assertIn('aria-label="Rate this collection 5 out of 5 stars"', page)
        self.assertIn(
            f'name="collection_id" value="{collection_id}"', page,
        )
        self.assertIn('name="csrf_token"', page)
        self.assertEqual(page.count('class="star-rating-button'), 5)

        with self.app.app_context():
            self.assertEqual(CollectionRating.query.count(), 0)

    def test_rate_update_and_ajax_summary_are_one_vote_per_user(self):
        owner_id = self.user_session('collection-rate-owner')
        collection_id, slug = self._make_collection(owner_id)
        first_voter = self.user_session('collection-rate-first')

        first = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '4'},
            headers=self.csrf(),
        )
        self.assertEqual(first.status_code, 302)
        self.assertTrue(first.headers['Location'].endswith(f'/collections/{slug}'))
        with self.app.app_context():
            self.assertEqual(
                db.session.get(CollectionRating, (first_voter, collection_id)).rating, 4,
            )

        updated = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '2'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json(), {'count': 1, 'rating': 2, 'average': 2.0})

        with self.app.app_context():
            second_voter = create_user(
                'collection-rate-second', 'password12345',
            ).user_id
        self._login(second_voter)
        second = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.get_json(), {'count': 2, 'rating': 5, 'average': 3.5})

        final = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '4'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(final.status_code, 200)
        self.assertEqual(final.get_json(), {'count': 2, 'rating': 4, 'average': 3.0})
        with self.app.app_context():
            rows = CollectionRating.query.filter_by(collection_id=collection_id).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual(
                {row.user_id: row.rating for row in rows},
                {first_voter: 2, second_voter: 4},
            )

        self._login(first_voter)
        page = self.client.get(f'/collections/{slug}').get_data(as_text=True)
        summary = self._summary_html(page)
        self.assertIn('3.0 / 5', summary)
        self.assertIn('(2 ratings)', summary)
        self.assertEqual(page.count('class="star-rating-button is-selected"'), 2)
        self.assertRegex(
            page, r'name="rating"\s+value="2"[^>]+aria-pressed="true"',
        )

    def test_invalid_ratings_collections_and_csrf_are_rejected(self):
        owner_id = self.user_session('collection-invalid-owner')
        collection_id, slug = self._make_collection(owner_id)
        v = self.client.post

        for payload in (
            {'collection_id': collection_id, 'rating': '0'},
            {'collection_id': collection_id, 'rating': '6'},
            {'collection_id': collection_id, 'rating': 'abc'},
            {'collection_id': collection_id},
            {'collection_id': 'missing', 'rating': '5'},
            {'collection_id': 99999, 'rating': '5'},
        ):
            with self.subTest(payload=payload):
                response = v(
                    '/collections/rate', data=payload,
                    headers={**self.csrf(), 'Accept': 'application/json'},
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn('error', response.get_json())

        missing_csrf = v(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={'Accept': 'application/json'},
        )
        self.assertEqual(missing_csrf.status_code, 400)
        self.assertIn('CSRF', missing_csrf.get_json()['error'])

        with self.app.app_context():
            self.assertEqual(CollectionRating.query.count(), 0)
            db.session.add(CollectionRating(
                user_id=owner_id, collection_id=collection_id, rating=6,
            ))
            with self.assertRaises(IntegrityError):
                db.session.flush()
            db.session.rollback()
            self.assertIsNotNone(db.session.get(CuratedCollection, collection_id))

    def test_private_collections_are_hidden_and_reject_votes(self):
        owner_id = self.user_session('collection-private-owner')
        collection_id, slug = self._make_collection(
            owner_id, title='Private Study Collection', is_public=False,
        )

        owner_preview = self.client.get(f'/collections/{slug}')
        self.assertEqual(owner_preview.status_code, 200)
        preview_html = owner_preview.get_data(as_text=True)
        self.assertNotIn('Collection rating', preview_html)
        self.assertNotIn('action="/collections/rate"', preview_html)

        guest = self.app.test_client()
        self.assertEqual(guest.get(f'/collections/{slug}').status_code, 404)

        blocked = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(blocked.status_code, 400)
        with self.app.app_context():
            self.assertEqual(CollectionRating.query.count(), 0)

        # A collection made private after viewing must be rechecked on POST.
        with self.app.app_context():
            collection = db.session.get(CuratedCollection, collection_id)
            collection.is_public = True
            db.session.commit()
        allowed = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(allowed.status_code, 200)
        with self.app.app_context():
            collection = db.session.get(CuratedCollection, collection_id)
            collection.is_public = False
            db.session.commit()
        revoked = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '1'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(revoked.status_code, 400)
        # Existing votes also stay out of a private owner preview.
        hidden_page = self.client.get(f'/collections/{slug}')
        self.assertEqual(hidden_page.status_code, 200)
        hidden_html = hidden_page.get_data(as_text=True)
        self.assertNotIn('Collection rating', hidden_html)
        self.assertNotIn('5.0 / 5', hidden_html)

    def test_inactive_owner_hides_collection_and_rejects_votes(self):
        owner_id = self.user_session('collection-inactive-owner')
        collection_id, slug = self._make_collection(owner_id)
        self.user_session('collection-inactive-voter')
        with self.app.app_context():
            db.session.get(User, owner_id).is_active = False
            db.session.commit()

        hidden = self.client.get(f'/collections/{slug}')
        self.assertEqual(hidden.status_code, 404)
        blocked = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(blocked.status_code, 400)
        with self.app.app_context():
            self.assertEqual(CollectionRating.query.count(), 0)

    def test_concurrent_first_votes_leave_one_rating(self):
        with TemporaryDirectory() as directory:
            database_path = Path(directory) / 'collection-ratings.sqlite'
            app = create_app({
                'TESTING': True,
                'APP_ENV': 'testing',
                'SECRET_KEY': 'collection-ratings-test',
                'SQLALCHEMY_DATABASE_URI': f'sqlite:///{database_path.as_posix()}',
                'PUBLIC_REGISTRATION_ENABLED': True,
            })
            with app.app_context():
                db.create_all()
                owner_id = create_user(
                    'collection-concurrent-owner', 'password12345',
                ).user_id
                voter_id = create_user(
                    'collection-concurrent-voter', 'password12345',
                ).user_id
                collection = CuratedCollection(
                    owned_by=owner_id, title='Concurrent Collection', is_public=True,
                )
                db.session.add(collection)
                db.session.commit()
                collection_id = collection.collection_id

            barrier = Barrier(2)

            def rate(rating):
                with app.app_context():
                    barrier.wait(timeout=10)
                    return rate_public_collection(collection_id, voter_id, rating)

            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(rate, rating) for rating in (4, 5)]
                    results = [future.result() for future in futures]
                self.assertTrue(all(results))
                self.assertEqual({result['count'] for result in results}, {1})
                with app.app_context():
                    rows = CollectionRating.query.filter_by(
                        collection_id=collection_id, user_id=voter_id,
                    ).all()
                    self.assertEqual(len(rows), 1)
                    self.assertIn(rows[0].rating, (4, 5))
            finally:
                with app.app_context():
                    db.session.remove()
                    db.engine.dispose()

    def test_guest_sees_login_fallback_and_cannot_rate(self):
        owner_id = self.user_session('collection-guest-owner')
        collection_id, slug = self._make_collection(owner_id)
        guest = self.app.test_client()

        page = guest.get(f'/collections/{slug}')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('Log in to rate', html)
        self.assertIn('class="small-muted deck-rating-login"', html)
        self.assertIn('Collection rating', html)
        self.assertNotIn('action="/collections/rate"', html)
        self.assertEqual(html.count('class="star-rating-button'), 0)

        with guest.session_transaction() as current_session:
            current_session['csrf_token'] = 'guest-csrf-token'
        json_response = guest.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={
                'X-CSRFToken': 'guest-csrf-token',
                'Accept': 'application/json',
            },
        )
        self.assertEqual(json_response.status_code, 401)
        self.assertEqual(json_response.get_json(), {'error': 'Login required'})

        form_response = guest.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '5'},
            headers={'X-CSRFToken': 'guest-csrf-token'},
        )
        self.assertEqual(form_response.status_code, 302)
        self.assertIn('/login', form_response.headers['Location'])
        with self.app.app_context():
            self.assertEqual(CollectionRating.query.count(), 0)

    def test_collection_ratings_are_independent_of_deck_ratings(self):
        owner_id = self.user_session('collection-independent-owner')
        collection_id, slug = self._make_collection(owner_id)
        with self.app.app_context():
            deck = Deck(
                owned_by=owner_id, description='Rated Public Deck', is_public=True,
            )
            db.session.add(deck)
            db.session.flush()
            db.session.add_all([
                DeckRating(user_id=owner_id, deck_id=deck.deck_id, rating=5),
                CuratedCollectionDeck(
                    collection_id=collection_id, deck_id=deck.deck_id, position=1,
                ),
            ])
            db.session.commit()

        guest_page = self.app.test_client().get(f'/collections/{slug}')
        self.assertEqual(guest_page.status_code, 200)
        summary = self._summary_html(guest_page.get_data(as_text=True))
        self.assertIn('Collection rating', summary)
        self.assertIn('Not rated yet', summary)
        self.assertNotIn('5.0 / 5', summary)

        rated = self.client.post(
            '/collections/rate',
            data={'collection_id': collection_id, 'rating': '1'},
            headers={**self.csrf(), 'Accept': 'application/json'},
        )
        self.assertEqual(rated.status_code, 200)
        self.assertEqual(rated.get_json(), {'count': 1, 'rating': 1, 'average': 1.0})
        page = self.client.get(f'/collections/{slug}').get_data(as_text=True)
        summary = self._summary_html(page)
        self.assertIn('1.0 / 5', summary)
        self.assertIn('(1 rating)', summary)

    def test_collection_rating_rows_follow_user_and_collection_deletion(self):
        owner_id = self.user_session('collection-cascade-owner')
        collection_id, _ = self._make_collection(owner_id)
        with self.app.app_context():
            voter_id = create_user(
                'collection-cascade-voter', 'password12345',
            ).user_id
            db.session.add(CollectionRating(
                user_id=voter_id, collection_id=collection_id, rating=3,
            ))
            db.session.commit()
            db.session.delete(db.session.get(CuratedCollection, collection_id))
            db.session.commit()
            self.assertIsNone(db.session.get(CollectionRating, (voter_id, collection_id)))

        second_id, _ = self._make_collection(owner_id, title='Second Cascade Collection')
        with self.app.app_context():
            db.session.add(CollectionRating(
                user_id=voter_id, collection_id=second_id, rating=4,
            ))
            db.session.commit()
            db.session.delete(db.session.get(User, voter_id))
            db.session.commit()
            self.assertIsNone(db.session.get(CollectionRating, (voter_id, second_id)))
