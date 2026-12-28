"""Regression checks for the quiz launcher controls and timer bounds."""

import re
from pathlib import Path

from models import Quiz, QuizOption, QuizQuestion, db
from services import add_card, create_deck
from tests.support import CardsTestCase


class QuizLauncherTests(CardsTestCase):
    def _quiz_with_pool(self, user_id):
        with self.app.app_context():
            quiz = Quiz(owned_by=user_id, title='Pooled quiz', is_public=True)
            question = QuizQuestion(question='Pool question?', type='dynamic', pool='Chapter 3')
            question.options = [QuizOption(text='Answer', is_correct=True)]
            quiz.questions = [question]
            db.session.add(quiz)
            db.session.commit()
            return quiz.slug

    def test_launcher_uses_labeled_question_count_and_accessible_timer(self):
        self.user_session('launcher_ui')

        page = self.client.get('/quiz').get_data(as_text=True)

        self.assertIn('Number of questions', page)
        self.assertIn('Leave blank to use all available questions.', page)
        self.assertIn('name="time_limit_seconds"', page)
        self.assertIn('type="number" min="0" max="1800" step="60"', page)
        self.assertIn('data-quiz-timer data-min-minutes="1" data-max-minutes="30"', page)
        self.assertIn('60–1800 seconds', page)
        self.assertIn('timed quizzes run 1–30 minutes', page)
        self.assertIn('data-quiz-timer', page)
        self.assertIn('aria-label="Decrease timer by 1 minute"', page)
        self.assertIn('aria-label="Increase timer by 1 minute"', page)
        self.assertIn('data-timer-display', page)
        self.assertIn('>No timer<', page)
        # Keyboard users can type whole minutes directly into the stepper.
        self.assertIn('data-timer-minutes', page)
        self.assertIn('min="0" max="30" step="1"', page)
        self.assertIn('aria-label="Timer in minutes (0 means untimed)"', page)
        self.assertIn('Type minutes or use', page)
        script = (
            Path(__file__).resolve().parent.parent / 'static' / 'quiz-launcher.js'
        ).read_text(encoding='utf-8')
        self.assertIn("minutesInput.addEventListener('input'", script)
        self.assertIn("minutesInput.addEventListener('change'", script)
        self.assertIn("secondsInput.value = String(minutes * 60)", script)
        # Timer dropdowns are gone.
        self.assertNotRegex(page, r'<select[^>]*name="time_limit_seconds"')
        self.assertNotIn('<option value="300">5 minutes</option>', page)
        self.assertNotIn('Filter by question pool', page, 'No pool filter without pools')
        self.assertNotIn('name="question_pool"', page)
        # Remove management prose; the Manage navbar still links to quizzes.
        self.assertNotIn('Want to build a specific test?', page)
        self.assertNotIn('Manage quizzes', page)
        self.assertIn('>Quizzes</a>', page)
        # External CSP-safe launcher script, never inline launcher code.
        self.assertRegex(
            page,
            r'<script nonce="[^"]+" src="/static/quiz-launcher\.js\?v=[0-9a-f]{16}" defer></script>',
        )

        deck_actions = re.search(
            r'<div class="quiz-launch-actions">\s*<button[^>]*>Start deck quiz</button>\s*'
            r'<a[^>]*>View all decks</a>\s*</div>',
            page,
        )
        self.assertIsNotNone(deck_actions)
        custom_actions = re.search(
            r'<div class="quiz-launch-actions">\s*<button[^>]*>Start quiz</button>\s*'
            r'<a[^>]*>View all quizzes</a>\s*</div>',
            page,
        )
        self.assertIsNotNone(custom_actions)

    def test_pool_filter_is_an_explained_optional_detail_only_when_pools_exist(self):
        user_id = self.user_session('launcher_pools')
        slug = self._quiz_with_pool(user_id)

        page = self.client.get(f'/quizzes/{slug}/take').get_data(as_text=True)

        self.assertIn('<details class="quiz-optional-filter">', page)
        self.assertIn('<summary>Filter by question pool (optional)</summary>', page)
        self.assertIn('Leave blank to use questions from every pool.', page)
        self.assertIn('name="question_pool"', page)
        self.assertIn('Chapter 3', page)
        self.assertRegex(
            page,
            r'<div class="quiz-launch-actions">\s*<button[^>]*>Start quiz</button>\s*'
            r'<a[^>]*>View all quizzes</a>\s*</div>',
        )

    def test_ready_deck_launcher_pairs_start_with_view_all_decks(self):
        user_id = self.user_session('launcher_deck_actions')
        with self.app.app_context():
            deck = create_deck(user_id, 'Ready deck', is_public=True)
            add_card(deck.deck_id, 'Question?', ['Answer'])
            deck_id = deck.deck_id

        page = self.client.get(
            f'/quiz?quiz_source=deck:{deck_id}', follow_redirects=True,
        ).get_data(as_text=True)

        self.assertRegex(
            page,
            r'<div class="quiz-launch-actions">\s*<button[^>]*>Start deck quiz</button>\s*'
            r'<a[^>]*>View all decks</a>\s*</div>',
        )

    def test_timer_accepts_whole_minute_bounds_and_rejects_outliers(self):
        user_id = self.user_session('launcher_bounds')
        with self.app.app_context():
            deck = create_deck(user_id, 'Timer deck', is_public=True)
            add_card(deck.deck_id, 'Question?', ['Answer'])
            deck_id = deck.deck_id
        headers = self.csrf()
        url = '/quiz/start'

        for seconds, expected in (
            ('60', 'Time remaining: 1:00'),
            ('360', 'Time remaining: 6:00'),
            ('1800', 'Time remaining: 30:00'),
        ):
            with self.subTest(seconds=seconds):
                accepted = self.client.post(url, data={
                    'quiz_source': f'deck:{deck_id}', 'time_limit_seconds': seconds,
                }, headers=headers)
                self.assertEqual(accepted.status_code, 200)
                self.assertIn(expected, accepted.get_data(as_text=True))

        for untimed_value in ('0', ''):
            with self.subTest(untimed=untimed_value):
                untimed = self.client.post(url, data={
                    'quiz_source': f'deck:{deck_id}',
                    'time_limit_seconds': untimed_value,
                }, headers=headers)
                self.assertEqual(untimed.status_code, 200)

        for invalid in ('-60', '59', '61', '1860', 'abc'):
            with self.subTest(seconds=invalid):
                response = self.client.post(url, data={
                    'quiz_source': f'deck:{deck_id}', 'time_limit_seconds': invalid,
                }, headers=headers)
                self.assertEqual(response.status_code, 400)
                self.assertIn('1 to 30 minutes in 1-minute steps', response.get_data(as_text=True))
