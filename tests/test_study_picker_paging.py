"""Regression coverage for bounded, paged and searchable Study dropdown decks."""

from unittest import mock

from sqlalchemy import event

from cards import routes
from models import DeckCollaborator, db
from services import add_card, create_deck, create_user
from tests.support import CardsTestCase


class StudyPickerPagingTests(CardsTestCase):
    def _decks(self, user_id, count, prefix='Picker Deck'):
        with self.app.app_context():
            decks = [
                create_deck(user_id, f'{prefix} {index:02d}', is_public=False)
                for index in range(count)
            ]
            return [(deck.deck_id, deck.slug, deck.description) for deck in decks]

    def test_initial_dropdown_is_bounded_with_counts_and_fallback_links(self):
        uid = self.user_session('study_picker_initial')
        decks = self._decks(uid, 23)
        with self.app.app_context():
            add_card(decks[0][0], 'First question', ['Answer'])
            add_card(decks[0][0], 'Second question', ['Answer'])
            add_card(decks[1][0], 'Only question', ['Answer'])

        page = self.client.get('/view').get_data(as_text=True)
        self.assertEqual(page.count('name="deck"'), 20)
        self.assertIn('Picker Deck 00', page)
        self.assertIn('Picker Deck 19', page)
        self.assertNotIn('Picker Deck 20', page)
        self.assertIn('data-study-picker-next-page="2"', page)
        self.assertIn('(2 cards)', page)
        self.assertIn('(1 card)', page)
        # Keep the native single-deck fallback and a link to every deck.
        self.assertIn('id="deck_id"', page)
        self.assertIn('name="deck_id"', page)
        self.assertIn('href="/view?browse=decks"', page)

        # No-JavaScript users can page through the visual library for older decks.
        browse = self.client.get(
            '/view?browse=decks&page=3',
        ).get_data(as_text=True)
        for _deck_id, _slug, description in decks[20:]:
            self.assertIn(description, browse)

    def test_dropdown_endpoint_pages_searches_and_scopes_private_results(self):
        uid = self.user_session('study_picker_endpoint')
        owned = self._decks(uid, 45)
        with self.app.app_context():
            owner = create_user('picker_shared_owner', 'password12345')
            shared = create_deck(owner.user_id, 'Shared Collab Deck', is_public=False)
            db.session.add(DeckCollaborator(deck_id=shared.deck_id, user_id=uid))
            create_deck(owner.user_id, 'Hidden Foreign Deck', is_public=False)
            create_deck(owner.user_id, 'Shared Foreign Public', is_public=True)
            add_card(owned[0][0], 'First question', ['Answer'])
            add_card(owned[0][0], 'Second question', ['Answer'])
            add_card(owned[20][0], 'Third question', ['Answer'])
            add_card(shared.deck_id, 'Shared question', ['Answer'])
            db.session.commit()
            shared_description = shared.description
            shared_deck_id = shared.deck_id

        guest = self.app.test_client()
        unauthenticated = guest.get(
            '/study/decks', headers={'Accept': 'application/json'},
        )
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertIn('no-store', unauthenticated.headers.get('Cache-Control', ''))
        self.assertIn('private', unauthenticated.headers.get('Cache-Control', ''))
        self.assertEqual(guest.get('/study/decks').status_code, 302)

        first_response = self.client.get('/study/decks')
        self.assertEqual(first_response.status_code, 200)
        cache_control = first_response.headers.get('Cache-Control', '')
        self.assertIn('no-store', cache_control)
        self.assertIn('private', cache_control)
        first = first_response.get_json()
        self.assertEqual(first['page'], 1)
        self.assertEqual(first['per_page'], 20)
        self.assertTrue(first['has_next'])
        self.assertEqual(first['next_page'], 2)
        self.assertEqual(len(first['decks']), 20)
        self.assertEqual(first['decks'][0]['deck_id'], owned[0][0])
        self.assertEqual(first['decks'][0]['card_count'], 2)
        self.assertEqual(first['decks'][0]['study_url'], f'/decks/{owned[0][1]}/study')
        titles = [item['description'] for item in first['decks']]
        self.assertNotIn(shared_description, titles)
        self.assertNotIn('Shared Foreign Public', titles)
        self.assertNotIn('Hidden Foreign Deck', titles)

        second = self.client.get('/study/decks?page=2&page_size=100').get_json()
        self.assertEqual(second['per_page'], 20)
        self.assertEqual(len(second['decks']), 20)
        self.assertEqual(second['decks'][0]['deck_id'], owned[20][0])
        self.assertEqual(second['decks'][0]['card_count'], 1)
        self.assertTrue(second['has_next'])
        self.assertEqual(second['next_page'], 3)

        third = self.client.get('/study/decks?page=3').get_json()
        self.assertEqual(len(third['decks']), 6)
        self.assertEqual(third['decks'][-1]['description'], 'Shared Collab Deck')
        self.assertEqual(third['decks'][-1]['deck_id'], shared_deck_id)
        self.assertEqual(third['decks'][-1]['card_count'], 1)
        self.assertFalse(third['has_next'])
        self.assertIsNone(third['next_page'])

        searched = self.client.get('/study/decks?q=%20%20SHARED%20%20').get_json()
        self.assertEqual(
            [item['description'] for item in searched['decks']],
            [shared_description],
        )
        self.assertEqual(searched['query'], 'SHARED')
        self.assertFalse(searched['has_next'])
        foreign = self.client.get('/study/decks?q=foreign').get_json()
        self.assertEqual(foreign['decks'], [])

        with self.app.app_context():
            create_deck(uid, 'Literal % Match', is_public=False)
            create_deck(uid, 'Literal Match Plain', is_public=False)
            db.session.commit()
        literal = self.client.get('/study/decks?q=%25').get_json()
        self.assertEqual(
            [item['description'] for item in literal['decks']],
            ['Literal % Match'],
        )

    def test_picker_helper_counts_only_returned_page_ids(self):
        uid = self.user_session('study_picker_counts')
        decks = self._decks(uid, 25)
        with self.app.app_context():
            statements = []

            def capture(_conn, _cursor, sql, params, _context, _executemany):
                if sql.lstrip().upper().startswith('SELECT'):
                    statements.append((sql, params))

            event.listen(db.engine, 'before_cursor_execute', capture)
            try:
                page = routes._study_picker_page(uid)
            finally:
                event.remove(db.engine, 'before_cursor_execute', capture)

        self.assertEqual(len(page['items']), 20)
        self.assertEqual(len(statements), 1)
        sql = statements[0][0].lower()
        self.assertIn('from deck', sql)
        self.assertIn('from card', sql)
        self.assertIn('limit', sql)
        self.assertEqual(
            {item['deck_id'] for item in page['items']},
            {deck[0] for deck in decks[:20]},
        )

    def test_picker_page_excludes_suspended_owned_and_collaborator_decks(self):
        uid = self.user_session('study_picker_suspended')
        with self.app.app_context():
            owner = create_user('study_picker_suspended_owner', 'password12345')
            create_deck(uid, 'Visible Owned Deck', is_public=False)
            suspended_owned = create_deck(uid, 'Suspended Owned Deck', is_public=False)
            visible_shared = create_deck(
                owner.user_id, 'Visible Shared Deck', is_public=False,
            )
            suspended_shared = create_deck(
                owner.user_id, 'Suspended Shared Deck', is_public=False,
            )
            suspended_owned.is_suspended = True
            suspended_shared.is_suspended = True
            db.session.add_all([
                DeckCollaborator(deck_id=visible_shared.deck_id, user_id=uid),
                DeckCollaborator(deck_id=suspended_shared.deck_id, user_id=uid),
            ])
            db.session.commit()

        response = self.client.get('/study/decks')
        self.assertEqual(response.status_code, 200)
        descriptions = [
            item['description'] for item in response.get_json()['decks']
        ]
        self.assertEqual(descriptions, ['Visible Owned Deck', 'Visible Shared Deck'])

    def test_direct_practice_redirects_do_not_load_picker_options(self):
        uid = self.user_session('study_picker_redirect')
        decks = self._decks(uid, 2)
        deck_id, slug, _description = decks[0]

        with mock.patch.object(routes, '_study_picker_page') as picker:
            response = self.client.get(f'/view?deck_id={deck_id}')
            self.assertEqual(response.status_code, 301)
            self.assertEqual(response.headers['Location'], f'/decks/{slug}/study')
            picker.assert_not_called()

        with mock.patch.object(routes, '_study_picker_page') as picker:
            page = self.client.get(f'/decks/{slug}/study')
            self.assertEqual(page.status_code, 200)
            self.assertNotIn(b'data-study-dropdown-form', page.data)
            picker.assert_not_called()
