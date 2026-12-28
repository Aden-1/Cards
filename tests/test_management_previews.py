"""Regression coverage for shared previews outside public discovery cards."""

from pathlib import Path
import re

from sqlalchemy import event

from models import (
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckRating,
    DeckShareLink,
    Quiz,
    QuizFavorite,
    QuizQuestion,
    QuizRating,
    QuizShareLink,
    db,
)
from services import (
    add_card,
    create_deck,
    create_user,
    get_collection_preview_state,
    get_public_quiz_preview_state,
    record_mastery_rating,
)
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent


class SharedPreviewSurfacesTests(CardsTestCase):
    def preview_for(self, html, title):
        previews = re.findall(
            r'<article class="[^"]*public-deck-preview-card[^"]*".*?</article>',
            html,
            re.S,
        )
        for preview in previews:
            if title in preview:
                return preview
        self.fail(f'Preview not found for {title!r}')

    def test_management_lists_replace_title_rails_with_shared_preview_cards(self):
        owner = self.user_session('management-preview-owner')
        with self.app.app_context():
            second_deck = create_deck(
                owner, 'Second Managed Deck', is_public=True, sortable=True,
                detailed_description='Second deck details.', tags='Reference',
            )
            deck = create_deck(
                owner, 'Managed Preview Deck',
                detailed_description='Manage this deck.',
                tags='Science, Exam', is_public=True, sortable=False,
            )
            add_card(deck.deck_id, 'Preview question', ['Preview answer'])
            add_card(deck.deck_id, 'Second question', ['Second answer'])
            deck_id = deck.deck_id
            quiz = Quiz(
                owned_by=owner, title='Managed Preview Quiz',
                description='Quiz details.', tags='History, Review', is_public=False,
            )
            db.session.add(quiz)
            db.session.flush()
            db.session.add(QuizQuestion(quiz_id=quiz.quiz_id, question='Quiz question'))
            collection = CuratedCollection(
                owned_by=owner, title='Managed Preview Collection',
                description='Collection details.', tags='Bundle, Exam', is_public=True,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add_all([
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=second_deck.deck_id,
                    position=1,
                ),
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=deck_id,
                    position=2,
                ),
                DeckRating(user_id=owner, deck_id=deck_id, rating=4),
                QuizRating(user_id=owner, quiz_id=quiz.quiz_id, rating=3),
                CollectionRating(
                    user_id=owner, collection_id=collection.collection_id, rating=5,
                ),
            ])
            db.session.commit()
            quiz_id = quiz.quiz_id
            collection_id = collection.collection_id

        decks_page = self.client.get('/edit').get_data(as_text=True)
        deck_preview = self.preview_for(decks_page, 'Managed Preview Deck')
        self.assertIn('deck-card public-deck-preview-card', deck_preview)
        self.assertIn('Manage this deck.', deck_preview)
        self.assertIn('>Tags:</span>', deck_preview)
        self.assertIn('>Science</span>', deck_preview)
        self.assertNotIn('href="/search?tag=Science"', deck_preview)
        self.assertIn('aria-label="Deck rating"', deck_preview)
        self.assertIn('<strong>4.0 / 5</strong>', deck_preview)
        self.assertIn('(1)', deck_preview)
        self.assertIn('<strong>2</strong> cards', deck_preview)
        self.assertIn('>Unordered</span>', deck_preview)
        self.assertIn('>Public</span>', deck_preview)
        self.assertIn(f'href="/edit?deck_id={deck_id}#deck-editor"', deck_preview)
        self.assertIn('action="/decks/duplicate"', deck_preview)
        self.assertIn('action="/delete_deck"', deck_preview)

        quizzes_page = self.client.get('/edit_quiz').get_data(as_text=True)
        quiz_preview = self.preview_for(quizzes_page, 'Managed Preview Quiz')
        self.assertIn('deck-card public-deck-preview-card', quiz_preview)
        self.assertIn('Quiz details.', quiz_preview)
        self.assertIn('>History</span>', quiz_preview)
        self.assertNotIn('href="/search?tag=History"', quiz_preview)
        self.assertIn('aria-label="Quiz rating"', quiz_preview)
        self.assertIn('<strong>3.0 / 5</strong>', quiz_preview)
        self.assertIn('<strong>1</strong> question', quiz_preview)
        self.assertIn('>Private</span>', quiz_preview)
        self.assertIn(f'href="/edit_quiz?quiz_id={quiz_id}#quiz-editor"', quiz_preview)
        self.assertIn('action="/delete_custom_quiz"', quiz_preview)

        collections_page = self.client.get('/collections').get_data(as_text=True)
        collection_preview = self.preview_for(
            collections_page, 'Managed Preview Collection',
        )
        self.assertIn('deck-card public-deck-preview-card', collection_preview)
        self.assertIn('Collection details.', collection_preview)
        self.assertIn('>Bundle</span>', collection_preview)
        self.assertNotIn('href="/search?tag=Bundle"', collection_preview)
        self.assertIn('aria-label="Collection rating"', collection_preview)
        self.assertIn('<strong>5.0 / 5</strong>', collection_preview)
        self.assertIn('<strong>2</strong> decks', collection_preview)
        self.assertIn('>Public</span>', collection_preview)
        self.assertIn(
            f'href="/collections?collection_id={collection_id}"', collection_preview,
        )
        self.assertIn('>Manage</a>', collection_preview)

    def test_creator_profile_and_public_library_render_public_preview_metadata(self):
        viewer = self.user_session('preview-viewer')
        with self.app.app_context():
            owner = create_user('preview-public-owner', 'password12345')
            deck = create_deck(
                owner.user_id, 'Public Preview Deck',
                detailed_description='Public deck details.',
                tags='Biology, Cells', is_public=True, sortable=True,
            )
            add_card(deck.deck_id, 'Cell question', ['Cell answer'])
            add_card(deck.deck_id, 'Second cell question', ['Second answer'])
            quiz = Quiz(
                owned_by=owner.user_id, title='Public Preview Quiz',
                description='Public quiz details.', tags='Chemistry', is_public=True,
            )
            collection = CuratedCollection(
                owned_by=owner.user_id, title='Public Preview Collection',
                description='Public collection details.', tags='Review', is_public=True,
            )
            db.session.add_all([quiz, collection])
            db.session.flush()
            db.session.add_all([
                QuizQuestion(quiz_id=quiz.quiz_id, question='Chemistry question'),
                CuratedCollectionDeck(
                    collection_id=collection.collection_id,
                    deck_id=deck.deck_id,
                    position=1,
                ),
                DeckRating(user_id=viewer, deck_id=deck.deck_id, rating=4),
                QuizRating(user_id=viewer, quiz_id=quiz.quiz_id, rating=5),
                QuizFavorite(user_id=viewer, quiz_id=quiz.quiz_id),
                CollectionRating(
                    user_id=viewer, collection_id=collection.collection_id, rating=3,
                ),
            ])
            db.session.commit()
            deck_slug = deck.slug
            quiz_slug = quiz.slug
            collection_slug = collection.slug
            owner_username = owner.username

        creator_page = self.client.get(f'/creators/{owner_username}').get_data(as_text=True)
        deck_preview = self.preview_for(creator_page, 'Public Preview Deck')
        self.assertIn('href="/search?tag=Biology"', deck_preview)
        self.assertIn('<strong>4.0 / 5</strong>', deck_preview)
        self.assertIn('<strong>2</strong> cards', deck_preview)
        self.assertIn('Public deck details.', deck_preview)

        quiz_preview = self.preview_for(creator_page, 'Public Preview Quiz')
        self.assertIn('href="/search?tag=Chemistry"', quiz_preview)
        self.assertIn('aria-label="Quiz rating"', quiz_preview)
        self.assertIn('<strong>5.0 / 5</strong>', quiz_preview)
        self.assertIn('<strong>1</strong> question', quiz_preview)
        self.assertIn('Public quiz details.', quiz_preview)
        self.assertIn('bookmark-icon-button is-bookmarked', quiz_preview)
        self.assertIn(f'href="/quizzes/{quiz_slug}"', quiz_preview)

        collection_preview = self.preview_for(creator_page, 'Public Preview Collection')
        self.assertIn('href="/search?tag=Review"', collection_preview)
        self.assertIn('aria-label="Collection rating"', collection_preview)
        self.assertIn('<strong>3.0 / 5</strong>', collection_preview)
        self.assertIn('<strong>1</strong> deck', collection_preview)
        self.assertIn('Public collection details.', collection_preview)
        self.assertIn(f'href="/collections/{collection_slug}"', collection_preview)

        library_decks = self.client.get('/library/decks').get_data(as_text=True)
        library_deck = self.preview_for(library_decks, 'Public Preview Deck')
        self.assertIn('href="/search?tag=Biology"', library_deck)
        self.assertIn('<strong>4.0 / 5</strong>', library_deck)
        self.assertIn('<strong>2</strong> cards', library_deck)
        self.assertIn('>Ordered</span>', library_deck)
        self.assertIn(f'href="/decks/{deck_slug}"', library_deck)

        library_quizzes = self.client.get('/library/quizzes').get_data(as_text=True)
        library_quiz = self.preview_for(library_quizzes, 'Public Preview Quiz')
        self.assertIn('href="/search?tag=Chemistry"', library_quiz)
        self.assertIn('<strong>5.0 / 5</strong>', library_quiz)
        self.assertIn('<strong>1</strong> question', library_quiz)
        self.assertIn(f'href="/quizzes/{quiz_slug}"', library_quiz)

        library_collections = self.client.get('/library/collections').get_data(as_text=True)
        library_collection = self.preview_for(
            library_collections, 'Public Preview Collection',
        )
        self.assertIn('href="/search?tag=Review"', library_collection)
        self.assertIn('<strong>3.0 / 5</strong>', library_collection)
        self.assertIn('<strong>1</strong> deck', library_collection)
        self.assertIn(f'href="/collections/{collection_slug}"', library_collection)

    def test_dashboard_cards_keep_progress_and_add_shared_metadata(self):
        owner = self.user_session('dashboard-preview-owner')
        with self.app.app_context():
            deck = create_deck(
                owner, 'Dashboard Preview Deck',
                detailed_description='Dashboard deck description.',
                tags='Spanish, Verbs', is_public=False,
            )
            card = add_card(deck.deck_id, 'Hablar', ['To speak'])
            add_card(deck.deck_id, 'Comer', ['To eat'])
            db.session.add(DeckRating(user_id=owner, deck_id=deck.deck_id, rating=4))
            db.session.commit()
            record_mastery_rating(owner, deck.deck_id, card.card_id, 'understood')

        page = self.client.get('/dashboard').get_data(as_text=True)
        preview = self.preview_for(page, 'Dashboard Preview Deck')
        self.assertIn('dashboard-deck-card', preview)
        self.assertIn('Dashboard deck description.', preview)
        self.assertIn('>Tags:</span>', preview)
        self.assertIn('>Spanish</span>', preview)
        self.assertNotIn('href="/search?tag=Spanish"', preview)
        self.assertIn('aria-label="Deck rating"', preview)
        self.assertIn('<strong>4.0 / 5</strong>', preview)
        self.assertIn('<strong>2</strong> cards', preview)
        self.assertIn('1 mastered', preview)
        self.assertIn('<progress class="dashboard-progress"', preview)
        self.assertIn('>Review Deck</a>', preview)

    def test_picker_and_multiselect_previews_preserve_selection_and_metadata(self):
        owner = self.user_session('picker-preview-owner')
        with self.app.app_context():
            deck = create_deck(
                owner, 'Picker Preview Deck',
                detailed_description='Picker deck description.',
                tags='Study, Practice', is_public=True, sortable=True,
            )
            add_card(deck.deck_id, 'Picker question', ['Picker answer'])
            db.session.add(DeckRating(user_id=owner, deck_id=deck.deck_id, rating=5))
            quiz = Quiz(
                owned_by=owner, title='Picker Preview Quiz',
                description='Picker quiz description.', tags='QuizTag', is_public=False,
            )
            db.session.add(quiz)
            db.session.flush()
            db.session.add(QuizQuestion(quiz_id=quiz.quiz_id, question='Picker quiz question'))
            db.session.add(QuizRating(user_id=owner, quiz_id=quiz.quiz_id, rating=2))
            db.session.commit()
            deck_id = deck.deck_id
            deck_slug = deck.slug

        master_page = self.client.get('/master?browse=decks').get_data(as_text=True)
        master_preview = self.preview_for(master_page, 'Picker Preview Deck')
        self.assertIn('data-picker-preview', master_preview)
        self.assertIn('Picker deck description.', master_preview)
        self.assertIn('>Study</span>', master_preview)
        self.assertNotIn('href="/search?tag=Study"', master_preview)
        self.assertIn('<strong>5.0 / 5</strong>', master_preview)
        self.assertIn('<strong>1</strong> card', master_preview)
        self.assertIn('>Ordered</span>', master_preview)
        self.assertIn(f'href="/decks/{deck_slug}/master?strategy=', master_preview)
        self.assertIn('>Start Mastery</a>', master_preview)

        study_page = self.client.get(
            f'/view?browse=decks&deck_id={deck_id}',
        ).get_data(as_text=True)
        study_preview = self.preview_for(study_page, 'Picker Preview Deck')
        self.assertIn('data-study-card', study_preview)
        self.assertIn('data-picker-preview', study_preview)
        self.assertIn(f'data-deck-slug="{deck_slug}"', study_preview)
        self.assertIn('is-active', study_preview)
        self.assertIn(f'data-study-url="/decks/{deck_slug}/study"', study_preview)
        self.assertIn(f'id="studyDeck{deck_id}"', study_preview)
        self.assertIn('aria-label="Select Picker Preview Deck"', study_preview)
        self.assertIn(f'<label class="form-check-label" for="studyDeck{deck_id}">Select</label>', study_preview)
        self.assertIn(' checked>', study_preview)
        self.assertIn('Picker deck description.', study_preview)
        self.assertIn('<strong>5.0 / 5</strong>', study_preview)
        self.assertIn('<strong>1</strong> card', study_preview)
        self.assertIn(f'href="/decks/{deck_slug}/study">Study this deck</a>', study_preview)
        label = re.search(r'<label[^>]*>.*?</label>', study_preview, re.S).group(0)
        self.assertNotIn('<a ', label)
        self.assertNotIn('<form', label)

        quiz_page = self.client.get('/quiz?browse=quizzes').get_data(as_text=True)
        quiz_preview = self.preview_for(quiz_page, 'Picker Preview Quiz')
        self.assertIn('data-picker-preview', quiz_preview)
        self.assertIn('Picker quiz description.', quiz_preview)
        self.assertIn('>QuizTag</span>', quiz_preview)
        self.assertNotIn('href="/search?tag=QuizTag"', quiz_preview)
        self.assertIn('aria-label="Quiz rating"', quiz_preview)
        self.assertIn('<strong>2.0 / 5</strong>', quiz_preview)
        self.assertIn('<strong>1</strong> question', quiz_preview)
        self.assertIn('>Private</span>', quiz_preview)
        self.assertIn('>Start quiz</a>', quiz_preview)

    def test_preview_state_helpers_batch_ratings_in_one_statement_each(self):
        with self.app.app_context():
            owner = create_user('preview-batch-owner', 'password12345')
            deck = create_deck(owner.user_id, 'Batched Preview Deck', is_public=True)
            quizzes = []
            collections = []
            for index in range(12):
                quiz = Quiz(
                    owned_by=owner.user_id, title=f'Batch Preview Quiz {index:02d}',
                    is_public=True,
                )
                collection = CuratedCollection(
                    owned_by=owner.user_id, title=f'Batch Preview Collection {index:02d}',
                    is_public=True,
                )
                db.session.add_all([quiz, collection])
                db.session.flush()
                db.session.add_all([
                    QuizQuestion(quiz_id=quiz.quiz_id, question='Question'),
                    QuizRating(user_id=owner.user_id, quiz_id=quiz.quiz_id, rating=4),
                    CuratedCollectionDeck(
                        collection_id=collection.collection_id,
                        deck_id=deck.deck_id,
                        position=1,
                    ),
                    CollectionRating(
                        user_id=owner.user_id,
                        collection_id=collection.collection_id,
                        rating=5,
                    ),
                ])
                quizzes.append(quiz)
                collections.append(collection)
            db.session.add(QuizFavorite(user_id=owner.user_id, quiz_id=quizzes[0].quiz_id))
            db.session.commit()
            user_id = owner.user_id
            quiz_ids = [quiz.quiz_id for quiz in quizzes]
            collection_ids = [collection.collection_id for collection in collections]

            statements = []

            def record(*args):
                if args[2].lstrip().upper().startswith('SELECT '):
                    statements.append(args[2])

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                quiz_state = get_public_quiz_preview_state(quiz_ids, user_id)
                collection_state = get_collection_preview_state(collection_ids)
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

            self.assertEqual(len(statements), 2, statements)
            self.assertEqual(len(quiz_state), 12)
            self.assertEqual(quiz_state[quiz_ids[0]]['question_count'], 1)
            self.assertEqual(quiz_state[quiz_ids[0]]['rating_count'], 1)
            self.assertEqual(quiz_state[quiz_ids[0]]['average_rating'], 4.0)
            self.assertTrue(quiz_state[quiz_ids[0]]['is_favorite'])
            self.assertFalse(quiz_state[quiz_ids[1]]['is_favorite'])
            self.assertEqual(len(collection_state), 12)
            self.assertEqual(collection_state[collection_ids[0]]['deck_count'], 1)
            self.assertEqual(collection_state[collection_ids[0]]['rating_count'], 1)
            self.assertEqual(collection_state[collection_ids[0]]['average_rating'], 5.0)

    def test_empty_browse_pages_enrich_selected_cards_and_skip_unrendered_helpers(self):
        viewer = self.user_session('empty-browse-viewer')
        with self.app.app_context():
            owner = create_user('empty-browse-owner', 'password12345')
            deck = create_deck(
                owner.user_id, 'Empty Browse Deck',
                detailed_description='Selected deck details.',
                tags='Selected', is_public=True,
            )
            add_card(deck.deck_id, 'Selected question', ['Selected answer'])
            quiz = Quiz(
                owned_by=owner.user_id, title='Empty Browse Quiz',
                description='Selected quiz details.', tags='SelectedQuiz',
                is_public=True,
            )
            db.session.add(quiz)
            db.session.flush()
            db.session.add_all([
                QuizQuestion(quiz_id=quiz.quiz_id, question='Selected quiz question'),
                DeckRating(user_id=owner.user_id, deck_id=deck.deck_id, rating=4),
                QuizRating(user_id=owner.user_id, quiz_id=quiz.quiz_id, rating=5),
            ])
            db.session.commit()
            deck_id, quiz_id = deck.deck_id, quiz.quiz_id

        deck_page = self.client.get(
            f'/view?browse=decks&deck_id={deck_id}',
        ).get_data(as_text=True)
        deck_preview = self.preview_for(deck_page, 'Empty Browse Deck')
        self.assertIn('aria-label="Deck rating"', deck_preview)
        self.assertIn('<strong>4.0 / 5</strong>', deck_preview)
        self.assertIn('<strong>1</strong> card', deck_preview)
        self.assertIn('Selected deck details.', deck_preview)

        quiz_page = self.client.get(
            f'/quiz?browse=quizzes&quiz_source=custom:{quiz_id}',
        ).get_data(as_text=True)
        quiz_preview = self.preview_for(quiz_page, 'Empty Browse Quiz')
        self.assertIn('aria-label="Quiz rating"', quiz_preview)
        self.assertIn('<strong>5.0 / 5</strong>', quiz_preview)
        self.assertIn('<strong>1</strong> question', quiz_preview)
        self.assertIn('Selected quiz details.', quiz_preview)
        self.assertIn('>Selected<', quiz_preview)

        with self.app.app_context():
            from cards.routes import _include_selected_deck, _include_selected_quiz

            db.session.remove()
            loaded_deck = db.session.get(Deck, deck_id)
            loaded_quiz = db.session.get(Quiz, quiz_id)
            statements = []

            def record(*args):
                if args[2].lstrip().upper().startswith('SELECT '):
                    statements.append(args[2])

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                self.assertEqual(
                    _include_selected_deck(
                        [], loaded_deck, viewer, render_list=False,
                    ),
                    [],
                )
                self.assertEqual(
                    _include_selected_quiz([], loaded_quiz, render_list=False),
                    [],
                )
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)
            self.assertEqual(statements, [])

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                deck_items = _include_selected_deck(
                    [], loaded_deck, viewer, render_list=True,
                )
                quiz_items = _include_selected_quiz(
                    [], loaded_quiz, render_list=True,
                )
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)
            self.assertEqual(deck_items[0]['card_count'], 1)
            self.assertEqual(deck_items[0]['rating_count'], 1)
            self.assertEqual(deck_items[0]['average_rating'], 4.0)
            self.assertEqual(quiz_items[0].question_count, 1)
            self.assertEqual(quiz_items[0].rating_count, 1)
            self.assertEqual(quiz_items[0].average_rating, 5.0)
            self.assertEqual(len(statements), 2)

    def test_private_share_link_browse_previews_hide_aggregate_ratings(self):
        viewer = self.user_session('share-link-viewer')
        with self.app.app_context():
            owner = create_user('share-link-owner', 'password12345')
            deck = create_deck(owner.user_id, 'Private Share Deck', is_public=False)
            add_card(deck.deck_id, 'Private share question', ['Private share answer'])
            quiz = Quiz(owned_by=owner.user_id, title='Private Share Quiz', is_public=False)
            db.session.add(quiz)
            db.session.flush()
            db.session.add_all([
                QuizQuestion(quiz_id=quiz.quiz_id, question='Private quiz question'),
                DeckRating(user_id=owner.user_id, deck_id=deck.deck_id, rating=5),
                DeckRating(user_id=viewer, deck_id=deck.deck_id, rating=4),
                QuizRating(user_id=owner.user_id, quiz_id=quiz.quiz_id, rating=5),
                QuizRating(user_id=viewer, quiz_id=quiz.quiz_id, rating=4),
                DeckShareLink(
                    token='private-deck-share-token',
                    deck_id=deck.deck_id,
                    permission='view',
                ),
                QuizShareLink(
                    token='private-quiz-share-token',
                    quiz_id=quiz.quiz_id,
                    permission='view',
                ),
            ])
            db.session.commit()
            deck_id, quiz_id = deck.deck_id, quiz.quiz_id

        deck_page = self.client.get(
            f'/view?browse=decks&deck_id={deck_id}&share_token=private-deck-share-token',
        ).get_data(as_text=True)
        deck_preview = self.preview_for(deck_page, 'Private Share Deck')
        self.assertIn('<strong>1</strong> card', deck_preview)
        self.assertIn('<strong>Not rated</strong>', deck_preview)
        self.assertNotIn('4.5 / 5', deck_preview)
        self.assertNotIn('(2)', deck_preview)

        quiz_page = self.client.get(
            f'/quiz?browse=quizzes&quiz_source=custom:{quiz_id}'
            '&quiz_share_token=private-quiz-share-token',
        ).get_data(as_text=True)
        quiz_preview = self.preview_for(quiz_page, 'Private Share Quiz')
        self.assertIn('<strong>1</strong> question', quiz_preview)
        self.assertIn('<strong>Not rated</strong>', quiz_preview)
        self.assertNotIn('4.5 / 5', quiz_preview)
        self.assertNotIn('(2)', quiz_preview)

    def test_shared_preview_css_additions_stay_scoped_and_mobile_friendly(self):
        app_css = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
        section = app_css[app_css.index('/* Reuse the shared preview shell'):]
        self.assertIn('main[data-page="dashboard"] .dashboard-preview-progress', section)
        self.assertIn('.public-deck-preview-card', section)
        self.assertIn('min-width: 0;', section)
        self.assertIn('@media (max-width: 640px)', section)
        self.assertIn('.public-deck-preview-actions > .deck-actions > :only-child', section)
        learning_css = (ROOT / 'static' / 'learning.css').read_text(encoding='utf-8')
        picker_section = learning_css[
            learning_css.index('/* Shared preview metadata on visual picker cards'):]
        self.assertIn('.study-picker-card .study-picker-select', learning_css)
        self.assertIn('min-height: 44px;', picker_section)
        self.assertIn('@media (max-width: 430px)', picker_section)


if __name__ == '__main__':
    import unittest
    unittest.main()
