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
