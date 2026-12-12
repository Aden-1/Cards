"""Regression checks for study tools on shared decks."""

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

    def test_anki_metadata_and_mapped_columns(self):
        from services import parse_import_file
        parsed, _ = parse_import_file(b'#separator:tab\n#html:false\nMars\tRed planet', 1, 0)
        self.assertEqual(parsed['cards'], [{'question': 'Red planet', 'answers': ['Mars']}])
