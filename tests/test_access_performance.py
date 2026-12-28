"""Production-oriented access performance regression coverage."""

# The shared fixture intentionally exports the production test dependency surface.
# ruff: noqa: F403, F405
from pathlib import Path

from tests.production_support import *
from models import CuratedCollection, CuratedCollectionDeck, DeckFavorite, DeckRating, QuizFavorite, QuizRating
from services import get_dashboard_data


class AccessPerformanceTests(ProductionTestCase):
    def test_signed_in_query_counts_stay_bounded(self):
        # A quiz picker with several decks should not refresh each row after commit.
        with cards_app.app.app_context():
            uid = cards_app.create_user('practice_owner', 'password12345').user_id
            deck = cards_app.create_deck(uid, 'Cell division', sortable=True, is_public=True)
            did = deck.deck_id
            for i in range(8):
                cards_app.add_card(did, f'Term {i}', [f'Definition {i}'])
                cards_app.create_deck(uid, f'Other deck {i}')

        self._login_session(uid)
        timings = cards_app.app.extensions['performance']
        for path, endpoint, limit in [
            ('/dashboard', 'dashboard', 4),
            ('/statistics', 'statistics', 2),
            ('/decks/cell-division/master', 'master', 8),
            ('/decks/cell-division/match', 'match', 5),
            (f'/edit?deck_id={did}', 'edit', 6),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
                count = timings.samples[endpoint][-1].queries
                # The first statement still checks the signed-in account.
                self.assertGreater(count, 0)
                self.assertLessEqual(count, limit)

        self.assertEqual(self._start_quiz(f'deck:{did}').status_code, 200)
        self.assertLessEqual(timings.samples['start_quiz'][-1].queries, 13)

    def test_dashboard_summary_is_narrow_and_enriches_only_selected_decks(self):
        with cards_app.app.app_context():
            uid = cards_app.create_user('dashboard_summary_owner', 'password12345').user_id
            for index in range(8):
                cards_app.create_deck(
                    uid,
                    f'Summary deck {index:02d}',
                    detailed_description=f'Dashboard detail {index}',
                    tags='dashboard-tag',
                )
            statements = []

            def record_statement(*args):
                statements.append(args[2])

            event.listen(db.engine, 'before_cursor_execute', record_statement)
            try:
                dashboard = get_dashboard_data(uid)
            finally:
                event.remove(db.engine, 'before_cursor_execute', record_statement)

        self.assertEqual(len(statements), 2)
        self.assertEqual(len(dashboard['decks']), 6)
        self.assertEqual(dashboard['stats']['deck_count'], 8)
        self.assertNotIn('detailed_description', statements[0].lower())
        self.assertNotIn('deck_rating', statements[0].lower())
        self.assertIn('detailed_description', statements[1].lower())
        self.assertIn('deck_rating', statements[1].lower())

    def test_guest_practice_rechecks_access_on_each_visit(self):
        with cards_app.app.app_context():
            uid = cards_app.create_user('practice_access', 'password12345').user_id
            deck = cards_app.create_deck(uid, 'Public practice', is_public=True)
            did = deck.deck_id
            cards_app.add_card(did, 'Visible prompt', ['Answer'])

        for mode in ('study', 'match'):
            page = self.client.get(f'/decks/public-practice/{mode}')
            self.assertIn(b'Visible prompt', page.data)

        # A previous successful visit cannot grant access to a hidden deck.
        for public, suspended in [(False, False), (True, True)]:
            with cards_app.app.app_context():
                deck = db.session.get(Deck, did)
                deck.is_public, deck.is_suspended = public, suspended
                db.session.commit()
            for mode in ('study', 'match'):
                denied = self.client.get(f'/decks/public-practice/{mode}')
                self.assertEqual(denied.status_code, 404)
                self.assertNotIn(b'Visible prompt', denied.data)

    def test_study_and_public_pages_reuse_loaded_records(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user('public_owner', 'password12345')
            deck = cards_app.create_deck(owner.user_id, 'Study budget', is_public=True)
            cards_app.add_card(deck.deck_id, 'Question', ['Answer'])
            db.session.add(DeckRating(user_id=owner.user_id, deck_id=deck.deck_id, rating=4))
            db.session.add(DeckFavorite(user_id=owner.user_id, deck_id=deck.deck_id))
            db.session.commit()
            owner_id, slug = owner.user_id, deck.slug
            engine = db.engine

        # Only the requested deck is needed. Cards and answers arrive together.
        statements = []
        def record(_conn, _cursor, sql, *_args):
            if sql.lstrip().upper().startswith('SELECT'):
                statements.append(sql)

        event.listen(engine, 'before_cursor_execute', record)
        self.addCleanup(event.remove, engine, 'before_cursor_execute', record)
        response = self.client.get(f'/decks/{slug}/study')
        self.assertIn(b'Question', response.data)
        self.assertEqual(len(statements), 2)

        statements.clear()
        match = self.client.get(f'/decks/{slug}/match')
        self.assertIn(b'Question', match.data)
        self.assertEqual(len(statements), 2)

        # A guest should not need a separate creator lookup.
        statements.clear()
        guest = self.client.get(f'/decks/{slug}')
        self.assertIn(b'public_owner', guest.data)
        self.assertEqual(len(statements), 2, statements)

        self._login_session(owner_id)
        statements.clear()
        response = self.client.get(f'/decks/{slug}')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'4.0', response.data)
        # The account check remains separate from the public deck and cards.
        self.assertEqual(len(statements), 3, statements)

    def test_quiz_preview_keeps_personal_choices_separate(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user('quiz_publisher', 'password12345')
            reader = cards_app.create_user('quiz_visitor', 'password12345')
            quiz = Quiz(owned_by=owner.user_id, title='Geography practice', is_public=True)
            quiz.questions.append(QuizQuestion(
                question='Capital of France?', explanation='Hidden solution',
                options=[QuizOption(text='Paris', is_correct=True)],
            ))
            db.session.add(quiz)
            db.session.flush()
            db.session.add_all([
                QuizRating(user_id=owner.user_id, quiz_id=quiz.quiz_id, rating=2),
                QuizRating(user_id=reader.user_id, quiz_id=quiz.quiz_id, rating=4),
                QuizFavorite(user_id=reader.user_id, quiz_id=quiz.quiz_id),
            ])
            db.session.commit()
            owner_id, reader_id = owner.user_id, reader.user_id
            path = f'/quizzes/{quiz.slug}'
            engine = db.engine

        # Guests see an average and the options, without fetching answer keys.
        statements = []
        def capture(_conn, _cursor, sql, *_args):
            statements.append(sql)

        event.listen(engine, 'before_cursor_execute', capture)
        try:
            guest = self.client.get(path)
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
        self.assertEqual(len(statements), 2)
        self.assertNotIn('is_correct', ' '.join(statements))
        self.assertNotIn('explanation', ' '.join(statements))
        self.assertIn(b'Paris', guest.data)
        self.assertIn(b'3.0 / 5', guest.data)
        self.assertNotIn(b'aria-pressed="true"', guest.data)

        for uid, saved, score in [(reader_id, 'true', 4), (owner_id, 'false', 2)]:
            self._login_session(uid)
            response = self.client.get(path)
            self.assertIn(f'data-saved="{saved}"'.encode(), response.data)
            self.assertRegex(response.data, rb'value="%d"[^>]+aria-pressed="true"' % score)
            self.assertIn(b'3.0 / 5', response.data)

    def test_public_deck_preview_state_uses_constant_query_budget(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user('preview_state_owner', 'password12345')
            reader = cards_app.create_user('preview_state_reader', 'password12345')
            decks = [
                Deck(
                    owned_by=owner.user_id,
                    description=f'Preview State {index:02d}',
                    is_public=True,
                )
                for index in range(20)
            ]
            db.session.add_all(decks)
            db.session.flush()
            for deck in decks:
                db.session.add(Card(
                    deck_id=deck.deck_id, question='Question', position=1,
                ))
                db.session.add_all([
                    DeckRating(
                        user_id=owner.user_id, deck_id=deck.deck_id, rating=5,
                    ),
                    DeckRating(
                        user_id=reader.user_id, deck_id=deck.deck_id, rating=3,
                    ),
                    DeckFavorite(user_id=reader.user_id, deck_id=deck.deck_id),
                ])
            db.session.commit()
            deck_ids = [deck.deck_id for deck in decks]
            reader_id = reader.user_id
            db.session.remove()

            statements = []

            def record_statement(
                _conn, _cursor, statement, _parameters, _context, _executemany,
            ):
                if statement.lstrip().upper().startswith('SELECT '):
                    statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record_statement)
            try:
                state = cards_app.get_public_deck_preview_state(
                    deck_ids, reader_id,
                )
            finally:
                event.remove(db.engine, 'before_cursor_execute', record_statement)

        self.assertEqual(len(state), 20)
        self.assertEqual(len(statements), 1)
        self.assertTrue(all(item['card_count'] == 1 for item in state.values()))
        self.assertTrue(all(item['average_rating'] == 4.0 for item in state.values()))
        self.assertTrue(all(item['rating_count'] == 2 for item in state.values()))
        self.assertTrue(all(item['is_favorite'] for item in state.values()))

    def test_saved_quiz_question_counts_use_a_constant_query_budget(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user('saved_quiz_owner', 'password12345')
            reader = cards_app.create_user('saved_quiz_reader', 'password12345')
            quizzes = [
                Quiz(
                    owned_by=owner.user_id,
                    title=f'Saved Quiz {index:02d}',
                    is_public=True,
                )
                for index in range(20)
            ]
            db.session.add_all(quizzes)
            db.session.flush()
            questions = [
                QuizQuestion(
                    quiz_id=quiz.quiz_id,
                    question=f'Question {index}',
                    type='dynamic',
                )
                for index, quiz in enumerate(quizzes)
            ]
            db.session.add_all(questions)
            db.session.flush()
            db.session.add_all([
                QuizFavorite(user_id=reader.user_id, quiz_id=quiz.quiz_id)
                for quiz in quizzes
            ])
            db.session.commit()
            reader_id = reader.user_id
            db.session.remove()

            statements = []

            def record_statement(
                _conn, _cursor, statement, _parameters, _context, _executemany
            ):
                if statement.lstrip().upper().startswith('SELECT '):
                    statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record_statement)
            try:
                self._login_session(reader_id)
                response = self.client.get('/saved-quizzes')
            finally:
                event.remove(db.engine, 'before_cursor_execute', record_statement)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b'<strong>1</strong> question'), 10)
        self.assertLessEqual(len(statements), 6, statements)
        self.assertEqual(
            sum('from quiz_favorite' in statement.lower() for statement in statements),
            1,
        )
        self.assertFalse(any(
            statement.lstrip().lower().startswith('select quiz_question')
            for statement in statements
        ))

    def test_learn_pages_list_only_owned_decks_but_allow_direct_public_links(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user(
                "learn_owner", "password12345", email="learn-owner@example.test"
            )
            other = cards_app.create_user(
                "learn_other", "password12345", email="learn-other@example.test"
            )
            cards_app.create_deck(owner.user_id, "Owned Learn Deck", sortable=True)
            public = cards_app.create_deck(
                other.user_id, "Public Direct Deck", sortable=True, is_public=True
            )
            private = cards_app.create_deck(other.user_id, "Foreign Private Deck", sortable=True)
            public_card = Card(
                deck_id=public.deck_id, question="Public direct question?", position=1
            )
            db.session.add(public_card)
            db.session.flush()
            db.session.add(CardAnswer(card_id=public_card.card_id, answer="Public answer"))
            db.session.commit()
            owner_id = owner.user_id
            public_id = public.deck_id
            private_id = private.deck_id

        self._login_session(owner_id)
        for path in ("/view", "/match", "/reorder", "/master", "/quiz"):
            page = self.client.get(path).get_data(as_text=True)
            self.assertIn("Owned Learn Deck", page, path)
            self.assertNotIn("Public Direct Deck", page, path)
            self.assertNotIn("Foreign Private Deck", page, path)

        direct_public_page = self.client.get(f"/view?deck_id={public_id}", follow_redirects=True).get_data(as_text=True)
        blocked_private_page = self.client.get(f"/view?deck_id={private_id}", follow_redirects=True).get_data(as_text=True)
        legacy_public_detail = self.client.get(
            f"/public_deck?deck_id={public_id}", follow_redirects=False
        )
        public_detail_page = self.client.get(legacy_public_detail.headers["Location"]).get_data(
            as_text=True
        )

        self.assertIn("Public Direct Deck", direct_public_page)
        self.assertNotIn("Foreign Private Deck", blocked_private_page)
        self.assertEqual(legacy_public_detail.status_code, 301)
        self.assertIn("Public Direct Deck", public_detail_page)

        with self.client.session_transaction() as current_session:
            current_session.clear()
        guest_learn_page = self.client.get("/view").get_data(as_text=True)
        self.assertNotIn("Public Direct Deck", guest_learn_page)

    def test_deck_page_is_capped_stable_and_uses_a_constant_query_count(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user(
                "paged_owner", "password12345", email="paged-owner@example.test"
            )
            db.session.add_all(
                [
                    Deck(owned_by=owner.user_id, description=f"Deck {index:03d}")
                    for index in range(61)
                ]
            )
            db.session.commit()
            owner_id = owner.user_id
            statements = []

            def record_statement(*args):
                statements.append(args[2].strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                page = cards_app.get_user_decks_page(owner_id, page=2, per_page=500)
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)

            self.assertEqual(page["per_page"], 50)
            self.assertEqual(
                [deck.description for deck in page["items"]],
                [f"Deck {index:03d}" for index in range(50, 61)],
            )
            self.assertTrue(page["has_prev"])
            self.assertFalse(page["has_next"])
            self.assertLessEqual(len(statements), 2)
            self.assertIn("LIMIT", statements[0])

            self._login_session(owner_id)
            response_text = self.client.get("/edit?page=2&page_size=500").get_data(as_text=True)
            self.assertIn("Deck 050", response_text)
            self.assertNotIn("Deck 000", response_text)
            self.assertIn('aria-label="Deck pages"', response_text)
            self.assertIn("Previous page", response_text)

    def test_fifteen_minute_homepage_rotation_wraps_and_skips_inactive_creators(self):
        from cards.services.core import _load_homepage_selection

        with cards_app.app.app_context():
            owner = cards_app.create_user('rotation_owner', 'password12345')
            decks = [Deck(owned_by=owner.user_id, description=str(i), is_public=True, is_featured=True)
                     for i in range(4)]
            db.session.add_all(decks)
            db.session.commit()
            # Start at the last featured deck and wrap back to the first two.
            selection = _load_homepage_selection(3, 0, 1)
            self.assertEqual(selection['decks'], [decks[i].deck_id for i in (3, 0, 1)])
            owner.is_active = False
            db.session.commit()
            self.assertEqual(_load_homepage_selection(3, 0, 1)['decks'], [])

    def test_all_featured_rows_rotate_together_without_more_round_trips(self):
        app = cards_app.app
        self.addCleanup(app.extensions.pop, 'cards_homepage', None)
        with app.app_context(), mock.patch.dict(app.config, HOMEPAGE_CACHE_SECONDS=1800):
            uid = cards_app.create_user('homepage_rotation', 'password12345').user_id
            for i in range(6):
                deck = Deck(owned_by=uid, description=f'Deck {i}', is_public=True, is_featured=True)
                quiz = Quiz(owned_by=uid, title=f'Quiz {i}', is_public=True,
                            questions=[QuizQuestion(question='Question')])
                collection = CuratedCollection(owned_by=uid, title=f'Collection {i}', is_public=True,
                                               entries=[CuratedCollectionDeck(deck=deck)])
                db.session.add_all([deck, quiz, collection])
            db.session.commit()

            # A fifteen-minute boundary invalidates even an unexpired selection.
            with mock.patch('cards.services.core.time.time', return_value=899):
                first = cards_app.get_homepage_public_data()
                self.assertEqual(first['featured_until'], 900)
            with mock.patch('cards.services.core.time.time', return_value=900):
                second = cards_app.get_homepage_public_data()
                self.assertEqual(second['featured_until'], 1800)
                for key in ('featured_decks', 'featured_quizzes', 'featured_collections'):
                    before = {item['slug'] for item in first[key]}
                    after = {item['slug'] for item in second[key]}
                    self.assertEqual(len(before), 3)
                    self.assertEqual(len(after), 3)
                    self.assertTrue(before.isdisjoint(after))
                page = self.client.get('/')
                self.assertIn(b'data-until="1800"', page.data)
                self.assertEqual(page.data.count(b'public-deck-preview-card'), 9)
                self.assertLess(page.data.index(b'featuredDecks'), page.data.index(b'featuredQuizzes'))
                self.assertLess(page.data.index(b'featuredQuizzes'), page.data.index(b'featuredCollections'))
                self.assertEqual(app.extensions['performance'].samples['index'][-1].queries, 1)

    def test_homepage_cache_respects_shorter_configured_ttl_before_slot_boundary(self):
        app = cards_app.app
        self.addCleanup(app.extensions.pop, 'cards_homepage', None)
        with app.app_context(), mock.patch.dict(app.config, HOMEPAGE_CACHE_SECONDS=120):
            owner = cards_app.create_user('homepage_short_cache', 'password12345')
            db.session.add(Deck(
                owned_by=owner.user_id, description='First', is_public=True, is_featured=True,
            ))
            db.session.commit()

            with mock.patch('cards.services.core.time.time', return_value=100), \
                    mock.patch('cards.services.core.time.monotonic', return_value=1000):
                first = cards_app.get_homepage_public_data(featured_limit=3, tag_limit=0)
                self.assertEqual(first['featured_until'], 900)
                self.assertEqual([item['description'] for item in first['featured_decks']], ['First'])

            db.session.add(Deck(
                owned_by=owner.user_id, description='Second', is_public=True, is_featured=True,
            ))
            db.session.commit()
            with mock.patch('cards.services.core.time.time', return_value=100), \
                    mock.patch('cards.services.core.time.monotonic', return_value=1119):
                cached = cards_app.get_homepage_public_data(featured_limit=3, tag_limit=0)
                self.assertEqual([item['description'] for item in cached['featured_decks']], ['First'])
            with mock.patch('cards.services.core.time.time', return_value=100), \
                    mock.patch('cards.services.core.time.monotonic', return_value=1120):
                refreshed = cards_app.get_homepage_public_data(featured_limit=3, tag_limit=0)
                self.assertEqual(
                    {item['description'] for item in refreshed['featured_decks']},
                    {'First', 'Second'},
                )

    def test_open_homepage_tab_waits_for_visibility_before_refreshing_featured_rows(self):
        script = (
            Path(__file__).resolve().parents[1] / 'static' / 'app.js'
        ).read_text(encoding='utf-8')
        start = script.index('function scheduleFeatured(main)')
        end = script.index('\n  document.addEventListener(', start)
        refresh = script[start:end]

        self.assertIn('!section.contains(document.activeElement)', refresh)
        self.assertIn("next.dataset.until !== section.dataset.until", refresh)
        self.assertIn("doc.querySelector('main')?.dataset.token === main.dataset.token", refresh)
        self.assertIn('Math.min(900000, deadline - Date.now() + 500)', refresh)
        self.assertIn('visibilitychange', refresh)
        self.assertIn('if (document.hidden)', refresh)

    def test_cached_quizzes_and_collections_recheck_publication_and_bookmarks(self):
        app = cards_app.app
        self.addCleanup(app.extensions.pop, 'cards_homepage', None)
        with app.app_context(), mock.patch.dict(app.config, HOMEPAGE_CACHE_SECONDS=300):
            uid = cards_app.create_user('homepage_publisher', 'password12345').user_id
            deck = Deck(owned_by=uid, description='Shared deck', is_public=True)
            hidden = Deck(owned_by=uid, description='Hidden deck', is_public=False)
            collection = CuratedCollection(owned_by=uid, title='Mixed collection', is_public=True,
                entries=[CuratedCollectionDeck(deck=deck), CuratedCollectionDeck(deck=hidden)])
            quiz = Quiz(owned_by=uid, title='Shared quiz', is_public=True,
                        questions=[QuizQuestion(question='Visible question')])
            db.session.add_all([collection, quiz])
            db.session.flush()
            db.session.add_all([QuizFavorite(user_id=uid, quiz_id=quiz.quiz_id),
                                QuizRating(user_id=uid, quiz_id=quiz.quiz_id, rating=4)])
            db.session.commit()
            personal = cards_app.get_homepage_public_data(user_id=uid)
            self.assertTrue(personal['featured_quizzes'][0]['is_favorite'])
            guest = cards_app.get_homepage_public_data()
            self.assertFalse(guest['featured_quizzes'][0]['is_favorite'])
            self.assertEqual(guest['featured_quizzes'][0]['average_rating'], 4)
            self.assertEqual(guest['featured_collections'][0]['count'], 1)

            # Cached IDs must not reveal a new private title or a hidden member.
            quiz.is_suspended = True
            deck.is_public = False
            db.session.commit()
            after = cards_app.get_homepage_public_data()
            self.assertEqual(after['featured_quizzes'], [])
            self.assertEqual(after['featured_collections'], [])

    def test_homepage_cache_keeps_visibility_and_bookmarks_live(self):
        app = cards_app.app
        self.addCleanup(app.extensions.pop, 'cards_homepage', None)
        with app.app_context(), mock.patch.dict(app.config, HOMEPAGE_CACHE_SECONDS=300):
            owner = cards_app.create_user('home_cache_owner', 'password12345')
            deck = cards_app.create_deck(owner.user_id, 'Cache example', is_public=True,
                                         is_featured=True, tags='distinctive')
            db.session.add(DeckFavorite(user_id=owner.user_id, deck_id=deck.deck_id))
            db.session.commit()
            deck_id, owner_id = deck.deck_id, owner.user_id
            first = cards_app.get_homepage_public_data(user_id=owner_id)
            self.assertTrue(first['deck_preview_state'][deck_id]['is_favorite'])
            self.assertTrue(first['featured_tags'])

            # A second visitor should pay for just one live visibility query.
            statements = []
            def record(_conn, _cursor, sql, *_args):
                statements.append(sql)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                guest = cards_app.get_homepage_public_data()
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)
            self.assertEqual(len(statements), 1)
            self.assertFalse(guest['deck_preview_state'][deck_id]['is_favorite'])
            deck.description = 'New title'
            db.session.commit()
            self.assertEqual(cards_app.get_homepage_public_data()['featured_decks'][0]['description'], 'New title')

            # Simulate another process hiding the deck without clearing this cache.
            deck.is_public = False
            db.session.commit()
            hidden = cards_app.get_homepage_public_data()
            self.assertEqual(hidden['featured_decks'], [])
            self.assertEqual(hidden['featured_tags'], [])
            self.assertEqual(hidden['deck_preview_state'], {})

            # Even empty results expire so newly added content becomes visible.
            cards_app.get_homepage_public_data()
            deck.is_public = True
            db.session.commit()
            app.extensions['cards_homepage']['expires'] = 0
            self.assertTrue(cards_app.get_homepage_public_data()['featured_decks'])

    def test_homepage_uses_bounded_feature_queries_and_normalized_tag_aggregate(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user(
                "homepage_owner", "password12345", email="homepage-owner@example.test"
            )
            decks = [
                Deck(
                    owned_by=owner.user_id,
                    description=f"Featured {index:03d}",
                    is_public=True,
                    is_featured=True,
                )
                for index in range(80)
            ]
            db.session.add_all(decks)
            db.session.flush()
            db.session.add_all(
                [
                    DeckTag(deck_id=deck.deck_id, tag_normalized="science", tag_display="Science")
                    for deck in decks
                ]
                + [DeckTag(deck_id=decks[0].deck_id, tag_normalized="math", tag_display="Math")]
            )
            db.session.commit()
            statements = []

            def record_statement(*args):
                statements.append(args[2].strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                homepage = cards_app.get_homepage_public_data(featured_limit=3, tag_limit=5)
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)

            self.assertEqual(len(homepage["featured_decks"]), 3)
            self.assertEqual(homepage["featured_tags"][0], {"tag": "Science", "count": 80})
            # One cache refresh and one live visibility/preview read.
            self.assertEqual(len(statements), 2)
            self.assertTrue(
                any("DECK_TAG" in statement and "GROUP BY" in statement for statement in statements)
            )
            self.assertTrue(any("LIMIT" in statement for statement in statements))

    def test_fallback_search_enforces_page_limit_and_navigation(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user(
                "fallback_owner", "password12345", email="fallback-owner@example.test"
            )
            db.session.add_all(
                [
                    Deck(
                        owned_by=owner.user_id,
                        description=f"Fallback topic {index:03d}",
                        is_public=True,
                    )
                    for index in range(60)
                ]
            )
            db.session.commit()
            db.session.execute(text("DROP TABLE IF EXISTS public_content_fts"))
            db.session.commit()
            statements = []

            def record_statement(*args):
                statements.append(args[2].strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                with mock.patch.object(cards_app.app.logger, "exception"):
                    first_page = cards_app.search_public_content(
                        "Fallback topic", limit=500, page=1
                    )
                    second_page = cards_app.search_public_content(
                        "Fallback topic", limit=500, page=2
                    )
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)

            self.assertEqual(len(first_page["decks"]), 50)
            self.assertEqual(first_page["pagination"]["per_page"], 50)
            self.assertTrue(first_page["pagination"]["has_next"])
            self.assertEqual(len(second_page["decks"]), 10)
            self.assertTrue(second_page["pagination"]["has_prev"])
            self.assertFalse(second_page["pagination"]["has_next"])
            self.assertEqual(first_page["section_pagination"]["decks"]["per_page"], 50)
            self.assertEqual(first_page["section_pagination"]["decks"]["total"], 60)
            self.assertEqual(second_page["section_pagination"]["decks"]["page"], 2)
            self.assertEqual(
                [deck["description"] for deck in first_page["decks"][:2]],
                ["Fallback topic 000", "Fallback topic 001"],
            )
            self.assertLessEqual(len(statements), 9)

    def test_mixed_search_loads_only_visible_previews_in_one_statement(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user('index_owner', 'password12345')
            uid = owner.user_id
            deck = cards_app.create_deck(uid, 'Orchid deck', is_public=True)
            did = deck.deck_id
            cards_app.add_card(did, 'Plant?', ['Orchid'])
            db.session.add_all([
                DeckFavorite(user_id=uid, deck_id=did),
                DeckRating(user_id=uid, deck_id=did, rating=4),
                Quiz(owned_by=uid, title='Orchid quiz', is_public=True),
                Quiz(owned_by=uid, title='Orchid removed', is_public=True, is_suspended=True),
                Deck(owned_by=uid, description='Orchid private'),
            ])
            db.session.commit()
            statements = []

            def record(_conn, _cursor, sql, *_args):
                statements.append(sql)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                results = cards_app.search_public_content('Orchid', user_id=uid)
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)
            self.assertEqual(len(statements), 1, statements)
            self.assertIn('COUNT(*) OVER', statements[0].upper())
            self.assertEqual(results['totals'], {'decks': 1, 'quizzes': 1, 'collections': 0})
            self.assertEqual([q['title'] for q in results['quizzes']], ['Orchid quiz'])
            self.assertEqual(len(results['decks']), 1)
            preview = results['decks'][0]
            self.assertTrue(preview['is_favorite'])
            self.assertEqual((preview['average_rating'], preview['card_count']), (4, 1))
            # Section paging uses one shared ranking and never mixes in the viewer's bookmark.
            first = cards_app.search_public_content('Orchid', limit=1)
            second = cards_app.search_public_content('Orchid', limit=1, deck_page=2)
            self.assertFalse(first['section_pagination']['decks']['has_next'])
            self.assertEqual(second['decks'], [])
            self.assertEqual([q['title'] for q in second['quizzes']], ['Orchid quiz'])
            self.assertFalse(first['decks'][0]['is_favorite'])

    def test_zero_result_search_does_not_rebuild_or_write(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user("search_miss_owner", "password12345")
            cards_app.create_deck(
                owner.user_id,
                "Indexed Search Deck",
                is_public=True,
                tags="indexed",
            )
            indexed_before = db.session.execute(
                text("SELECT COUNT(*) FROM public_content_fts")
            ).scalar_one()

            rebuild_calls = []
            original_rebuild = cards_app._rebuild_content_fts_index
            statements = []

            def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
                statements.append(statement.strip().upper())

            cards_app._rebuild_content_fts_index = lambda: rebuild_calls.append(True)
            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                results = cards_app.search_public_content("zzzzzzzznomatch")
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)
                cards_app._rebuild_content_fts_index = original_rebuild

            indexed_after = db.session.execute(
                text("SELECT COUNT(*) FROM public_content_fts")
            ).scalar_one()

        self.assertEqual(results["decks"], [])
        self.assertEqual(results["quizzes"], [])
        self.assertEqual(rebuild_calls, [])
        self.assertEqual(indexed_after, indexed_before)
        write_prefixes = ("INSERT ", "UPDATE ", "DELETE ", "CREATE ", "ALTER ", "DROP ")
        self.assertFalse(any(statement.startswith(write_prefixes) for statement in statements))

    def test_deck_summaries_use_one_query_without_lazy_card_loads(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user("deck_query_owner", "password12345")
            for deck_index in range(10):
                deck = Deck(owned_by=owner.user_id, description=f"Deck {deck_index}")
                db.session.add(deck)
                db.session.flush()
                card = Card(deck_id=deck.deck_id, question="Question?", position=1)
                db.session.add(card)
                db.session.flush()
                db.session.add(CardAnswer(card_id=card.card_id, answer="Answer"))
            db.session.commit()
            owner_id = owner.user_id
            db.session.remove()

            statements = []

            def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
                statements.append(statement.strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                decks = cards_app.get_user_decks(owner_id)
                summaries = [routes._deck_summary_payload(deck, owner_id) for deck in decks]
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)

        select_statements = [
            statement for statement in statements if statement.startswith("SELECT ")
        ]
        self.assertEqual(len(summaries), 10)
        self.assertTrue(all(summary["card_count"] == 1 for summary in summaries))
        self.assertEqual(len(select_statements), 1)

    def test_deck_content_query_count_is_constant(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user("deck_content_owner", "password12345")
            deck = Deck(owned_by=owner.user_id, description="Large Deck")
            db.session.add(deck)
            db.session.flush()
            for index in range(25):
                card = Card(
                    deck_id=deck.deck_id,
                    question=f"Question {index}?",
                    position=index + 1,
                )
                db.session.add(card)
                db.session.flush()
                db.session.add(CardAnswer(card_id=card.card_id, answer=f"Answer {index}"))
            db.session.commit()
            deck_id = deck.deck_id
            db.session.remove()

            statements = []

            def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
                statements.append(statement.strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_statement)
            try:
                payload = cards_app.get_deck_details(deck_id)
            finally:
                event.remove(db.engine, "before_cursor_execute", record_statement)

        select_statements = [
            statement for statement in statements if statement.startswith("SELECT ")
        ]
        self.assertEqual(len(payload["cards"]), 25)
        self.assertEqual(len(select_statements), 2)

    def test_quiz_counts_and_content_have_constant_query_budgets(self):
        with cards_app.app.app_context():
            owner = cards_app.create_user("quiz_query_owner", "password12345")
            selected_quiz_id = None
            for quiz_index in range(10):
                quiz = Quiz(owned_by=owner.user_id, title=f"Quiz {quiz_index}")
                db.session.add(quiz)
                db.session.flush()
                question = QuizQuestion(
                    quiz_id=quiz.quiz_id,
                    question=f"Question {quiz_index}?",
                    type="static",
                )
                db.session.add(question)
                db.session.flush()
                db.session.add(
                    QuizOption(
                        question_id=question.question_id,
                        text="Answer",
                        is_correct=True,
                    )
                )
                selected_quiz_id = quiz.quiz_id
            db.session.commit()
            owner_id = owner.user_id
            db.session.remove()

            count_statements = []

            def record_count_statement(
                _conn, _cursor, statement, _parameters, _context, _executemany
            ):
                count_statements.append(statement.strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_count_statement)
            try:
                quizzes = cards_app.get_user_custom_quizzes(owner_id)
                question_counts = [quiz.question_count for quiz in quizzes]
            finally:
                event.remove(db.engine, "before_cursor_execute", record_count_statement)

            db.session.remove()
            content_statements = []

            def record_content_statement(
                _conn, _cursor, statement, _parameters, _context, _executemany
            ):
                content_statements.append(statement.strip().upper())

            event.listen(db.engine, "before_cursor_execute", record_content_statement)
            try:
                selected_quiz = cards_app.get_quiz_with_content(selected_quiz_id)
                option_text = selected_quiz.questions[0].options[0].text
            finally:
                event.remove(db.engine, "before_cursor_execute", record_content_statement)

        count_selects = [
            statement for statement in count_statements if statement.startswith("SELECT ")
        ]
        content_selects = [
            statement for statement in content_statements if statement.startswith("SELECT ")
        ]
        self.assertEqual(question_counts, [1] * 10)
        self.assertEqual(option_text, "Answer")
        self.assertEqual(len(count_selects), 1)
        self.assertEqual(len(content_selects), 2)
