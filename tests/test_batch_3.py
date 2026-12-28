"""Regression checks for separate visual picker libraries on learning pages."""

import re
from pathlib import Path

from models import Quiz, db
from services import create_deck, create_user
from tests.support import CardsTestCase


class PickerLibraryTests(CardsTestCase):
    def _decks(self, user_id, count, *, public=True, sortable=True):
        with self.app.app_context():
            return [
                create_deck(
                    user_id, f'Deck {index:02d}', is_public=public, sortable=sortable,
                ).deck_id
                for index in range(count)
            ]

    def _quizzes(self, user_id, count, *, public=True):
        with self.app.app_context():
            quizzes = [
                Quiz(owned_by=user_id, title=f'Quiz {index:02d}', is_public=public)
                for index in range(count)
            ]
            db.session.add_all(quizzes)
            db.session.commit()
            return [quiz.quiz_id for quiz in quizzes]

    def test_default_pickers_keep_dropdowns_links_and_multiselect(self):
        uid = self.user_session('picker_defaults')
        self._decks(uid, 1)
        self._quizzes(uid, 1)

        view = self.client.get('/view').get_data(as_text=True)
        self.assertIn('id="deck_id"', view)
        self.assertIn('name="deck"', view)
        self.assertIn('Start Studying', view)
        self.assertIn('View all decks', view)
        self.assertIn('visual-picker-link', view)
        self.assertNotIn('Study multiple decks here or in the visual library', view)
        self.assertNotIn('class="visual-picker', view)
        self.assertNotIn('Choose a deck</summary>', view)

        master = self.client.get('/master?strategy=exam').get_data(as_text=True)
        self.assertIn('id="deck_id"', master)
        self.assertIn('id="masteryStrategy"', master)
        self.assertIn('Start Mastery', master)
        self.assertIn('View all decks', master)
        self.assertIn('browse=decks', master)
        self.assertIn('strategy=exam', master)
        self.assertNotIn('class="visual-picker', master)

        match = self.client.get('/match?strategy=timed_recovery').get_data(as_text=True)
        self.assertIn('id="matchStrategy"', match)
        self.assertIn('Start Match', match)
        self.assertIn('View all decks', match)
        self.assertIn('browse=decks', match)
        self.assertIn('strategy=timed_recovery', match)
        self.assertNotIn('class="visual-picker', match)

        reorder = self.client.get('/reorder').get_data(as_text=True)
        self.assertIn('Memorize Order', reorder)
        self.assertIn('View all decks', reorder)
        self.assertIn('browse=decks', reorder)
        self.assertNotIn('class="visual-picker', reorder)

        quiz = self.client.get('/quiz').get_data(as_text=True)
        self.assertIn('id="deck_quiz_source"', quiz)
        self.assertIn('id="custom_quiz_source"', quiz)
        self.assertIn('Start deck quiz', quiz)
        self.assertIn('Start quiz', quiz)
        self.assertIn('View all decks', quiz)
        self.assertIn('View all quizzes', quiz)
        self.assertIn('browse=decks', quiz)
        self.assertIn('browse=quizzes', quiz)
        self.assertNotIn('class="visual-picker', quiz)

    def test_browse_libraries_page_ten_previews_with_arrows_and_back_links(self):
        uid = self.user_session('picker_browse')
        self._decks(uid, 12)
        self._quizzes(uid, 12)

        for path in ('/view', '/master', '/match', '/reorder', '/quiz'):
            with self.subTest(path=path):
                first = self.client.get(f'{path}?browse=decks').get_data(as_text=True)
                self.assertEqual(first.count('data-picker-preview'), 10)
                self.assertIn('Back to picker', first)
                self.assertIn('Next', first)
                self.assertIn('page=2', first)
                self.assertIn('browse=decks', first)
                second = self.client.get(f'{path}?browse=decks&page=2').get_data(as_text=True)
                self.assertEqual(second.count('data-picker-preview'), 2)
                self.assertIn('Previous', second)

        # The deck quiz library returns to the quiz picker, not the first page.
        quiz_back = self.client.get('/quiz?browse=decks').get_data(as_text=True)
        self.assertIn('href="/quiz"', quiz_back)

        quizzes = self.client.get('/quiz?browse=quizzes').get_data(as_text=True)
        self.assertEqual(quizzes.count('data-picker-preview'), 10)
        self.assertIn('Back to picker', quizzes)
        self.assertIn('browse=quizzes', quizzes)
        second_quizzes = self.client.get(
            '/quiz?browse=quizzes&page=2',
        ).get_data(as_text=True)
        self.assertEqual(second_quizzes.count('data-picker-preview'), 2)

    def test_browse_preserves_strategy_in_previews_pages_and_back_links(self):
        uid = self.user_session('picker_strategy')
        self._decks(uid, 12)

        master = self.client.get(
            '/master?browse=decks&strategy=exam',
        ).get_data(as_text=True)
        self.assertEqual(master.count('data-picker-preview'), 10)
        self.assertIn('strategy=exam', master)
        self.assertIn('href="/master?strategy=exam"', master)
        master_next = self.client.get(
            '/master?browse=decks&strategy=exam&page=2',
        ).get_data(as_text=True)
        self.assertIn('strategy=exam', master_next)
        self.assertIn('Previous', master_next)

        linear = self.client.get(
            '/master?browse=decks&strategy=linear',
        ).get_data(as_text=True)
        self.assertIn('strategy=linear', linear)

        match = self.client.get(
            '/match?browse=decks&strategy=timed_recovery',
        ).get_data(as_text=True)
        self.assertIn('strategy=timed_recovery', match)
        self.assertIn('href="/match?strategy=timed_recovery"', match)

    def test_browse_respects_current_access_for_decks_and_quizzes(self):
        uid = self.user_session('picker_owner')
        self._decks(uid, 2)
        self._quizzes(uid, 2)
        with self.app.app_context():
            other = create_user('picker_other', 'password12345').user_id
            create_deck(other, 'Hidden private deck', is_public=False)
            create_deck(other, 'Other public deck', is_public=True)
            db.session.add_all([
                Quiz(owned_by=other, title='Hidden private quiz', is_public=False),
                Quiz(owned_by=other, title='Unsaved public quiz', is_public=True),
            ])
            db.session.commit()

        decks = self.client.get('/view?browse=decks').get_data(as_text=True)
        self.assertIn('Deck 00', decks)
        self.assertNotIn('Hidden private deck', decks)
        self.assertNotIn('Other public deck', decks)

        quizzes = self.client.get('/quiz?browse=quizzes').get_data(as_text=True)
        self.assertIn('Quiz 00', quizzes)
        self.assertNotIn('Hidden private quiz', quizzes)
        self.assertNotIn('Unsaved public quiz', quizzes)

    def test_study_cards_browse_keeps_multideck_selection_across_pages(self):
        uid = self.user_session('picker_study')
        self._decks(uid, 12)
        page = self.client.get('/view?browse=decks').get_data(as_text=True)
        self.assertIn('id="studyPickerForm"', page)
        self.assertIn('name="deck"', page)
        self.assertIn('data-study-picker-key', page)
        self.assertIn('data-study-selection-extras', page)
        self.assertIn('Start learning', page)
        self.assertIn('study-picker.js', page)
        script = (Path(__file__).resolve().parent.parent / 'static' / 'study-picker.js').read_text(
            encoding='utf-8',
        )
        self.assertIn('sessionStorage', script)
        self.assertIn('[data-study-selection-extras]', script)
        self.assertIn('boxes.filter(box => box.checked)', script)
        self.assertIn('/study/together', page)

    def test_quiz_browse_selection_stays_active_and_pager_keeps_it(self):
        uid = self.user_session('picker_quiz_selection')
        deck_ids = self._decks(uid, 12)
        selected = deck_ids[-1]
        page = self.client.get(
            f'/quiz?browse=decks&quiz_source=deck:{selected}',
        ).get_data(as_text=True)
        self.assertIn('>Selected<', page)
        self.assertEqual(page.count('data-picker-preview'), 10)
        self.assertIn('quiz_source=deck', page)
        self.assertIn('page=2', page)
        self.assertIn('View all quizzes', page)

    def test_quiz_browse_keeps_selected_source_across_library_switch_and_back(self):
        uid = self.user_session('picker_quiz_source_switch')
        deck_ids = self._decks(uid, 12)
        quiz_ids = self._quizzes(uid, 12)
        selected_deck = deck_ids[-1]
        selected_quiz = quiz_ids[-1]

        decks = self.client.get(
            f'/quiz?browse=decks&quiz_source=deck:{selected_deck}',
        ).get_data(as_text=True)
        other_decks_link = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>View all quizzes</a>', decks,
        ).group(1)
        self.assertIn('browse=quizzes', other_decks_link)
        self.assertIn('quiz_source=deck', other_decks_link)
        back_link = re.search(
            r'<a[^>]*visual-picker-link[^>]*href="([^"]+)"[^>]*>[^<]*Back to picker</a>',
            decks,
        ).group(1)
        self.assertIn('quiz_source=deck', back_link)
        self.assertNotIn('browse=', back_link)

        quizzes = self.client.get(
            f'/quiz?browse=quizzes&quiz_source=custom:{selected_quiz}',
        ).get_data(as_text=True)
        other_quizzes_link = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>View all decks</a>', quizzes,
        ).group(1)
        self.assertIn('browse=decks', other_quizzes_link)
        self.assertIn('quiz_source=custom', other_quizzes_link)
        back_link = re.search(
            r'<a[^>]*visual-picker-link[^>]*href="([^"]+)"[^>]*>[^<]*Back to picker</a>',
            quizzes,
        ).group(1)
        self.assertIn('quiz_source=custom', back_link)
        self.assertNotIn('browse=', back_link)
