"""Independent section pagination coverage for public search results."""

from html import unescape
from pathlib import Path
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import event

from models import (
    CuratedCollection,
    Deck,
    DeckFavorite,
    Quiz,
    User,
    db,
)
from services import search_public_content
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent


class SearchSectionPaginationTests(CardsTestCase):
    def _seed(self, *, decks=20, quizzes=10, collections=5, owner=None):
        with self.app.app_context():
            if owner is None:
                owner = User(
                    username='section-owner',
                    password_hash='not-used',
                    is_active=True,
                )
                db.session.add(owner)
                db.session.flush()
            deck_rows = [
                Deck(
                    owned_by=owner.user_id,
                    description=f'Mixedtoken deck {index:02d}',
                    is_public=True,
                    tags='mixedtag',
                )
                for index in range(decks)
            ]
            quiz_rows = [
                Quiz(
                    owned_by=owner.user_id,
                    title=f'Mixedtoken quiz {index:02d}',
                    is_public=True,
                    tags='mixedtag',
                )
                for index in range(quizzes)
            ]
            collection_rows = [
                CuratedCollection(
                    owned_by=owner.user_id,
                    title=f'Mixedtoken collection {index:02d}',
                    description='Mixedtoken curated collection.',
                    is_public=True,
                    tags='mixedtag',
                )
                for index in range(collections)
            ]
            db.session.add_all([*deck_rows, *quiz_rows, *collection_rows])
            db.session.commit()
            return owner.user_id, [row.deck_id for row in deck_rows]

    def _section(self, html, name):
        match = re.search(
            rf'<article[^>]*data-search-section="{name}".*?'
            r'(?=<article[^>]*data-search-section=|</section>)',
            html,
            re.S,
        )
        self.assertIsNotNone(match, name)
        return match.group(0)

    def _next_href(self, section):
        link = re.search(r'<a[^>]*rel="next"[^>]*>', section, re.S)
        self.assertIsNotNone(link)
        return unescape(re.search(r'href="([^"]+)"', link.group(0)).group(1))

    def _prev_href(self, section):
        link = re.search(r'<a[^>]*rel="prev"[^>]*>', section, re.S)
        self.assertIsNotNone(link)
        return unescape(re.search(r'href="([^"]+)"', link.group(0)).group(1))

    def test_first_page_shows_nine_of_each_kind_and_only_needed_pagers(self):
        self._seed(decks=20, quizzes=10, collections=5)

        response = self.client.get('/search?q=mixedtoken')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        decks = self._section(html, 'decks')
        quizzes = self._section(html, 'quizzes')
        collections = self._section(html, 'collections')
        self.assertEqual(decks.count('public-deck-preview-card'), 9)
        self.assertEqual(quizzes.count('public-deck-preview-card'), 9)
        self.assertEqual(collections.count('public-deck-preview-card'), 5)
        self.assertIn('20 decks found', decks)
        self.assertIn('10 quizzes found', quizzes)
        self.assertIn('5 collections found', collections)
        self.assertIn('Deck result pages', decks)
        self.assertIn('Quiz result pages', quizzes)
        self.assertNotIn('Collection result pages', collections)
        self.assertNotIn('Search result pages', html)

        deck_query = parse_qs(urlsplit(self._next_href(decks)).query)
        self.assertEqual(deck_query['deck_page'], ['2'])
        self.assertEqual(deck_query['quiz_page'], ['1'])
        self.assertEqual(deck_query['collection_page'], ['1'])
        self.assertEqual(deck_query['q'], ['mixedtoken'])
        self.assertNotIn('page', deck_query)

        page_two = self.client.get('/search?q=mixedtoken&deck_page=2')
        self.assertEqual(page_two.status_code, 200)
        html_two = page_two.get_data(as_text=True)
        decks_two = self._section(html_two, 'decks')
        quizzes_two = self._section(html_two, 'quizzes')
        collections_two = self._section(html_two, 'collections')
        self.assertEqual(decks_two.count('public-deck-preview-card'), 9)
        self.assertEqual(quizzes_two.count('public-deck-preview-card'), 9)
        self.assertEqual(collections_two.count('public-deck-preview-card'), 5)
        self.assertRegex(decks_two, r'data-search-page="2"')
        deck_prev = parse_qs(urlsplit(self._prev_href(decks_two)).query)
        self.assertEqual(deck_prev['deck_page'], ['1'])
        self.assertEqual(deck_prev['quiz_page'], ['1'])
        deck_next = parse_qs(urlsplit(self._next_href(decks_two)).query)
        self.assertEqual(deck_next['deck_page'], ['3'])
        self.assertIn('Quiz result pages', quizzes_two)
        self.assertNotIn('Collection result pages', collections_two)

    def test_section_pager_preserves_filters_sort_and_other_section_pages(self):
        uid = self.user_session('section-owner')
        with self.app.app_context():
            owner = db.session.get(User, uid)
            self._seed(decks=12, quizzes=11, collections=3, owner=owner)
            # A signed-in visitor's bookmark state stays on its own deck card.
            bookmarked = Deck.query.order_by(Deck.deck_id.asc()).offset(10).first()
            db.session.add(DeckFavorite(user_id=uid, deck_id=bookmarked.deck_id))
            db.session.commit()

        response = self.client.get(
            '/search?q=mixedtoken&tag=mixedtag&sort=size_desc&deck_page=2',
        )
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        decks = self._section(html, 'decks')
        quizzes = self._section(html, 'quizzes')
        collections = self._section(html, 'collections')
        self.assertEqual(decks.count('public-deck-preview-card'), 3)
        self.assertEqual(quizzes.count('public-deck-preview-card'), 9)
        self.assertEqual(collections.count('public-deck-preview-card'), 3)
        self.assertIn('12 decks found', decks)
        self.assertIn('11 quizzes found', quizzes)
        self.assertIn('3 collections found', collections)

        quiz_next = parse_qs(urlsplit(self._next_href(quizzes)).query)
        self.assertEqual(quiz_next['q'], ['mixedtoken'])
        self.assertEqual(quiz_next['tag'], ['mixedtag'])
        self.assertEqual(quiz_next['sort'], ['size_desc'])
        self.assertEqual(quiz_next['deck_page'], ['2'])
        self.assertEqual(quiz_next['quiz_page'], ['2'])
        self.assertEqual(quiz_next['collection_page'], ['1'])
        deck_prev = parse_qs(urlsplit(self._prev_href(decks)).query)
        self.assertEqual(deck_prev['deck_page'], ['1'])
        self.assertEqual(deck_prev['quiz_page'], ['1'])
        self.assertEqual(deck_prev['collection_page'], ['1'])
        self.assertIn('bookmark-icon-button is-bookmarked', decks)

        quiz_page_two = self.client.get(self._next_href(quizzes))
        self.assertEqual(quiz_page_two.status_code, 200)
        html_two = quiz_page_two.get_data(as_text=True)
        self.assertEqual(
            self._section(html_two, 'decks').count('public-deck-preview-card'), 3,
        )
        self.assertEqual(
            self._section(html_two, 'quizzes').count('public-deck-preview-card'), 2,
        )
        self.assertEqual(
            self._section(html_two, 'collections').count('public-deck-preview-card'), 3,
        )

    def test_sequential_deck_then_quiz_ajax_paging_syncs_other_pagers(self):
        self._seed(decks=12, quizzes=11, collections=3)
        initial = self.client.get('/search?q=mixedtoken').get_data(as_text=True)
        initial_decks = self._section(initial, 'decks')
        initial_quizzes = self._section(initial, 'quizzes')
        deck_next = self._next_href(initial_decks)
        initial_quiz_next = self._next_href(initial_quizzes)
        self.assertEqual(
            parse_qs(urlsplit(initial_quiz_next).query)['deck_page'], ['1'],
        )

        # The deck AJAX response also carries the synced untouched quiz pager.
        after_deck = self.client.get(deck_next)
        self.assertEqual(after_deck.status_code, 200)
        after_deck_html = after_deck.get_data(as_text=True)
        synced_quiz_next = self._next_href(self._section(after_deck_html, 'quizzes'))
        synced_query = parse_qs(urlsplit(synced_quiz_next).query)
        self.assertEqual(synced_query['deck_page'], ['2'])
        self.assertEqual(synced_query['quiz_page'], ['2'])
        self.assertNotEqual(initial_quiz_next, synced_quiz_next)

        # Clicking the synced quiz pager keeps deck page 2 and loads quiz page 2.
        after_quiz = self.client.get(synced_quiz_next)
        self.assertEqual(after_quiz.status_code, 200)
        after_quiz_html = after_quiz.get_data(as_text=True)
        self.assertEqual(
            self._section(after_quiz_html, 'decks').count('public-deck-preview-card'),
            3,
        )
        self.assertEqual(
            self._section(after_quiz_html, 'quizzes').count('public-deck-preview-card'),
            2,
        )
        self.assertEqual(
            self._section(after_quiz_html, 'collections').count('public-deck-preview-card'),
            3,
        )
        script = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
        self.assertIn(
            'function syncSearchSectionPagers(main, destination, replacedSection)', script,
        )
        self.assertIn('syncSearchSectionPagers(main, destination, sectionName);', script)
        self.assertIn(
            "link.setAttribute('href', target.pathname + target.search + target.hash)",
            script,
        )
        self.assertIn("'X-Search-Section': sectionName", script)

    def test_mixed_search_uses_one_indexed_statement_and_independent_pagination(self):
        self._seed(decks=20, quizzes=12, collections=5)
        with self.app.app_context():
            statements = []

            def record(_conn, _cursor, statement, *_args):
                # The single ranked query is a CTE (WITH ... SELECT).
                if statement.lstrip().upper().startswith(('SELECT', 'WITH')):
                    statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                result = search_public_content(
                    'mixedtoken', deck_page=2, quiz_page=1, collection_page=1,
                )
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

        self.assertEqual(len(statements), 1, statements)
        self.assertIn('COUNT(*) OVER', statements[0].upper())
        self.assertIn('ROW_NUMBER() OVER', statements[0].upper())
        self.assertEqual(len(result['decks']), 9)
        self.assertEqual(len(result['quizzes']), 9)
        self.assertEqual(len(result['collections']), 5)
        self.assertEqual(result['totals'], {'decks': 20, 'quizzes': 12, 'collections': 5})
        self.assertEqual(result['section_pagination']['decks']['page'], 2)
        self.assertEqual(result['section_pagination']['decks']['total'], 20)
        self.assertTrue(result['section_pagination']['decks']['has_prev'])
        self.assertTrue(result['section_pagination']['decks']['has_next'])
        self.assertEqual(result['section_pagination']['quizzes']['page'], 1)
        self.assertTrue(result['section_pagination']['quizzes']['has_next'])
        self.assertFalse(result['section_pagination']['collections']['has_next'])

    def test_fallback_keeps_independent_section_pages(self):
        self._seed(decks=12, quizzes=11, collections=3)
        with self.app.app_context(), patch(
            'cards.services.core._search_ranking_cte',
            side_effect=RuntimeError('fts unavailable'),
        ):
            result = search_public_content(
                'mixedtoken', deck_page=2, quiz_page=2, collection_page=1,
            )
        self.assertEqual(len(result['decks']), 3)
        self.assertEqual(len(result['quizzes']), 2)
        self.assertEqual(len(result['collections']), 3)
        self.assertEqual(result['totals'], {'decks': 12, 'quizzes': 11, 'collections': 3})
        self.assertEqual(result['section_pagination']['decks']['page'], 2)
        self.assertEqual(result['section_pagination']['decks']['total'], 12)
        self.assertTrue(result['section_pagination']['decks']['has_prev'])
        self.assertTrue(result['section_pagination']['quizzes']['has_prev'])
        self.assertFalse(result['section_pagination']['collections']['has_next'])

    def test_totals_use_full_visible_counts_with_singular_and_zero_wording(self):
        uid = self.user_session('totals-owner')
        with self.app.app_context():
            owner = db.session.get(User, uid)
            self._seed(decks=1, quizzes=1, collections=1, owner=owner)
            inactive = User(
                username='totals-inactive', password_hash='not-used', is_active=False,
            )
            db.session.add(inactive)
            db.session.flush()
            db.session.add_all([
                Deck(owned_by=uid, description='Mixedtoken private deck', is_public=False),
                Deck(owned_by=uid, description='Mixedtoken suspended deck', is_public=True, is_suspended=True),
                Deck(owned_by=inactive.user_id, description='Mixedtoken inactive deck', is_public=True),
                Quiz(owned_by=uid, title='Mixedtoken private quiz', is_public=False),
                Quiz(owned_by=inactive.user_id, title='Mixedtoken inactive quiz', is_public=True),
                CuratedCollection(
                    owned_by=uid, title='Mixedtoken private collection', is_public=False,
                ),
                CuratedCollection(
                    owned_by=inactive.user_id, title='Mixedtoken inactive collection',
                    is_public=True,
                ),
            ])
            db.session.commit()

        page = self.client.get('/search?q=mixedtoken').get_data(as_text=True)
        self.assertIn('1 deck found', self._section(page, 'decks'))
        self.assertIn('1 quiz found', self._section(page, 'quizzes'))
        self.assertIn('1 collection found', self._section(page, 'collections'))
        empty = self.client.get('/search?q=nomatchtoken').get_data(as_text=True)
        self.assertIn('0 decks found', self._section(empty, 'decks'))
        self.assertIn('0 quizzes found', self._section(empty, 'quizzes'))
        self.assertIn('0 collections found', self._section(empty, 'collections'))

    def test_out_of_range_section_page_keeps_total_and_links_to_last_page(self):
        self._seed(decks=20, quizzes=12, collections=5)
        response = self.client.get('/search?q=mixedtoken&deck_page=99')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        decks = self._section(html, 'decks')
        self.assertIn('20 decks found', decks)
        self.assertIn('No more public decks on this page.', decks)
        self.assertEqual(decks.count('public-deck-preview-card'), 0)
        prev = parse_qs(urlsplit(self._prev_href(decks)).query)
        self.assertEqual(prev['deck_page'], ['3'])
        self.assertEqual(
            self._section(html, 'quizzes').count('public-deck-preview-card'), 9,
        )
        self.assertEqual(
            self._section(html, 'collections').count('public-deck-preview-card'), 5,
        )

    def test_partial_section_ajax_queries_only_requested_kind_and_preserves_context(self):
        self._seed(decks=12, quizzes=11, collections=3)
        initial = self.client.get('/search?q=mixedtoken')
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.headers['Cache-Control'], 'public, max-age=60')
        self.assertIn('X-Search-Section', initial.headers.get('Vary', ''))
        initial_html = initial.get_data(as_text=True)
        for name in ('decks', 'quizzes', 'collections'):
            self.assertIn(f'data-search-section="{name}"', initial_html)
        deck_next = self._next_href(self._section(initial_html, 'decks'))

        with patch(
            'services.search_public_content', wraps=search_public_content,
        ) as search:
            response = self.client.get(
                deck_next, headers={'X-Search-Section': 'decks'},
            )
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            'mixedtoken', limit=9, user_id=None,
            kind='decks', order='all', sort='relevance', tag='',
            deck_page=2, quiz_page=1, collection_page=1,
        )
        html = response.get_data(as_text=True)
        self.assertNotIn('<main', html)
        self.assertNotIn('id="publicSearchInput"', html)
        self.assertIn('data-search-section="decks"', html)
        self.assertNotIn('data-search-section="quizzes"', html)
        self.assertNotIn('data-search-section="collections"', html)
        self.assertIn('data-search-page="2"', html)
        self.assertEqual(html.count('public-deck-preview-card'), 3)
        self.assertIn('data-search-authenticated="false"', html)
        self.assertIn('data-search-token=""', html)
        # The partial response stays private and is keyed by its request header.
        self.assertIn('X-Search-Section', response.headers.get('Vary', ''))
        self.assertIn('private', response.headers['Cache-Control'])
        self.assertNotIn('public', response.headers['Cache-Control'])
        self.assertNotIn('X-Cards-Public', response.headers)

    def test_partial_section_preserves_original_filters_and_other_page_context(self):
        self._seed(decks=12, quizzes=11, collections=3)
        initial = self.client.get(
            '/search?q=mixedtoken&tag=mixedtag&kind=all&order=all'
            '&sort=size_desc&deck_page=1&quiz_page=2&collection_page=1',
        ).get_data(as_text=True)
        deck_next = self._next_href(self._section(initial, 'decks'))
        self.assertIn('deck_page=2', deck_next)
        self.assertIn('quiz_page=2', deck_next)

        with patch(
            'services.search_public_content', wraps=search_public_content,
        ) as search:
            response = self.client.get(
                deck_next, headers={'X-Search-Section': 'decks'},
            )
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            'mixedtoken', limit=9, user_id=None,
            kind='decks', order='all', sort='size_desc', tag='mixedtag',
            deck_page=2, quiz_page=2, collection_page=1,
        )
        html = response.get_data(as_text=True)
        self.assertIn('data-search-section="decks"', html)
        self.assertEqual(html.count('public-deck-preview-card'), 3)
        deck_prev = parse_qs(urlsplit(self._prev_href(html)).query)
        self.assertEqual(deck_prev['q'], ['mixedtoken'])
        self.assertEqual(deck_prev['tag'], ['mixedtag'])
        self.assertEqual(deck_prev['kind'], ['all'])
        self.assertEqual(deck_prev['order'], ['all'])
        self.assertEqual(deck_prev['sort'], ['size_desc'])
        self.assertEqual(deck_prev['deck_page'], ['1'])
        self.assertEqual(deck_prev['quiz_page'], ['2'])
        self.assertEqual(deck_prev['collection_page'], ['1'])

    def test_partial_section_validates_header_and_keeps_authenticated_csrf_controls(self):
        self._seed(decks=12, quizzes=11, collections=3)
        invalid = self.client.get(
            '/search?q=mixedtoken', headers={'X-Search-Section': 'unknown'},
        )
        self.assertEqual(invalid.status_code, 200)
        invalid_html = invalid.get_data(as_text=True)
        self.assertIn('<main', invalid_html)
        self.assertIn('id="publicSearchInput"', invalid_html)
        for name in ('decks', 'quizzes', 'collections'):
            self.assertIn(f'data-search-section="{name}"', invalid_html)

        # A section hidden by the original kind filter falls back to the full page.
        mismatch = self.client.get(
            '/search?q=mixedtoken&kind=quizzes',
            headers={'X-Search-Section': 'decks'},
        )
        self.assertEqual(mismatch.status_code, 200)
        mismatch_html = mismatch.get_data(as_text=True)
        self.assertIn('<main', mismatch_html)
        self.assertNotIn('data-search-section="decks"', mismatch_html)
        self.assertIn('data-search-section="quizzes"', mismatch_html)

        uid = self.user_session('partial-owner')
        with self.app.app_context():
            owner = db.session.get(User, uid)
            self._seed(decks=12, quizzes=11, collections=3, owner=owner)
        response = self.client.get(
            '/search?q=mixedtoken&deck_page=2',
            headers={'X-Search-Section': 'decks'},
        )
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('data-search-section="decks"', html)
        self.assertIn('data-search-authenticated="true"', html)
        self.assertIn('data-search-token="contract-csrf-token"', html)
        self.assertIn('bookmark-icon-button', html)
        self.assertIn('action="/decks/favorite"', html)
        self.assertIn('name="csrf_token"', html)
        self.assertRegex(html, r'name="csrf_token" value="[^"]+"')
        self.assertIn('X-Search-Section', response.headers.get('Vary', ''))
        self.assertEqual(response.headers['Cache-Control'], 'no-store, private')
        self.assertNotIn('X-Cards-Public', response.headers)

    def test_section_markers_and_ajax_support_are_present(self):
        self._seed(decks=12, quizzes=11, collections=3)
        html = self.client.get('/search?q=mixedtoken').get_data(as_text=True)
        for name in ('decks', 'quizzes', 'collections'):
            self.assertIn(f'data-search-section="{name}"', html)
            self.assertIn(f'data-search-page="1"', self._section(html, name))
        self.assertIn('aria-label="Deck result pages"', html)
        self.assertIn('aria-label="Quiz result pages"', html)
        self.assertNotIn('aria-label="Collection result pages"', html)

        script = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
        for marker in (
            'updateSearchSection',
            'data-search-section',
            'current.replaceWith(nextSection)',
            'syncSearchSectionPagers',
            'history[historyMode]',
            'window.scrollTo',
            'heading.focus',
            'nextSection.dataset.searchToken',
            "nextSection.querySelector('input[name=csrf_token]')?.value",
            'main.dataset.token = window.cardsCsrfToken = nextToken;',
            "heading.matches(':focus-visible') && !Number.isFinite(restoreScroll)",
            'popstate',
            'searchFilterSignature(previous) === searchFilterSignature(location.href)',
        ):
            self.assertIn(marker, script)
        # History matching must ignore the route-ignored page_size query value.
        self.assertIn(
            "!['page', 'page_size', 'deck_page', 'quiz_page', 'collection_page'].includes(key)",
            script,
        )
        # The search service defaults to nine per section while explicit limits remain valid.
        with self.app.app_context():
            default_search = search_public_content('mixedtoken')
            wider_search = search_public_content('mixedtoken', limit=11)
        self.assertEqual(
            (len(default_search['decks']), len(default_search['quizzes'])),
            (9, 9),
        )
        self.assertEqual(
            (len(wider_search['decks']), len(wider_search['quizzes'])),
            (11, 11),
        )
        css = (ROOT / 'static' / 'search.css').read_text(encoding='utf-8')
        self.assertIn('.search-page .search-result-section', css)
        self.assertIn('scroll-margin-top: 6rem;', css)
