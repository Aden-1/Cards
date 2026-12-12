"""Focused JSON/API contract tests, independent of the browser readiness suite."""

import re
from pathlib import Path

from cards.api_contract import API_PATHS, JSON_ONLY_ENDPOINTS, wants_json_success_response
from models import Deck, Quiz, QuizOption, QuizQuestion, User, db
from services import add_card, create_custom_quiz, create_deck
from tests.support import CardsTestCase


class ApiContractTests(CardsTestCase):
    def test_inline_bookmarks_and_ratings(self):
        user_id = self.user_session()
        with self.app.app_context():
            deck_id = create_deck(user_id, 'Inline deck', is_public=True).deck_id
            quiz_id = create_custom_quiz(user_id, 'Inline quiz', is_public=True).quiz_id
        headers = {**self.csrf(), 'Accept': 'application/json'}
        for path, fields in [('/decks', {'deck_id': deck_id}), ('/quizzes', {'quiz_id': quiz_id})]:
            # Repeated requests after a lost response must not toggle the save off.
            for saved in (True, True, False):
                response = self.client.post(path + '/favorite', headers=headers,
                                            data={**fields, 'saved': str(saved)})
                self.assertEqual(response.get_json(), {'saved': saved})
            for score in (5, 3):
                response = self.client.post(path + '/rate', headers=headers,
                                            data={**fields, 'rating': score})
                self.assertEqual(response.get_json(), {'count': 1, 'rating': score, 'average': score})
            self.assertEqual(self.client.post(path + '/favorite', data=fields, headers=self.csrf()).status_code, 302)

    def test_editor_can_move_cards_without_dragging(self):
        user_id = self.user_session()
        with self.app.app_context():
            deck_id = create_deck(user_id, 'Ordered', sortable=True).deck_id
            first = add_card(deck_id, 'First prompt', ['One']).card_id
            add_card(deck_id, 'Second prompt', ['Two'])
        # The alternative to dragging must use the same saved order.
        response = self.client.post('/move_card', headers=self.csrf(), follow_redirects=True,
                                    data={'deck_id': deck_id, 'card_id': first, 'direction': 'down'})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Move up: First prompt', response.data)
        self.assertLess(response.data.index(b'Move up: Second prompt'), response.data.index(b'Move up: First prompt'))

    def test_ajax_editor_uses_existing_csrf_and_returns_updated_content(self):
        user_id = self.user_session()
        with self.app.app_context():
            deck_id = create_deck(user_id, 'Original title').deck_id
        fields = {'deck_id': deck_id, 'description': 'Updated title'}
        # Same-page actions use the existing server-rendered editor after saving.
        self.assertEqual(self.client.post('/edit_deck', data=fields).status_code, 400)
        response = self.client.post('/edit_deck', data=fields, headers={
            **self.csrf(), 'Accept': 'text/html',
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'data-page="edit"', response.data)
        self.assertIn(b'Updated title', response.data)
        self.assertRegex(response.data, rb'<form [^>]*action="/edit_deck"[^>]*data-ajax="page"')
        self.assertNotIn(b'location.reload(', response.data)

    def test_hybrid_browser_forms_redirect_instead_of_returning_json(self):
        self.user_session('browser-form-contract-user')

        response = self.client.post(
            '/create_deck',
            data={'description': 'Browser form deck'},
            headers=self.csrf(),
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn('/edit?', response.headers['Location'])
        self.assertIn('#deck-editor', response.headers['Location'])

    def test_hybrid_api_paths_do_not_force_json_success_for_forms(self):
        hybrid_paths = API_PATHS.difference({
            '/get_decks', '/list_cards', '/get_card', '/match_answer',
            '/match_attempt', '/swap_cards', '/check_reorder', '/score_quiz',
        })

        for path in hybrid_paths:
            with self.subTest(path=path):
                with self.app.test_request_context(
                    path, method='POST', content_type='application/x-www-form-urlencoded',
                ):
                    self.assertFalse(wants_json_success_response())

        json_only_paths = {
            'swap_cards': '/swap_cards',
            'check_reorder': '/check_reorder',
            'score_quiz': '/score_quiz',
        }
        self.assertEqual(set(json_only_paths), JSON_ONLY_ENDPOINTS)
        for endpoint, path in json_only_paths.items():
            with self.subTest(endpoint=endpoint):
                with self.app.test_request_context(path, method='POST'):
                    self.assertTrue(wants_json_success_response())

    def test_versioned_public_read_api_is_paginated_text_only_and_visibility_safe(self):
        owner_id = self.user_session('api-v1-owner')
        with self.app.app_context():
            public_deck = create_deck(
                owner_id, 'Public API Deck', detailed_description='Text only',
                tags='api, study', is_public=True,
            )
            add_card(public_deck.deck_id, 'Public question', ['Public answer'])
            create_deck(owner_id, 'Private API Deck', is_public=False)
            public_quiz = Quiz(
                owned_by=owner_id, title='Public API Quiz', is_public=True,
            )
            private_quiz = Quiz(
                owned_by=owner_id, title='Private API Quiz', is_public=False,
            )
            db.session.add_all([public_quiz, private_quiz])
            db.session.flush()
            question = QuizQuestion(
                quiz_id=public_quiz.quiz_id, question='API quiz question',
                type='static', answer_mode='choice', explanation='Secret explanation',
            )
            db.session.add(question)
            db.session.flush()
            db.session.add_all([
                QuizOption(question_id=question.question_id, text='Correct secret', is_correct=True),
                QuizOption(question_id=question.question_id, text='Distractor', is_correct=False),
            ])
            db.session.commit()
            deck_id = public_deck.deck_id
            quiz_id = public_quiz.quiz_id
            private_deck_id = Deck.query.filter_by(description='Private API Deck').one().deck_id
            private_quiz_id = private_quiz.quiz_id

        decks = self.client.get('/api/v1/decks?page_size=1')
        self.assertEqual(decks.status_code, 200)
        self.assertEqual(decks.get_json()['api_version'], 'v1')
        self.assertEqual(decks.get_json()['data'][0]['title'], 'Public API Deck')
        self.assertNotIn('Private API Deck', decks.get_data(as_text=True))
        self.assertIn('public', decks.headers['Cache-Control'])
        deck = self.client.get(f'/api/v1/decks/{deck_id}')
        self.assertEqual(deck.get_json()['data']['cards'][0]['answers'], ['Public answer'])
        self.assert_json_error(self.client.get(f'/api/v1/decks/{private_deck_id}'), 404)

        quizzes = self.client.get('/api/v1/quizzes')
        self.assertIn('Public API Quiz', quizzes.get_data(as_text=True))
        self.assertNotIn('Private API Quiz', quizzes.get_data(as_text=True))
        quiz = self.client.get(f'/api/v1/quizzes/{quiz_id}')
        quiz_text = quiz.get_data(as_text=True)
        self.assertIn('API quiz question', quiz_text)
        self.assertNotIn('Correct secret', quiz_text)
        self.assertNotIn('Secret explanation', quiz_text)
        self.assert_json_error(self.client.get(f'/api/v1/quizzes/{private_quiz_id}'), 404)

    def test_study_reminder_preference_and_service_worker_contract(self):
        user_id = self.user_session('reminder-user')
        updated = self.client.post(
            '/account/reminder',
            data={'enabled': 'yes', 'reminder_time': '07:45'},
            headers=self.csrf(),
        )
        self.assertEqual(updated.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, user_id)
            self.assertTrue(user.study_reminder_enabled)
            self.assertEqual(user.study_reminder_minutes, 465)
        page = self.client.get('/account')
        self.assertIn(b'value="07:45"', page.data)
        first_scope = re.search(
            rb'"scope": "([0-9a-f]{24})"', page.data,
        ).group(1)
        self.user_session('second-reminder-user')
        second_page = self.client.get('/account')
        second_scope = re.search(
            rb'"scope": "([0-9a-f]{24})"', second_page.data,
        ).group(1)
        self.assertNotEqual(first_scope, second_scope)
        script = (
            Path(__file__).resolve().parents[1] / 'static' / 'app.js'
        ).read_text(encoding='utf-8')
        self.assertIn(
            "'cards-study-reminder-dismissed:' + studyReminder.scope", script,
        )
        self.assertNotIn(
            "localStorage.getItem('cards-study-reminder-dismissed')", script,
        )
        invalid = self.client.post(
            '/account/reminder',
            data={'enabled': 'yes', 'reminder_time': '25:00'},
            headers=self.csrf(),
        )
        self.assertEqual(invalid.status_code, 400)

        worker = self.client.get('/service-worker.js')
        self.assertEqual(worker.status_code, 200)
        self.assertEqual(worker.headers['Service-Worker-Allowed'], '/')
        self.assertIn('no-cache', worker.headers['Cache-Control'])
        self.assertIn(b'X-Cards-Public', worker.data)
        # Offline requests must match the exact URLs in the rendered page.
        for asset in re.findall(rb'/static/[^"\s]+\?v=[0-9a-f]{16}', self.client.get('/').data):
            self.assertIn(asset, worker.data)
    def test_auth_required_json_mutation_has_safe_401(self):
        response = self.client.post(
            '/create_deck',
            json={'description': 'Private'},
            headers=self.csrf(),
        )

        self.assert_json_error(response, 401)
        self.assertEqual(response.get_json(), {'error': 'Login required'})

        api_endpoint_response = self.client.post('/get_decks', data={}, headers=self.csrf())
        self.assert_json_error(api_endpoint_response, 401)

    def test_json_deck_and_card_mutations_preserve_contract_fields(self):
        user_id = self.user_session()
        create_response = self.client.post(
            '/create_deck',
            json={'description': 'Contract deck'},
            headers=self.csrf(),
        )
        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(create_response.mimetype, 'application/json')
        deck_id = create_response.get_json()['deck_id']

        card_response = self.client.post(
            '/add_card',
            json={'deck_id': deck_id, 'question': 'Question', 'answers': ['Answer']},
            headers=self.csrf(),
        )
        self.assertEqual(card_response.status_code, 200)
        self.assertIn('card_id', card_response.get_json())
        self.assertEqual(card_response.get_json()['success'], True)
        self.assertIsNotNone(user_id)

    def test_non_text_card_answers_and_quiz_options_are_client_errors(self):
        user_id = self.user_session('input-contract-user')
        create_response = self.client.post(
            '/create_deck', json={'description': 'Input validation deck'}, headers=self.csrf(),
        )
        deck_id = create_response.get_json()['deck_id']

        card_response = self.client.post(
            '/add_card',
            json={'deck_id': deck_id, 'question': 'Question', 'answers': [42]},
            headers=self.csrf(),
        )
        self.assert_json_error(card_response, 400)
        self.assertIn('text', card_response.get_json()['error'].lower())

        with self.app.app_context():
            quiz = create_custom_quiz(user_id, 'Input validation quiz')
            quiz_id = quiz.quiz_id
        quiz_response = self.client.post(
            '/add_quiz_question',
            json={
                'quiz_id': quiz_id,
                'question': 'Question',
                'q_type': 'dynamic',
                'option_1': 42,
            },
            headers=self.csrf(),
        )
        self.assert_json_error(quiz_response, 400)
        self.assertIn('text', quiz_response.get_json()['error'].lower())

    def test_malformed_json_is_not_reinterpreted_as_form_data(self):
        self.user_session()
        response = self.client.post(
            '/create_deck',
            data='{"description":',
            content_type='application/json',
            headers=self.csrf(),
        )

        self.assert_json_error(response, 400)
        self.assertEqual(response.get_json()['error'], 'Invalid request.')

    def test_json_only_endpoint_rejects_wrong_content_type(self):
        self.user_session()
        response = self.client.post(
            '/swap_cards',
            data='not-json',
            content_type='text/plain',
            headers=self.csrf(),
        )

        self.assert_json_error(response, 415)

    def test_non_text_credentials_and_malformed_form_tokens_return_bad_request(self):
        # Reject invalid fields before they reach password or token comparisons.
        for path, data in (
            ('/login', {'username': 'someone', 'password': ['invalid']}),
            ('/register', {'username': 'someone', 'password': 123}),
            ('/reset-password', {'exchange_token': {'bad': 'token'}}),
            ('/quiz/start', {'quiz_source': 7}),
        ):
            with self.subTest(path=path):
                self.assert_json_error(self.client.post(path, json=data, headers=self.csrf()), 400)
        self.assertEqual(self.client.post('/login', data={'csrf_token': 'é'}).status_code, 400)

    def test_json_csrf_failure_is_safe(self):
        self.user_session()
        response = self.client.post(
            '/create_deck',
            json={'description': 'No token'},
            headers={'X-CSRFToken': 'wrong-token'},
        )

        self.assert_json_error(response, 400)
        self.assertEqual(response.get_json()['error'], 'Invalid or missing CSRF token')

    def test_api_rate_limit_uses_json_contract_and_retry_after(self):
        previous_limit = self.app.config['RATE_LIMITS']['api']
        self.app.config['RATE_LIMITS']['api'] = '1 per minute'
        limiter = self.app.extensions['cards_limiter']
        limiter.reset()
        try:
            first = self.client.post('/get_card', json={}, headers=self.csrf())
            limited = self.client.post('/get_card', json={}, headers=self.csrf())
        finally:
            self.app.config['RATE_LIMITS']['api'] = previous_limit
            limiter.reset()

        self.assert_json_error(first, 400)
        self.assert_json_error(limited, 429)
        self.assertIn('Retry-After', limited.headers)

    def test_json_404_405_and_413_are_safe(self):
        not_found = self.client.get('/missing-api-resource', headers={'Accept': 'application/json'})
        self.assert_json_error(not_found, 404)

        invalid_identifier = self.client.post('/get_card', json={'card_id': '9' * 20})
        self.assert_json_error(invalid_identifier, 400)

        method_not_allowed = self.client.get('/create_deck')
        self.assert_json_error(method_not_allowed, 405)

        self.user_session()
        self.app.config['MAX_CONTENT_LENGTH'] = 8
        too_large = self.client.post(
            '/create_deck',
            json={'description': 'too large'},
            headers=self.csrf(),
        )
        self.assert_json_error(too_large, 413)

    def test_unexpected_api_exception_does_not_leak_internals(self):
        def raise_private_error():
            raise RuntimeError('private implementation detail')

        with self.app.app_context():
            self.app.add_url_rule(
                '/contract-error',
                endpoint='contract_error',
                view_func=raise_private_error,
            )
        self.app.config['PROPAGATE_EXCEPTIONS'] = False
        with self.assertLogs('app', level='ERROR'):
            response = self.client.get('/contract-error', headers={'Accept': 'application/json'})

        self.assert_json_error(response, 500)
        self.assertNotIn('private implementation detail', response.get_data(as_text=True))


if __name__ == '__main__':
    import unittest

    unittest.main()
