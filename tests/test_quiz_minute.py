"""A one-minute timed quiz attempt starts and expires at the server deadline."""

from datetime import datetime, timedelta
from unittest.mock import patch

from models import QuizAttempt, db
from services import (
    add_card,
    create_deck,
    get_quiz_attempt_state,
    save_quiz_answers,
    score_quiz_attempt,
)
from tests.support import CardsTestCase

T0 = datetime(2030, 9, 17, 12, 0, 0)


class QuizMinuteTests(CardsTestCase):
    def test_one_minute_attempt_starts_and_expires(self):
        user_id = self.user_session('quiz_minute_owner')
        with self.app.app_context():
            deck = create_deck(user_id, 'One minute deck', is_public=True)
            card = add_card(deck.deck_id, 'Capital of France?', ['Paris'])
            deck_id, card_id = deck.deck_id, card.card_id

        # Start through the real route so the one-minute server contract is covered.
        with patch('cards.services.core._quiz_now', return_value=T0):
            started = self.client.post('/quiz/start', data={
                'quiz_source': f'deck:{deck_id}', 'time_limit_seconds': '60',
            }, headers=self.csrf())
        self.assertEqual(started.status_code, 200)
        self.assertIn('Time remaining: 1:00', started.get_data(as_text=True))

        with self.client.session_transaction() as state:
            token = state['quiz_attempt_tokens'][-1]
            session_id = state['quiz_session_id']
        with self.app.app_context():
            attempt = db.session.get(QuizAttempt, token)
            self.assertEqual(attempt.time_limit_seconds, 60)
            self.assertEqual(attempt.deadline_at, T0 + timedelta(seconds=60))

        # Saving just before the deadline works; the same save at the deadline expires.
        # The solo-card deck is scored as typed recall, still using one-element lists
        # of answer strings keyed by the stringified card id.
        with self.app.app_context():
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=59)):
                saved = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Paris']})
            self.assertTrue(saved['saved'])

            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=60)):
                expired = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Rome']})
                result = score_quiz_attempt(token, user_id, session_id, {str(card_id): ['Rome']})
            self.assertTrue(expired['expired'])
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['score'], 1)
            self.assertEqual(result['scored_answers'], {str(card_id): ['Paris']})

    def test_two_hour_attempt_starts_and_expires_at_its_deadline(self):
        user_id = self.user_session('quiz_two_hour_owner')
        with self.app.app_context():
            deck = create_deck(user_id, 'Two hour deck', is_public=True)
            card = add_card(deck.deck_id, 'Capital of Japan?', ['Tokyo'])
            deck_id, card_id = deck.deck_id, card.card_id

        with patch('cards.services.core._quiz_now', return_value=T0):
            started = self.client.post('/quiz/start', data={
                'quiz_source': f'deck:{deck_id}', 'time_limit_seconds': '7200',
            }, headers=self.csrf())
        self.assertEqual(started.status_code, 200)
        self.assertIn('Time remaining: 120:00', started.get_data(as_text=True))

        with self.client.session_transaction() as state:
            token = state['quiz_attempt_tokens'][-1]
            session_id = state['quiz_session_id']
        with self.app.app_context():
            attempt = db.session.get(QuizAttempt, token)
            self.assertEqual(attempt.time_limit_seconds, 7200)
            self.assertEqual(attempt.deadline_at, T0 + timedelta(seconds=7200))

        with self.app.app_context():
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=7199)):
                saved = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Tokyo']})
            self.assertTrue(saved['saved'])

            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=7200)):
                expired = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Osaka']})
                result = score_quiz_attempt(token, user_id, session_id, {str(card_id): ['Osaka']})
            self.assertTrue(expired['expired'])
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['score'], 1)
            self.assertEqual(result['scored_answers'], {str(card_id): ['Tokyo']})

    def test_timed_out_submission_after_max_deadline_keeps_saved_answers(self):
        user_id = self.user_session('quiz_post_deadline_owner')
        with self.app.app_context():
            deck = create_deck(user_id, 'Post deadline deck', is_public=True)
            card = add_card(deck.deck_id, 'Capital of Italy?', ['Rome'])
            deck_id, card_id = deck.deck_id, card.card_id

        with patch('cards.services.core._quiz_now', return_value=T0):
            started = self.client.post('/quiz/start', data={
                'quiz_source': f'deck:{deck_id}', 'time_limit_seconds': '7200',
            }, headers=self.csrf())
        self.assertEqual(started.status_code, 200)
        with self.client.session_transaction() as state:
            token = state['quiz_attempt_tokens'][-1]
            session_id = state['quiz_session_id']

        with self.app.app_context():
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=7199)):
                saved = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Rome']})
            self.assertTrue(saved['saved'])

            # A timeout submission just after the 7200-second deadline must still see the draft.
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=7205)):
                attempt_state = get_quiz_attempt_state(token, user_id, session_id)
                self.assertIsNotNone(attempt_state)
                self.assertEqual(attempt_state['saved_answers'], {str(card_id): ['Rome']})
                self.assertIsNone(attempt_state['result'])
                self.assertIsNotNone(db.session.get(QuizAttempt, token))
                expired = save_quiz_answers(token, user_id, session_id, {str(card_id): ['Milan']})
                result = score_quiz_attempt(token, user_id, session_id, {str(card_id): ['Milan']})
                final_state = get_quiz_attempt_state(token, user_id, session_id)
            self.assertTrue(expired['expired'])
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['score'], 1)
            self.assertEqual(result['scored_answers'], {str(card_id): ['Rome']})
            self.assertTrue(final_state['result']['timed_out'])
