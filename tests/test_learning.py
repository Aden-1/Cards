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

    def test_exam_deadline_coverage_privacy_and_removal(self):
        data = dict(deck_id=self.deck, exam_date='2000-01-01')
        self.assertEqual(self.client.post('/master/exam', data=data, headers=self.csrf()).status_code, 400)
        data['exam_date'] = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
        page = self.client.post('/master/exam', data=data, headers=self.csrf(), follow_redirects=True)
        self.assertIn(b'Review 1 more', page.data)
        rating = dict(deck_id=self.deck, card_id=self.first, rating='understood', strategy='exam')
        page = self.client.post('/master/rate', data=rating, headers=self.csrf(), follow_redirects=True)
        self.assertIn(b'Daily target reached', page.data)
        self.assertIn(data['exam_date'].encode(), self.client.get('/dashboard').data)
        mock = dict(quiz_source=f'deck:{self.deck}', time_limit_seconds=600, question_count=2)
        quiz = self.client.post('/quiz/start', data=mock, headers=self.csrf(), follow_redirects=True)
        self.assertIn(b'quizTimer', quiz.data)
        other = self.user_session('classmate')
        self.assertNotIn(b'Daily target reached', self.client.get('/decks/ocean/master?strategy=exam').data)
        self.assertNotEqual(other, self.uid)
        self.client.post('/master/exam', data=data, headers=self.csrf())
        data['action'] = 'remove'
        self.client.post('/master/exam', data=data, headers=self.csrf())
        from cards.models import ExamPlan
        with self.app.app_context():
            self.assertEqual(ExamPlan.query.one().user_id, self.uid)
