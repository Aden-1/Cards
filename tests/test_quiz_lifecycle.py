"""Timed answer capture, single finalization, and result recovery."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, local
from unittest.mock import patch

from sqlalchemy import event

from app import create_app
from models import QuizAttempt, QuizResult, db
from services import (
    add_card, create_deck, create_quiz_attempt, create_user,
    get_quiz_attempt_state, save_quiz_answers, score_quiz_attempt,
)
from tests.support import CardsTestCase


QUESTIONS = [{
    'id': 1, 'question': 'Capital?', 'answer_mode': 'choice',
    'options': [{'text': 'Paris', 'is_correct': True}, {'text': 'Rome', 'is_correct': False}],
}]
T0 = datetime(2030, 9, 17, 12, 0, 0)


class QuizLifecycleTests(CardsTestCase):
    def _attempt(self, *, timed=True, user_id=None, session_id='owner-session'):
        with patch('cards.services.core._quiz_now', return_value=T0):
            token, _, _ = create_quiz_attempt(
                user_id, session_id, QUESTIONS,
                time_limit_seconds=300 if timed else None,
                source_type='deck' if user_id else None,
                source_id=1 if user_id else None,
                source_title='Lifecycle deck' if user_id else None,
            )
        return token

    def test_saved_predeadline_answer_survives_delayed_automatic_finalization(self):
        with self.app.app_context():
            token = self._attempt()
            attempt = db.session.get(QuizAttempt, token)
            self.assertEqual(attempt.deadline_at, T0 + timedelta(seconds=300))
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=299)):
                self.assertTrue(save_quiz_answers(token, None, 'owner-session', {'1': ['Paris']})['saved'])
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=301)):
                late_edit = save_quiz_answers(token, None, 'owner-session', {'1': ['Rome']})
                self.assertTrue(late_edit['expired'])
                result = score_quiz_attempt(token, None, 'owner-session', {'1': ['Rome']})
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['scored_answers'], {'1': ['Paris']})
            self.assertEqual(result['score'], 1)
            self.assertTrue(result['results'][0]['is_correct'])
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=302)):
                self.assertEqual(
                    score_quiz_attempt(token, None, 'owner-session', {'1': ['Rome']}), result,
                )

    def test_submission_received_before_deadline_keeps_its_acceptance_time(self):
        with self.app.app_context():
            token = self._attempt()
            with patch('cards.services.core._quiz_now', side_effect=[
                T0 + timedelta(seconds=299, milliseconds=999),
                T0 + timedelta(seconds=301),
            ]):
                result = score_quiz_attempt(token, None, 'owner-session', {'1': ['Paris']})
            self.assertEqual(result['score'], 1)
            self.assertFalse(result['timed_out'])

    def test_manual_submission_is_final_and_recoverable_by_owner_only(self):
        with self.app.app_context():
            user = create_user('lifecycle_owner', 'password12345')
            other = create_user('lifecycle_other', 'password12345')
            token = self._attempt(user_id=user.user_id)
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=10)):
                result = score_quiz_attempt(token, user.user_id, 'owner-session', {'1': ['Paris']})
                retry = score_quiz_attempt(token, user.user_id, 'owner-session', {'1': ['Rome']})
            self.assertEqual(result, retry)
            # A fast submit can arrive before the first automatic save.
            state = get_quiz_attempt_state(token, user.user_id, 'owner-session')
            self.assertEqual(state['saved_answers'], {'1': ['Paris']})
            self.assertEqual(result['score'], 1)
            self.assertEqual(QuizResult.query.filter_by(attempt_token=token).count(), 1)
            self.assertEqual(get_quiz_attempt_state(token, user.user_id, 'owner-session')['result'], result)
            self.assertIsNone(score_quiz_attempt(token, other.user_id, 'owner-session', {}))
            self.assertIsNone(get_quiz_attempt_state(token, other.user_id, 'owner-session'))

    def test_anonymous_attempt_is_isolated_to_its_session(self):
        with self.app.app_context():
            token = self._attempt()
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=10)):
                self.assertIsNone(save_quiz_answers(token, None, 'other-session', {'1': ['Paris']}))
                self.assertIsNone(score_quiz_attempt(token, None, 'other-session', {'1': ['Paris']}))
                self.assertTrue(save_quiz_answers(token, None, 'owner-session', {'1': ['Paris']})['saved'])

    def test_history_failure_rolls_back_claim_and_allows_retry(self):
        with self.app.app_context():
            user = create_user('rollback_owner', 'password12345')
            token = self._attempt(user_id=user.user_id)

            def fail_history(_mapper, _connection, _target):
                raise RuntimeError('simulated history failure')

            event.listen(QuizResult, 'before_insert', fail_history)
            try:
                with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=10)):
                    with self.assertRaisesRegex(RuntimeError, 'simulated history failure'):
                        score_quiz_attempt(token, user.user_id, 'owner-session', {'1': ['Paris']})
            finally:
                event.remove(QuizResult, 'before_insert', fail_history)
            attempt = db.session.get(QuizAttempt, token)
            self.assertIsNone(attempt.finalized_at)
            self.assertIsNone(attempt.final_result_json)
            self.assertEqual(QuizResult.query.filter_by(attempt_token=token).count(), 0)
            with patch('cards.services.core._quiz_now', return_value=T0 + timedelta(seconds=11)):
                self.assertEqual(
                    score_quiz_attempt(token, user.user_id, 'owner-session', {'1': ['Paris']})['score'], 1,
                )

    def test_route_recovers_result_after_response_loss_and_reload(self):
        user_id = self.user_session('route_lifecycle_owner')
        with self.app.app_context():
            deck = create_deck(user_id, 'Route lifecycle deck', is_public=True)
            card = add_card(deck.deck_id, 'Route question?', ['Route answer'])
            deck_id, card_id = deck.deck_id, card.card_id
        started = self.client.post('/quiz/start', data={
            'quiz_source': f'deck:{deck_id}', 'csrf_token': 'contract-csrf-token',
        })
        self.assertEqual(started.status_code, 200)
        with self.client.session_transaction() as state:
            token = state['quiz_attempt_tokens'][-1]
        resumed = self.client.get(f'/quiz/attempt/{token}')
        self.assertEqual(resumed.status_code, 200)
        self.assertIn(b'Route question?', resumed.data)
        saved = self.client.post('/quiz/answers', json={
            'attempt_token': token, 'answers': {str(card_id): ['Route answer']},
        }, headers=self.csrf())
        self.assertEqual(saved.status_code, 200)
        status = self.client.get(f'/quiz/attempt/{token}?format=json').get_json()
        self.assertEqual(status['saved_answers'], {str(card_id): ['Route answer']})
        scored = self.client.post('/score_quiz', json={
            'attempt_token': token, 'answers': {str(card_id): ['Route answer']},
        }, headers=self.csrf())
        self.assertEqual(scored.status_code, 200)
        result = scored.get_json()
        self.assertEqual(result['score'], 1)
        recovered = self.client.get(f'/quiz/attempt/{token}?format=json').get_json()
        self.assertEqual(recovered['result'], result)
        self.assertEqual(
            self.client.get(f'/quiz/attempt/{token}?format=json').headers['Cache-Control'],
            'no-store, private',
        )
        retry = self.client.post('/score_quiz', json={
            'attempt_token': token, 'answers': {str(card_id): ['Wrong']},
        }, headers=self.csrf())
        self.assertEqual(retry.get_json(), result)
        malformed_retry = self.client.post('/score_quiz', json={
            'attempt_token': token, 'answers': 'ignored after finalization',
        }, headers=self.csrf())
        self.assertEqual(malformed_retry.get_json(), result)
        self.assertIn(b'Route question?', self.client.get(f'/quiz/attempt/{token}').data)

    def test_route_requires_csrf_and_the_original_anonymous_session(self):
        with self.app.app_context():
            owner = create_user('anonymous_route_owner', 'password12345')
            deck = create_deck(owner.user_id, 'Anonymous quiz deck', is_public=True)
            card = add_card(deck.deck_id, 'Anonymous question?', ['Paris'])
            deck_id, card_id = deck.deck_id, card.card_id
        launcher = self.client.get(f'/quiz?quiz_source=deck:{deck_id}', follow_redirects=True)
        self.assertEqual(launcher.status_code, 200)
        token_launcher = self.client.get('/quiz?quiz_share_token=invalid')
        self.assertEqual(token_launcher.headers['Cache-Control'], 'no-store, private')
        self.assertEqual(token_launcher.headers['Referrer-Policy'], 'no-referrer')
        started = self.client.post('/quiz/start', data={
            'quiz_source': f'deck:{deck_id}', 'csrf_token': self._csrf_token(),
        })
        self.assertEqual(started.status_code, 200)
        with self.client.session_transaction() as state:
            token = state['quiz_attempt_tokens'][-1]
        payload = {'attempt_token': token, 'answers': {str(card_id): ['Paris']}}
        self.assertEqual(self.client.post('/quiz/answers', json=payload).status_code, 400)
        self.assertEqual(self.client.post('/score_quiz', json=payload).status_code, 400)
        other_client = self.app.test_client()
        self.assertEqual(other_client.get(f'/quiz/attempt/{token}?format=json').status_code, 404)
        other_client.get('/quiz')
        with other_client.session_transaction() as state:
            other_csrf = state['csrf_token']
        self.assertEqual(other_client.post(
            '/quiz/answers', json=payload, headers={'X-CSRFToken': other_csrf},
        ).status_code, 404)
        self.assertEqual(other_client.post(
            '/score_quiz', json=payload, headers={'X-CSRFToken': other_csrf},
        ).status_code, 400)
        self.assertEqual(self.client.post('/quiz/answers', json=payload, headers=self.csrf()).status_code, 200)

    def _csrf_token(self):
        with self.client.session_transaction() as state:
            return state['csrf_token']

    def test_sqlite_concurrent_differing_submissions_share_one_result(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'concurrent.sqlite'
            app = create_app({
                'TESTING': True, 'APP_ENV': 'testing', 'SECRET_KEY': 'concurrent-test',
                'SQLALCHEMY_DATABASE_URI': f'sqlite:///{path.as_posix()}',
            })
            with app.app_context():
                db.create_all()
                user_id = create_user('concurrent_owner', 'password12345').user_id
                with patch('cards.services.core._quiz_now', return_value=T0):
                    token, _, _ = create_quiz_attempt(
                        user_id, 'concurrent-session', QUESTIONS,
                        source_type='deck', source_id=1, source_title='Concurrent deck',
                    )
            barrier = Barrier(2)
            seen = local()

            def synchronized_now():
                if not getattr(seen, 'arrived', False):
                    seen.arrived = True
                    barrier.wait(timeout=10)
                return T0 + timedelta(seconds=10)

            def submit(answer):
                with app.app_context():
                    return score_quiz_attempt(token, user_id, 'concurrent-session', {'1': [answer]})

            try:
                with patch('cards.services.core._quiz_now', side_effect=synchronized_now):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        first = pool.submit(submit, 'Paris')
                        second = pool.submit(submit, 'Rome')
                        results = [first.result(), second.result()]
                self.assertEqual(results[0], results[1])
                with app.app_context():
                    self.assertEqual(QuizResult.query.filter_by(attempt_token=token).count(), 1)
            finally:
                with app.app_context():
                    db.session.remove()
                    db.engine.dispose()
