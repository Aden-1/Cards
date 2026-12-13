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

    def test_account_totals_and_access_checks(self):
        from cards.models import Deck
        from cards.services.statistics import game_statistics

        with self.app.app_context():
            db.session.get(Deck, self.deck).sortable = True
            db.session.commit()
        path = f'/cards/{self.first}/practice'
        for mode in ('speed', 'typed', 'choice', 'truefalse', 'reverse', 'flip'):
            for correct in (True, False):
                response = self.client.post(path, json=dict(mode=mode, correct=correct), headers=self.csrf())
                self.assertEqual(response.status_code, 204)
        invalid = dict(mode='exam', correct=True)
        self.assertEqual(self.client.post(path, json=invalid, headers=self.csrf()).status_code, 400)
        # The active list keeps its navigation separate from the collapsed picker.
        page = self.client.get('/decks/ocean/reorder').data
        self.assertIn(b'id="orderRow"', page)
        self.assertIn(b'id="showOrderAnswers"', page)
        self.assertIn(b'aria-label="Card order"', page)
        order = dict(deck_id=self.deck, ordered_card_ids=[self.first, self.second])
        self.assertEqual(self.client.post('/check_reorder', json=order, headers=self.csrf()).status_code, 200)
        with self.app.app_context():
            record_mastery_rating(self.uid, self.deck, self.first, 'understood', practice_mode='exam')
            rows = game_statistics(self.uid)
            self.assertIn(('Typed answers', 2, 1), rows)
            self.assertIn(('Flashcard reveals', 2, None), rows)
            self.assertIn(('Reorder rounds', 1, 1), rows)
            self.assertIn(('Exam practice', 1, 1), rows)
            db.session.get(Deck, self.deck).is_public = False
            db.session.commit()
        self.assertIn(b'1 (50%)', self.client.get('/statistics').data)
        self.user_session('another')
        self.assertNotIn(b'1 (50%)', self.client.get('/statistics').data)
        response = self.client.post(path, json=dict(mode='typed', correct=True), headers=self.csrf())
        self.assertEqual(response.status_code, 404)
