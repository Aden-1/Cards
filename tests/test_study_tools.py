"""Regression checks for study tools on shared decks."""

from urllib.parse import quote, urlsplit

from cards.models import CardStar, Deck, db
from services import create_deck, add_card
from tests.support import CardsTestCase


class StudyToolsTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.user_session('creator')
        with self.app.app_context():
            deck = create_deck(self.owner, 'Ocean', is_public=True)
            self.deck_id = deck.deck_id
            self.card_id = add_card(deck.deck_id, 'First prompt', ['Blue', 'Azure']).card_id
            add_card(deck.deck_id, 'Second prompt', ['Green'])
        self.path = '/decks/ocean/study'

    def star(self, value=True):
        return self.client.post(f'/cards/{self.card_id}/star', json={'starred': value}, headers=self.csrf())

    def test_stars_are_private_and_recheck_access(self):
        self.assertEqual(self.star().status_code, 200)
        self.assertEqual(self.star().status_code, 200)
        self.assertIn(b'"starred": true', self.client.get(self.path).data)
        self.user_session('visitor')
        self.assertNotIn(b'"starred": true', self.client.get(self.path).data)
        self.assertEqual(self.star().status_code, 200)
        self.assertEqual(self.star(False).status_code, 200)
        with self.app.app_context():
            self.assertEqual(CardStar.query.one().user_id, self.owner)
            db.session.get(Deck, self.deck_id).is_public = False
            db.session.commit()
        self.assertEqual(self.star().status_code, 404)

    def test_pasted_import_preview_deduplicates_and_handles_headers(self):
        data = {'description': 'Planet facts', 'skip_header': 'on',
                'import_text': 'Term\tDefinition\nMars\tRed\nMars\tRed\nMars\tRocky\ninvalid'}
        response = self.client.post('/import_deck/preview', data=data, headers=self.csrf())
        self.assertIn(b'1 duplicate rows removed', response.data)
        self.assertIn(b'1 invalid rows skipped', response.data)
        self.assertIn(b'Mars,Red\nMars,Rocky', response.data)
        with self.app.app_context():
            self.assertEqual(Deck.query.count(), 1)

    def test_plain_text_export_and_delimiter_preview(self):
        from services import parse_import_file
        response = self.client.get(f'/decks/{self.deck_id}/download.txt')
        self.assertEqual(response.mimetype, 'text/plain')
        self.assertIn('.txt', response.headers['Content-Disposition'])
        # A tab-delimited text backup preserves alternative answers.
        restored, _ = parse_import_file(response.data)
        self.assertCountEqual(restored['cards'][0]['answers'], ['Blue', 'Azure'])
        preview, _ = parse_import_file(b'Q|A\nA|One, two\nMissing|', skip_header=True, separator='pipe')
        self.assertEqual(preview['invalid_rows'], [3])
        self.assertEqual(preview['cards'][0]['answers'], ['One, two'])
        with self.assertRaises(ValueError):
            parse_import_file(b'bad,field\x00')
        with self.assertRaises(ValueError):
            parse_import_file(b'Q,"missing quote')

    def test_anki_metadata_and_mapped_columns(self):
        from services import parse_import_file
        parsed, _ = parse_import_file(b'#separator:tab\n#html:false\nMars\tRed planet', 1, 0)
        self.assertEqual(parsed['cards'], [{'question': 'Red planet', 'answers': ['Mars']}])

    def test_combined_study_respects_selection_and_current_access(self):
        with self.app.app_context():
            deck = create_deck(self.owner, 'Cities', is_public=True)
            add_card(deck.deck_id, 'Capital', ['Paris'])
        view_page = self.client.get('/view').data
        self.assertIn(b'data-study-dropdown-form', view_page)
        self.assertNotIn(b'Study multiple decks here or in the visual library', view_page)
        path = '/study/together?deck=cities&deck=ocean&deck=ocean'
        guest = self.app.test_client()
        page = guest.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'2 decks', page.data)
        self.assertIn(b'"source": "Cities"', page.data)
        self.assertLess(page.data.index(b'Capital'), page.data.index(b'First prompt'))
        self.assertNotIn(b'id="starCard"', page.data)
        self.assertIn(b'noindex', page.data)
        with self.app.app_context():
            db.session.get(Deck, self.deck_id).is_public = False
            db.session.commit()
        self.assertEqual(guest.get(path).status_code, 404)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.client.get('/study/together?deck=ocean&deck=ocean').status_code, 302)

    def test_single_study_together_redirects_after_access_check(self):
        guest = self.app.test_client()
        for query in ('deck=ocean', 'deck=ocean&deck=ocean'):
            response = guest.get(f'/study/together?{query}')
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers['Location'], '/decks/ocean/study')
        page = guest.get('/study/together?deck=ocean', follow_redirects=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'First prompt', page.data)

        with self.app.app_context():
            db.session.get(Deck, self.deck_id).is_public = False
            db.session.commit()
        self.assertEqual(guest.get('/study/together?deck=ocean').status_code, 404)
        owner_response = self.client.get('/study/together?deck=ocean')
        self.assertEqual(owner_response.status_code, 302)
        self.assertEqual(owner_response.headers['Location'], '/decks/ocean/study')
        with self.app.app_context():
            db.session.get(Deck, self.deck_id).is_suspended = True
            db.session.commit()
        self.assertEqual(self.client.get('/study/together?deck=ocean').status_code, 404)

    def test_study_together_keeps_empty_and_twenty_deck_limits(self):
        guest = self.app.test_client()
        over_limit = '&'.join(f'deck=extra-{index}' for index in range(21))
        for query in ('', '?deck=', f'?{over_limit}'):
            response = guest.get('/study/together' + query)
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.headers['Location'].startswith('/view?'))
            self.assertIn('level=error', response.headers['Location'])

    def test_single_study_redirect_uses_encoded_database_slug(self):
        with self.app.app_context():
            deck = db.session.get(Deck, self.deck_id)
            deck.slug = 'ocean?study'
            deck.is_public = True
            db.session.commit()
        response = self.client.get('/study/together?deck=' + quote('ocean?study', safe=''))
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response.headers['Location'])
        self.assertEqual(location.path, '/decks/' + quote('ocean?study', safe='') + '/study')
        self.assertEqual(location.query, '')
        self.assertEqual(location.fragment, '')
        self.assertEqual(self.client.get(response.headers['Location']).status_code, 200)
