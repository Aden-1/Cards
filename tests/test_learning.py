"""Practice recommendations use only the current learner's history."""
from datetime import datetime, timedelta, timezone

from cards.models import CardMasteryProgress, MatchPairProgress, db
from services import add_card, create_deck, get_mastery_snapshot, record_mastery_rating
from tests.support import CardsTestCase


class LearningTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.uid = self.user_session('learner')
        with self.app.app_context():
            self.deck = create_deck(self.uid, 'Ocean', is_public=True).deck_id
            self.first = add_card(self.deck, 'First', ['Blue']).card_id
            second = add_card(self.deck, 'Second', ['Green'])
            self.second = second.card_id
            self.answer = second.answers[0].answer_id

    def test_match_mistakes_and_due_cards_change_priority(self):
        with self.app.app_context():
            db.session.add(MatchPairProgress(user_id=self.uid, answer_id=self.answer, incorrect_count=2))
            db.session.commit()
            snapshot = get_mastery_snapshot(self.uid, self.deck)
            self.assertEqual(snapshot['current_card']['card_id'], self.second)
            record_mastery_rating(self.uid, self.deck, self.first, 'understood')
            self.assertEqual(len(get_mastery_snapshot(self.uid, self.deck)['queue']), 1)
            # A previously mastered card becomes eligible again when its interval ends.
            CardMasteryProgress.query.one().next_review_at = datetime.now(timezone.utc) - timedelta(days=1)
            db.session.commit()
            snapshot = get_mastery_snapshot(self.uid, self.deck)
            self.assertEqual(snapshot['current_card']['card_id'], self.first)
            self.assertEqual(snapshot['stats']['remaining'], 2)
        self.assertIn(b'Due for review', self.client.get('/decks/ocean/master').data)
