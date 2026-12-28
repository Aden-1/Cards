"""Regression tests for ten-item visual pagination and accessible bottom arrows."""

import re
from html import unescape

from models import (
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckFavorite,
    Quiz,
    QuizFavorite,
    QuizQuestion,
    db,
)
from services import add_card, create_deck
from tests.support import CardsTestCase


class VisualPaginationTests(CardsTestCase):
    def section(self, html, start_marker, end_marker):
        start = html.index(start_marker)
        return html[start:html.index(end_marker, start)]

    def test_visual_libraries_remove_kicker_and_redundant_copy(self):
        owner = self.user_session('batch4-clean-copy')
        with self.app.app_context():
            create_deck(owner, 'Browse Copy Deck', is_public=True, sortable=True)
            db.session.add(Quiz(
                owned_by=owner, title='Browse Copy Quiz', is_public=False,
            ))
            db.session.commit()

        browse_pages = {}
        for path in (
            '/view?browse=decks',
            '/master?browse=decks',
            '/match?browse=decks',
            '/reorder?browse=decks',
            '/quiz?browse=decks',
            '/quiz?browse=quizzes',
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            browse_pages[path] = response.get_data(as_text=True)

        removed_copy = (
            'Visual library',
            'Study multiple decks: select up to 20 decks',
            'Choose a deck to generate a scored quiz.',
            'Choose a saved custom quiz to start.',
            'Choose a deck for the matching game.',
            'Choose an ordered deck to rebuild its original sequence.',
            'Browse one quiz source at a time and start a quiz from its preview.',
        )
        for path, html in browse_pages.items():
            with self.subTest(path=path):
                for text in removed_copy:
                    self.assertNotIn(text, html)

        self.assertIn('All decks', browse_pages['/view?browse=decks'])
        self.assertIn('id="studyPickerForm"', browse_pages['/view?browse=decks'])
        self.assertIn('name="deck"', browse_pages['/view?browse=decks'])
        self.assertIn('All custom quizzes', browse_pages['/quiz?browse=quizzes'])

        view = self.client.get('/view').get_data(as_text=True)
        self.assertNotIn('Start with one deck or mix several into the same session.', view)
        self.assertNotIn('Select up to 20 decks to study together.', view)
        self.assertNotIn(
            'Study multiple decks here or in the visual library for multi-deck sessions.',
            view,
        )
        self.assertIn('Start Studying', view)
        self.assertIn('View all decks', view)
        self.assertIn('name="deck"', view)

        quiz = self.client.get('/quiz').get_data(as_text=True)
        self.assertIn('View all decks', quiz)
        self.assertIn('View all quizzes', quiz)
        self.assertIn('id="deck_quiz_source"', quiz)
        self.assertIn('id="custom_quiz_source"', quiz)

    def assert_bottom_arrows(self, html, label, next_page=True, prev_page=False):
        nav = re.search(
            rf'<nav[^>]*aria-label="{re.escape(label)}"[^>]*>.*?</nav>',
            html,
            re.S,
        )
        self.assertIsNotNone(nav, label)
        block = nav.group(0)
        self.assertIn('aria-hidden="true">←</span>', block)
        self.assertIn('aria-hidden="true">→</span>', block)
        self.assertIn('Previous page', block)
        self.assertIn('Next page', block)
        if next_page:
            self.assertIn('rel="next"', block)
            self.assertIn('aria-label="Next page"', block)
        if prev_page:
            self.assertIn('rel="prev"', block)
            self.assertIn('aria-label="Previous page"', block)

    def test_deck_and_quiz_libraries_show_ten_per_page(self):
        owner = self.user_session('batch4-libraries')
        with self.app.app_context():
            db.session.add_all([
                Deck(owned_by=owner, description=f'Managed Deck {i:02d}', is_public=False)
                for i in range(12)
            ])
            db.session.add_all([
                Quiz(owned_by=owner, title=f'Managed Quiz {i:02d}', is_public=False)
                for i in range(12)
            ])
            db.session.commit()

        for path, label, prefix in (
            ('/edit', 'Deck pages', 'Managed Deck'),
            ('/edit_quiz', 'Quiz pages', 'Managed Quiz'),
        ):
            with self.subTest(path=path):
                first = self.client.get(path)
                self.assertEqual(first.status_code, 200)
                html = first.get_data(as_text=True)
                self.assertEqual(html.count('class="deck-card'), 10)
                self.assertIn(f'{prefix} 00', html)
                self.assertNotIn(f'{prefix} 11', html)
                self.assert_bottom_arrows(html, label)

                second = self.client.get(f'{path}?page=2')
                self.assertEqual(second.status_code, 200)
                html = second.get_data(as_text=True)
                self.assertEqual(html.count('class="deck-card'), 2)
                self.assertIn(f'{prefix} 11', html)
                self.assertNotIn(f'{prefix} 00', html)
                self.assert_bottom_arrows(html, label, next_page=False, prev_page=True)

    def test_deck_card_editor_paginates_and_keeps_sorting_bulk_controls(self):
        owner = self.user_session('batch4-card-editor')
        with self.app.app_context():
            deck = create_deck(owner, 'Paged Sortable Deck', sortable=True)
            for index in range(1, 13):
                add_card(deck.deck_id, f'Editor Question {index:02d}', [f'Answer {index}'])
            deck_id = deck.deck_id

        first = self.client.get(f'/edit?deck_id={deck_id}')
        self.assertEqual(first.status_code, 200)
        html = first.get_data(as_text=True)
        cards = self.section(html, 'id="editableCardsList"', 'aria-label="Deck card pages"')
        self.assertEqual(cards.count('class="card-editor-item'), 10)
        self.assertIn('Editor Question 01', cards)
        self.assertNotIn('Editor Question 11', cards)
        self.assertIn('id="bulkCardForm"', html)
        self.assertIn('id="editableCardsList" data-start-position="0"', html)
        self.assertIn('aria-label="Deck card pages"', html)
        self.assert_bottom_arrows(html, 'Deck card pages')
        self.assertIn(f'deck_id={deck_id}', re.search(
            r'<a[^>]*rel="next"[^>]*>', html, re.S,
        ).group(0))

        second = self.client.get(f'/edit?deck_id={deck_id}&page=2')
        self.assertEqual(second.status_code, 200)
        html = second.get_data(as_text=True)
        cards = self.section(html, 'id="editableCardsList"', 'aria-label="Deck card pages"')
        self.assertEqual(cards.count('class="card-editor-item'), 2)
        self.assertIn('Editor Question 11', cards)
        self.assertIn('Editor Question 12', cards)
        self.assertNotIn('Editor Question 01', cards)
        self.assertIn('id="editableCardsList" data-start-position="10"', html)
        self.assertIn('Position 11', cards)
        self.assertIn('Position 12', cards)
        self.assert_bottom_arrows(html, 'Deck card pages', next_page=False, prev_page=True)
        # Page two still lets the first card move up and keeps the last card's down edge disabled.
        self.assertRegex(
            cards,
            r'aria-label="Move up: Editor Question 11"[\s\S]*?>Move up</button>',
        )
        self.assertIn('startPosition + index + 1', html)

    def test_quiz_question_editor_paginates_ten_questions(self):
        owner = self.user_session('batch4-quiz-editor')
        with self.app.app_context():
            quiz = Quiz(owned_by=owner, title='Paged Quiz Editor')
            db.session.add(quiz)
            db.session.flush()
            db.session.add_all([
                QuizQuestion(
                    quiz_id=quiz.quiz_id,
                    question=f'Quiz Editor Question {index:02d}',
                    type='dynamic',
                    answer_mode='choice',
                )
                for index in range(1, 13)
            ])
            db.session.commit()
            quiz_id = quiz.quiz_id

        first = self.client.get(f'/edit_quiz?quiz_id={quiz_id}')
        self.assertEqual(first.status_code, 200)
        html = first.get_data(as_text=True)
        self.assertEqual(html.count('class="card-editor-item'), 10)
        self.assertIn('Quiz Editor Question 01', html)
        self.assertNotIn('Quiz Editor Question 11', html)
        self.assert_bottom_arrows(html, 'Quiz question pages')

        second = self.client.get(f'/edit_quiz?quiz_id={quiz_id}&page=2')
        self.assertEqual(second.status_code, 200)
        html = second.get_data(as_text=True)
        self.assertEqual(html.count('class="card-editor-item'), 2)
        self.assertIn('Quiz Editor Question 11', html)
        self.assertIn('Quiz Editor Question 12', html)
        self.assertIn('<strong>11.</strong>', html)
        self.assert_bottom_arrows(html, 'Quiz question pages', next_page=False, prev_page=True)

    def test_collection_lists_and_entries_paginate_with_manage_controls(self):
        owner = self.user_session('batch4-collections')
        with self.app.app_context():
            for index in range(12):
                db.session.add(CuratedCollection(
                    owned_by=owner,
                    title=f'Managed Collection {index:02d}',
                    is_public=True,
                ))
            db.session.flush()
            decks = [
                Deck(owned_by=owner, description=f'Entry Deck {index:02d}', is_public=True)
                for index in range(1, 13)
            ]
            db.session.add_all(decks)
            db.session.flush()
            collection = CuratedCollection(
                owned_by=owner,
                title='Ordered Entry Collection',
                slug='ordered-entry-collection',
                is_public=True,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add_all([
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=deck.deck_id,
                    position=position,
                )
                for position, deck in enumerate(decks, start=1)
            ])
            db.session.commit()
            collection_id = collection.collection_id

        library = self.client.get('/collections')
        self.assertEqual(library.status_code, 200)
        html = library.get_data(as_text=True)
        self.assertEqual(html.count('class="deck-card public-deck-preview-card'), 10)
        self.assertIn('Managed Collection 11', html)
        self.assertNotIn('Managed Collection 00', html)
        self.assert_bottom_arrows(html, 'Collection pages')

        entries = self.client.get(f'/collections?collection_id={collection_id}')
        self.assertEqual(entries.status_code, 200)
        html = entries.get_data(as_text=True)
        ordered = self.section(
            html,
            '<h3 class="h5">Ordered decks</h3>',
            'aria-label="Collection entry pages"',
        )
        self.assertIn('Entry Deck 01', ordered)
        self.assertIn('Entry Deck 10', ordered)
        self.assertNotIn('Entry Deck 11', ordered)
        self.assertIn('action="/collections/decks/move"', ordered)
        self.assert_bottom_arrows(html, 'Collection entry pages')

        second_entries = self.client.get(
            f'/collections?collection_id={collection_id}&page=2',
        )
        self.assertEqual(second_entries.status_code, 200)
        html = second_entries.get_data(as_text=True)
        ordered = self.section(
            html,
            '<h3 class="h5">Ordered decks</h3>',
            'aria-label="Collection entry pages"',
        )
        self.assertIn('Entry Deck 11', ordered)
        self.assertIn('Entry Deck 12', ordered)
        self.assertNotIn('Entry Deck 01', ordered)
        self.assert_bottom_arrows(
            html, 'Collection entry pages', next_page=False, prev_page=True,
        )

        public = self.client.get('/collections/ordered-entry-collection')
        self.assertEqual(public.status_code, 200)
        html = public.get_data(as_text=True)
        previews = self.section(
            html,
            '<div class="deck-grid stagger">',
            'aria-label="Collection deck pages"',
        )
        self.assertEqual(previews.count('data-collection-preview-toggle'), 10)
        self.assertEqual(html.count('name="deck"'), 12)
        self.assertIn('Entry Deck 10', previews)
        self.assertNotIn('Entry Deck 11', previews)
        self.assert_bottom_arrows(html, 'Collection deck pages')

        public_second = self.client.get(
            '/collections/ordered-entry-collection?page=2',
        )
        self.assertEqual(public_second.status_code, 200)
        html = public_second.get_data(as_text=True)
        previews = self.section(
            html,
            '<div class="deck-grid stagger">',
            'aria-label="Collection deck pages"',
        )
        self.assertEqual(previews.count('data-collection-preview-toggle'), 2)
        self.assertEqual(html.count('name="deck"'), 12)
        self.assertIn('Entry Deck 11', previews)
        self.assertIn('Entry Deck 12', previews)
        self.assert_bottom_arrows(
            html, 'Collection deck pages', next_page=False, prev_page=True,
        )

    def test_public_deck_cards_paginate_ten_per_page(self):
        owner = self.user_session('batch4-public-deck')
        with self.app.app_context():
            deck = create_deck(owner, 'Paged Public Deck', is_public=True)
            for index in range(1, 13):
                add_card(deck.deck_id, f'Public Card {index:02d}', [f'Public Answer {index}'])
            deck_id = deck.deck_id

        first = self.client.get(f'/public_deck?deck_id={deck_id}', follow_redirects=True)
        self.assertEqual(first.status_code, 200)
        html = first.get_data(as_text=True)
        visible, template = html.split('<template data-deck-grid-desktop-extra>', 1)
        template = template.split('</template>', 1)[0]
        self.assertEqual(visible.count('class="card-editor-item'), 10)
        self.assertIn('Public Card 01', visible)
        self.assertNotIn('Public Card 11', visible)
        self.assertEqual(template.count('class="card-editor-item'), 2)
        self.assertIn('Public Card 11', template)
        self.assertIn('Public Card 12', template)
        self.assert_bottom_arrows(html, 'Deck card pages')
        next_link = re.search(r'<a[^>]*href="([^"]+)"[^>]*rel="next"', html)
        self.assertIsNotNone(next_link)

        second = self.client.get(unescape(next_link.group(1)))
        self.assertEqual(second.status_code, 200)
        html = second.get_data(as_text=True)
        self.assertEqual(html.count('class="card-editor-item'), 2)
        self.assertIn('Public Card 11', html)
        self.assertIn('Public Card 12', html)
        self.assertIn('<strong>11.</strong>', html)
        self.assert_bottom_arrows(html, 'Deck card pages', next_page=False, prev_page=True)

    def test_search_saved_library_and_creator_lists_paginate_ten(self):
        owner = self.user_session('batch4-creator')
        with self.app.app_context():
            decks = [
                Deck(owned_by=owner, description=f'Batch4 SearchDeck {index:02d}', is_public=True)
                for index in range(12)
            ]
            quizzes = [
                Quiz(owned_by=owner, title=f'Batch4 Profile Quiz {index:02d}', is_public=True)
                for index in range(12)
            ]
            collections = [
                CuratedCollection(
                    owned_by=owner, title=f'Batch4 Profile Collection {index:02d}', is_public=True,
                )
                for index in range(12)
            ]
            db.session.add_all([*decks, *quizzes, *collections])
            db.session.flush()
            db.session.add_all([
                DeckFavorite(user_id=owner, deck_id=deck.deck_id) for deck in decks
            ])
            db.session.add_all([
                QuizFavorite(user_id=owner, quiz_id=quiz.quiz_id) for quiz in quizzes
            ])
            db.session.commit()

        search = self.client.get('/search?q=Batch4+SearchDeck')
        self.assertEqual(search.status_code, 200)
        html = search.get_data(as_text=True)
        # Each matching kind shows its own first nine previews on the search page.
        self.assertEqual(html.count('public-deck-preview-card'), 27)
        self.assertIn('12 decks found', html)
        self.assertIn('12 quizzes found', html)
        self.assertIn('12 collections found', html)
        self.assert_bottom_arrows(html, 'Deck result pages')
        self.assert_bottom_arrows(html, 'Quiz result pages')
        self.assert_bottom_arrows(html, 'Collection result pages')
        next_search = re.search(r'<a[^>]*rel="next"[^>]*>', html, re.S).group(0)
        self.assertIn('deck_page=2', next_search)
        self.assertIn('q=Batch4', next_search)
        self.assertNotIn('Search result pages', html)

        for path, selector, label in (
            ('/saved', 'public-deck-preview-card', 'Saved deck pages'),
            ('/saved-quizzes', 'public-deck-preview-card', 'Saved quiz pages'),
        ):
            with self.subTest(path=path):
                first = self.client.get(path)
                self.assertEqual(first.status_code, 200)
                html = first.get_data(as_text=True)
                self.assertIn('on this page', html)
                self.assertEqual(html.count(selector), 10)
                self.assert_bottom_arrows(html, label)
                second = self.client.get(f'{path}?page=2')
                self.assertEqual(second.status_code, 200)
                html = second.get_data(as_text=True)
                self.assertEqual(html.count(selector), 2)
                self.assert_bottom_arrows(
                    html, label, next_page=False, prev_page=True,
                )

        library = self.client.get('/library/decks')
        self.assertEqual(library.status_code, 200)
        html = library.get_data(as_text=True)
        self.assertEqual(html.count('class="public-card'), 10)
        self.assert_bottom_arrows(html, 'Library pages')

        creator = self.client.get('/creators/batch4-creator')
        self.assertEqual(creator.status_code, 200)
        html = creator.get_data(as_text=True)
        self.assertEqual(html.count('public-deck-preview-card'), 30)
        self.assertEqual(html.count('Batch4 Profile Quiz'), 10)
        self.assertEqual(html.count('Batch4 Profile Collection'), 10)
        for label in ('Public deck pages', 'Public quiz pages', 'Public collection pages'):
            self.assert_bottom_arrows(html, label)
        self.assertIn('deck_page=2', html)
        self.assertIn('quiz_page=2', html)
        self.assertIn('collection_page=2', html)

        second_creator = self.client.get(
            '/creators/batch4-creator?deck_page=2&quiz_page=2&collection_page=2',
        )
        self.assertEqual(second_creator.status_code, 200)
        html = second_creator.get_data(as_text=True)
        self.assertEqual(html.count('public-deck-preview-card'), 6)
        self.assertEqual(html.count('Batch4 Profile Quiz'), 2)
        self.assertEqual(html.count('Batch4 Profile Collection'), 2)
        for label in ('Public deck pages', 'Public quiz pages', 'Public collection pages'):
            self.assert_bottom_arrows(html, label, next_page=False, prev_page=True)


if __name__ == '__main__':
    import unittest

    unittest.main()
