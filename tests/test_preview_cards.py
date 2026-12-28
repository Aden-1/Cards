"""Regression coverage for shared public deck, quiz, and collection previews."""

from pathlib import Path
import re

from models import (
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    DeckRating,
    Quiz,
    QuizFavorite,
    QuizQuestion,
    QuizRating,
    db,
)
from services import add_card, create_deck, create_user
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent


class PublicPreviewCardTests(CardsTestCase):
    def preview_for(self, html, title):
        previews = re.findall(
            r'<article class="public-card public-deck-preview-card">.*?</article>',
            html,
            re.S,
        )
        for preview in previews:
            if title in preview:
                return preview
        self.fail(f'Preview not found for {title!r}')

    def test_homepage_featured_collection_shows_tags_rating_and_deck_count(self):
        with self.app.app_context():
            owner = create_user('preview-home-owner', 'password12345')
            voter = create_user('preview-home-voter', 'password12345')
            deck = create_deck(
                owner.user_id, 'Preview Collection Deck',
                detailed_description='A deck inside the collection.',
                tags='Geology', is_public=True,
            )
            add_card(deck.deck_id, 'Rock question', ['Rock answer'])
            collection = CuratedCollection(
                owned_by=owner.user_id,
                title='Space Collection',
                description='Planets and stars.',
                tags='Science, Space',
                is_public=True,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add(CuratedCollectionDeck(
                collection_id=collection.collection_id,
                deck_id=deck.deck_id,
                position=1,
            ))
            db.session.add_all([
                CollectionRating(
                    user_id=owner.user_id, collection_id=collection.collection_id, rating=4,
                ),
                CollectionRating(
                    user_id=voter.user_id, collection_id=collection.collection_id, rating=5,
                ),
                # Deck stars must stay independent of collection stars.
                DeckRating(user_id=voter.user_id, deck_id=deck.deck_id, rating=1),
            ])
            db.session.commit()

        page = self.client.get('/').get_data(as_text=True)
        preview = self.preview_for(page, 'Space Collection')
        self.assertIn('Planets and stars.', preview)
        self.assertIn('>Tags:</span>', preview)
        self.assertIn('href="/search?tag=Science"', preview)
        self.assertIn('href="/search?tag=Space"', preview)
        self.assertIn('aria-label="Collection rating"', preview)
        self.assertIn('<strong>4.5 / 5</strong>', preview)
        self.assertIn('(2)', preview)
        self.assertIn('<strong>1</strong> deck', preview)
        self.assertIn('>View Collection</a>', preview)
        self.assertNotIn('bookmark-icon-button', preview)

    def test_search_quiz_previews_show_independent_bookmark_state_and_tags(self):
        reader_id = self.user_session('preview-search-reader')
        with self.app.app_context():
            owner = create_user('preview-search-owner', 'password12345')
            saved_quiz = Quiz(
                owned_by=owner.user_id,
                title='Orbit Saved Quiz',
                description='A bookmarked quiz.',
                tags='Astronomy, Stars',
                is_public=True,
            )
            rated_quiz = Quiz(
                owned_by=owner.user_id,
                title='Orbit Rated Quiz',
                description='A rated quiz.',
                tags='Physics',
                is_public=True,
            )
            db.session.add_all([saved_quiz, rated_quiz])
            db.session.flush()
            db.session.add_all([
                QuizQuestion(quiz_id=saved_quiz.quiz_id, question='Saved question'),
                QuizQuestion(quiz_id=rated_quiz.quiz_id, question='Rated question'),
                QuizFavorite(user_id=reader_id, quiz_id=saved_quiz.quiz_id),
                QuizRating(user_id=reader_id, quiz_id=rated_quiz.quiz_id, rating=3),
            ])
            db.session.commit()

        page = self.client.get('/search?q=Orbit&kind=quizzes').get_data(as_text=True)
        saved = self.preview_for(page, 'Orbit Saved Quiz')
        rated = self.preview_for(page, 'Orbit Rated Quiz')

        self.assertIn('bookmark-icon-button is-bookmarked', saved)
        self.assertIn('data-saved="true"', saved)
        self.assertIn('data-kind="quiz"', saved)
        self.assertIn('title="Remove this quiz from your bookmarks"', saved)
        self.assertIn('>Tags:</span>', saved)
        self.assertIn('href="/search?tag=Astronomy"', saved)
        self.assertIn('href="/search?tag=Stars"', saved)
        self.assertIn('<strong>1</strong> question', saved)
        self.assertIn('<strong>Not rated</strong>', saved)
        self.assertIn('aria-label="Average public quiz rating"', saved)
        self.assertIn('>Take Quiz</a>', saved)
        self.assertIn('>Preview</a>', saved)

        self.assertIn('data-saved="false"', rated)
        self.assertIn('title="Bookmark this quiz"', rated)
        self.assertIn('href="/search?tag=Physics"', rated)
        self.assertIn('<strong>3.0 / 5</strong>', rated)
        self.assertIn('(1)', rated)
        self.assertNotIn('bookmark-icon-button is-bookmarked', rated)

    def test_saved_quizzes_use_shared_preview_and_animated_remove_bookmark(self):
        reader_id = self.user_session('preview-saved-reader')
        with self.app.app_context():
            owner = create_user('preview-saved-owner', 'password12345')
            quiz = Quiz(
                owned_by=owner.user_id,
                title='Bookmarked Preview Quiz',
                description='Saved for later practice.',
                tags='Algebra, Exam',
                is_public=True,
            )
            db.session.add(quiz)
            db.session.flush()
            db.session.add_all([
                QuizQuestion(quiz_id=quiz.quiz_id, question='First question'),
                QuizQuestion(quiz_id=quiz.quiz_id, question='Second question'),
                QuizFavorite(user_id=reader_id, quiz_id=quiz.quiz_id),
                QuizRating(user_id=reader_id, quiz_id=quiz.quiz_id, rating=4),
                QuizRating(user_id=owner.user_id, quiz_id=quiz.quiz_id, rating=5),
            ])
            db.session.commit()

        page = self.client.get('/saved-quizzes').get_data(as_text=True)
        preview = self.preview_for(page, 'Bookmarked Preview Quiz')
        self.assertIn('public-card public-deck-preview-card', preview)
        self.assertIn('href="/quizzes/bookmarked-preview-quiz"', preview)
        self.assertIn('>Tags:</span>', preview)
        self.assertIn('href="/search?tag=Algebra"', preview)
        self.assertIn('href="/search?tag=Exam"', preview)
        self.assertIn('aria-label="Quiz rating"', preview)
        self.assertIn('<strong>4.5 / 5</strong>', preview)
        self.assertIn('<strong>2</strong> questions', preview)
        self.assertIn('>Saved<', preview)
        self.assertIn('action="/quizzes/favorite"', preview)
        self.assertIn('data-ajax="page"', preview)
        self.assertIn('Remove this quiz from your bookmarks', preview)
        self.assertIn('Saved <time datetime=', preview)
        self.assertIn('class="deck-actions mt-auto"', preview)
        self.assertIn('>View</a>', preview)
        self.assertIn('>Take quiz</a>', preview)

    def test_public_collection_deck_preview_shows_tags_rating_and_card_count(self):
        with self.app.app_context():
            owner = create_user('preview-collection-owner', 'password12345')
            deck = create_deck(
                owner.user_id, 'Collection Preview Deck',
                detailed_description='Shared deck description.',
                tags='Geology, Earth', is_public=True,
            )
            add_card(deck.deck_id, 'First question', ['First answer'])
            add_card(deck.deck_id, 'Second question', ['Second answer'])
            collection = CuratedCollection(
                owned_by=owner.user_id, title='Field Collection', is_public=True,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add_all([
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=deck.deck_id,
                    position=1,
                ),
                DeckRating(user_id=owner.user_id, deck_id=deck.deck_id, rating=4),
            ])
            db.session.commit()
            slug = collection.slug

        page = self.client.get(f'/collections/{slug}').get_data(as_text=True)
        preview = self.preview_for(page, 'Collection Preview Deck')
        self.assertIn('Shared deck description.', preview)
        self.assertIn('>Tags:</span>', preview)
        self.assertIn('href="/search?tag=Geology"', preview)
        self.assertIn('href="/search?tag=Earth"', preview)
        self.assertIn('aria-label="Deck rating"', preview)
        self.assertIn('<strong>4.0 / 5</strong>', preview)
        self.assertIn('(1)', preview)
        self.assertIn('<strong>2</strong> cards', preview)
        self.assertIn('Log in to bookmark this deck', preview)
        self.assertIn('>Copy Deck<', preview)

    def test_preview_macros_and_css_keep_reusable_layout_hooks(self):
        preview_template = (ROOT / 'templates' / '_preview.html').read_text(encoding='utf-8')
        for macro in (
            'macro preview_title', 'macro preview_badges', 'macro preview_rating',
            'macro preview_size', 'macro preview_description', 'macro preview_tags',
            'macro preview_card',
        ):
            self.assertIn(macro, preview_template)

        css = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
        section = css[css.index('/* Unified public preview cards'):]
        for declaration in (
            'flex-direction: column;',
            'max-width: 50%;',
            '.public-deck-preview-tags',
            '.public-deck-preview-badges',
            'overflow-wrap: anywhere;',
            '@media (max-width: 640px)',
            'grid-template-columns: repeat(2, minmax(0, 1fr));',
            'grid-column: 1 / -1;',
            'min-height: 44px;',
        ):
            self.assertIn(declaration, section)


if __name__ == '__main__':
    import unittest
    unittest.main()
