"""Regression coverage for the compact, paginated Mastery due-deck list."""

from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import event

from models import (
    CardMasteryProgress,
    DeckCollaborator,
    DeckShareLink,
    db,
)
from services import add_card, create_deck, create_user, get_due_review_decks
from tests.support import CardsTestCase


class DueDeckTests(CardsTestCase):
    def _due_rows(self, html):
        return re.findall(
            r'<span class="due-deck-name">([^<]+)</span>\s*'
            r'<span class="due-deck-count">(\d+) due</span>',
            html,
        )

    def _due_at(self, minutes_ago):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return now - timedelta(minutes=minutes_ago)

    def _make_due_deck(self, user_id, name, due_times, *, is_public=False):
        with self.app.app_context():
            deck = create_deck(user_id, name, is_public=is_public)
            cards = [
                add_card(deck.deck_id, f'{name} question {index}', ['Answer'])
                for index in range(len(due_times))
            ]
            for card, due_at in zip(cards, due_times):
                db.session.add(CardMasteryProgress(
                    user_id=user_id,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=due_at,
                ))
            db.session.commit()
            return deck.deck_id, deck.slug

    def _due_nav(self, html):
        match = re.search(
            r'<nav[^>]*aria-label="Due deck pages"[^>]*>.*?</nav>', html, re.S,
        )
        self.assertIsNotNone(match)
        return match.group(0)

    def _due_hrefs(self, block):
        return [unescape(href) for href in re.findall(r'<a[^>]*href="([^"]+)"', block)]

    def _query(self, href):
        return parse_qs(urlsplit(href).query)

    def test_due_decks_page_by_twenty_and_preserve_query_context(self):
        uid = self.user_session('due-pages-owner')
        first_slug = ''
        with self.app.app_context():
            for index in range(25):
                deck = create_deck(uid, f'Due Deck {index:02d}')
                if index == 0:
                    first_slug = deck.slug
                card = add_card(deck.deck_id, f'Question {index:02d}', ['Answer'])
                db.session.add(CardMasteryProgress(
                    user_id=uid,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=self._due_at(120 - index),
                ))
            db.session.commit()

        first = self.client.get('/master?strategy=exam&page=2&due_page=1')
        self.assertEqual(first.status_code, 200)
        html = first.get_data(as_text=True)
        self.assertEqual(html.count('class="due-deck-link"'), 20)
        self.assertEqual(
            [name for name, _ in self._due_rows(html)],
            [f'Due Deck {index:02d}' for index in range(20)],
        )
        due_nav = re.search(
            r'<nav[^>]*aria-label="Due deck pages"[^>]*>.*?</nav>', html, re.S,
        ).group(0)
        next_link = re.search(r'<a[^>]*rel="next"[^>]*>', due_nav, re.S).group(0)
        next_url = unescape(re.search(r'href="([^"]+)"', next_link).group(1))
        self.assertIn('due_page=2', next_url)
        self.assertIn('strategy=exam', next_url)
        self.assertIn('page=2', next_url)
        self.assertNotIn('rel="prev"', due_nav)

        second = self.client.get('/master?due_page=2')
        self.assertEqual(second.status_code, 200)
        html = second.get_data(as_text=True)
        self.assertEqual(html.count('class="due-deck-link"'), 5)
        self.assertEqual(
            [name for name, _ in self._due_rows(html)],
            [f'Due Deck {index:02d}' for index in range(20, 25)],
        )
        due_nav = re.search(
            r'<nav[^>]*aria-label="Due deck pages"[^>]*>.*?</nav>', html, re.S,
        ).group(0)
        self.assertIn('rel="prev"', due_nav)
        self.assertIn('due_page=1', due_nav)
        self.assertNotIn('rel="next"', due_nav)

        # The ordinary page parameter must not paginate the due-deck section.
        paged = self.client.get('/master?page=2').get_data(as_text=True)
        self.assertEqual(
            [name for name, _ in self._due_rows(paged)][:1],
            ['Due Deck 00'],
        )

        active = self.client.get(f'/decks/{first_slug}/master').get_data(as_text=True)
        active_nav = re.search(
            r'<nav[^>]*aria-label="Due deck pages"[^>]*>.*?</nav>', active, re.S,
        ).group(0)
        active_next = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*rel="next"', active_nav, re.S,
        ).group(1)
        self.assertTrue(unescape(active_next).startswith(f'/decks/{first_slug}/master?'))
        self.assertIn('due_page=2', active_next)

    def test_due_size_switches_mobile_between_ten_and_twenty_rows(self):
        uid = self.user_session('due-size-owner')
        with self.app.app_context():
            for index in range(15):
                deck = create_deck(uid, f'Due Deck {index:02d}')
                card = add_card(deck.deck_id, f'Question {index:02d}', ['Answer'])
                db.session.add(CardMasteryProgress(
                    user_id=uid,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=self._due_at(60 - index),
                ))
            db.session.commit()

        response = self.client.get('/master')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertEqual(len(self._due_rows(html)), 15)
        first_nav = self._due_nav(html)
        self.assertIn('due-deck-pager--mobile-only', first_nav)
        mobile = re.search(
            r'<a[^>]*class="[^"]*due-deck-next-mobile[^"]*"[^>]*>', first_nav, re.S,
        )
        self.assertIsNotNone(mobile)
        mobile_href = self._due_hrefs(mobile.group(0))
        self.assertEqual(len(mobile_href), 1)
        mobile_query = self._query(mobile_href[0])
        self.assertEqual(mobile_query.get('due_page'), ['2'])
        self.assertEqual(mobile_query.get('due_size'), ['10'])

        ten_first_response = self.client.get('/master?due_size=10')
        self.assertEqual(ten_first_response.status_code, 200)
        ten_first = ten_first_response.get_data(as_text=True)
        self.assertEqual(
            self._due_rows(ten_first),
            [(f'Due Deck {index:02d}', '1') for index in range(10)],
        )
        ten_nav = self._due_nav(ten_first)
        self.assertNotIn('rel="prev"', ten_nav)
        next_link = re.search(r'<a[^>]*rel="next"[^>]*>', ten_nav, re.S).group(0)
        next_href = self._due_hrefs(next_link)[0]
        self.assertEqual(self._query(next_href).get('due_page'), ['2'])
        self.assertEqual(self._query(next_href).get('due_size'), ['10'])

        second_response = self.client.get('/master?due_size=10&due_page=2')
        self.assertEqual(second_response.status_code, 200)
        second = second_response.get_data(as_text=True)
        self.assertEqual(
            self._due_rows(second),
            [(f'Due Deck {index:02d}', '1') for index in range(10, 15)],
        )
        second_nav = self._due_nav(second)
        prev_link = re.search(r'<a[^>]*rel="prev"[^>]*>', second_nav, re.S).group(0)
        prev_href = self._due_hrefs(prev_link)[0]
        self.assertEqual(self._query(prev_href).get('due_page'), ['1'])
        self.assertEqual(self._query(prev_href).get('due_size'), ['10'])
        self.assertNotIn('rel="next"', second_nav)

        fallback_response = self.client.get('/master?due_size=15&due_page=abc')
        self.assertEqual(fallback_response.status_code, 200)
        fallback = fallback_response.get_data(as_text=True)
        self.assertEqual(len(self._due_rows(fallback)), 15)
        self.assertNotIn('due_size=15', self._due_nav(fallback))

        css = (
            Path(__file__).resolve().parent.parent / 'static' / 'app.css'
        ).read_text(encoding='utf-8')
        section = css[css.index('/* Decks due for review:'):]
        self.assertIn('@media (max-width: 767px)', section)
        self.assertIn(
            '.due-decks:has(.due-deck-next-mobile) .due-deck-list > li:nth-child(n+11)',
            section,
        )
        self.assertIn('.due-deck-next-mobile', section)

    def test_due_pager_preserves_only_safe_context_and_keeps_size(self):
        uid = self.user_session('due-safe-pager-owner')
        first_slug = ''
        first_id = None
        with self.app.app_context():
            for index in range(25):
                deck = create_deck(uid, f'Due Deck {index:02d}')
                if index == 0:
                    first_slug, first_id = deck.slug, deck.deck_id
                card = add_card(deck.deck_id, f'Question {index:02d}', ['Answer'])
                db.session.add(CardMasteryProgress(
                    user_id=uid,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=self._due_at(60 - index),
                ))
            db.session.commit()

        response = self.client.get(
            '/master?strategy=exam&page=2&page_size=10&browse=decks'
            '&endpoint=evil&share_token=secret-token&quiz_share_token=secret-quiz'
            '&_external=1&due_size=20&due_page=1',
        )
        self.assertEqual(response.status_code, 200)
        nav = self._due_nav(response.get_data(as_text=True))
        links = self._due_hrefs(nav)
        self.assertTrue(links)
        for link in links:
            query = self._query(link)
            self.assertEqual(query.get('strategy'), ['exam'])
            self.assertEqual(query.get('page'), ['2'])
            self.assertEqual(query.get('page_size'), ['10'])
            self.assertEqual(query.get('browse'), ['decks'])
            self.assertIn(query.get('due_size'), (['10'], ['20']))
            self.assertNotIn('endpoint', query)
            self.assertNotIn('share_token', query)
            self.assertNotIn('quiz_share_token', query)
            self.assertNotIn('_external', query)
            self.assertNotIn('secret', link)

        second_response = self.client.get(
            '/master?due_size=20&due_page=2&strategy=exam&page=2',
        )
        self.assertEqual(second_response.status_code, 200)
        second_nav = self._due_nav(second_response.get_data(as_text=True))
        prev_link = re.search(r'<a[^>]*rel="prev"[^>]*>', second_nav, re.S).group(0)
        prev_href = self._due_hrefs(prev_link)[0]
        prev_query = self._query(prev_href)
        self.assertEqual(prev_query.get('due_page'), ['1'])
        self.assertEqual(prev_query.get('due_size'), ['20'])
        self.assertEqual(prev_query.get('strategy'), ['exam'])
        self.assertNotIn('rel="next"', second_nav)

        active_response = self.client.get(
            f'/decks/{first_slug}/master?due_size=10&strategy=exam&page=2&page_size=10'
            '&endpoint=evil&share_token=secret-token',
        )
        self.assertEqual(active_response.status_code, 200)
        active_nav = self._due_nav(active_response.get_data(as_text=True))
        active_links = self._due_hrefs(active_nav)
        self.assertTrue(active_links)
        for link in active_links:
            parsed = urlsplit(link)
            self.assertEqual(parsed.path, f'/decks/{first_slug}/master')
            query = parse_qs(parsed.query)
            self.assertEqual(query.get('due_size'), ['10'])
            self.assertEqual(query.get('strategy'), ['exam'])
            self.assertEqual(query.get('page'), ['2'])
            self.assertEqual(query.get('page_size'), ['10'])
            self.assertNotIn('endpoint', query)
            self.assertNotIn('share_token', query)
            self.assertNotIn('secret', link)

        browse_response = self.client.get(
            f'/master?browse=decks&deck_id={first_id}&due_size=10'
            '&endpoint=evil&share_token=secret-token',
        )
        self.assertEqual(browse_response.status_code, 200)
        browse_nav = self._due_nav(browse_response.get_data(as_text=True))
        browse_links = self._due_hrefs(browse_nav)
        self.assertTrue(browse_links)
        for link in browse_links:
            query = self._query(link)
            self.assertEqual(query.get('browse'), ['decks'])
            self.assertEqual(query.get('deck_id'), [str(first_id)])
            self.assertEqual(query.get('due_size'), ['10'])
            self.assertNotIn('endpoint', query)
            self.assertNotIn('share_token', query)
            self.assertNotIn('secret', link)

    def test_due_page_clamps_extreme_offsets(self):
        uid = self.user_session('due-extreme-page-owner')
        with self.app.app_context():
            deck = create_deck(uid, 'Extreme Due Deck')
            card = add_card(deck.deck_id, 'Question', ['Answer'])
            db.session.add(CardMasteryProgress(
                user_id=uid,
                card_id=card.card_id,
                status='learning',
                next_review_at=self._due_at(5),
            ))
            db.session.commit()

        for due_page in ('9223372036854775807', '999999999999999999'):
            with self.subTest(due_page=due_page):
                response = self.client.get(f'/master?due_page={due_page}')
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                self.assertNotIn('Decks Due for Review', html)
                self.assertNotIn('class="due-decks', html)

    def test_due_decks_order_by_earliest_due_and_use_real_counts(self):
        uid = self.user_session('due-order-owner')
        self._make_due_deck(uid, 'Deck A', [self._due_at(30), self._due_at(20)])
        self._make_due_deck(uid, 'Deck B', [self._due_at(10)])
        self._make_due_deck(uid, 'Deck C', [self._due_at(10), self._due_at(-5)])
        self._make_due_deck(uid, 'Deck D', [self._due_at(5)])

        page = self.client.get('/master').get_data(as_text=True)
        self.assertEqual(
            self._due_rows(page),
            [
                ('Deck A', '2'),
                ('Deck B', '1'),
                ('Deck C', '1'),
                ('Deck D', '1'),
            ],
        )
        self.assertIn('Decks Due for Review', page)
        self.assertNotIn('Due now', page)
        self.assertIn('href="/review?restart=1"', page)
        self.assertIn('Review all due cards', page)

    def test_due_decks_respect_collaborator_public_and_revoked_access(self):
        uid = self.user_session('due-access-owner')
        with self.app.app_context():
            other = create_user('due-access-other', 'password12345').user_id
            owned = create_deck(uid, 'Owned Due Deck')
            owned_cards = [
                add_card(owned.deck_id, f'Owned {index}', ['Answer'])
                for index in range(2)
            ]
            shared = create_deck(other, 'Collaborator Due Deck', is_public=False)
            db.session.add(DeckCollaborator(deck_id=shared.deck_id, user_id=uid))
            # add_card rolls back pending session state before starting its transaction.
            db.session.commit()
            shared_card = add_card(shared.deck_id, 'Shared question', ['Answer'])
            public = create_deck(other, 'Public Due Deck', is_public=True)
            public_card = add_card(public.deck_id, 'Public question', ['Answer'])
            revoked = create_deck(other, 'Revoked Due Deck', is_public=False)
            revoked_card = add_card(revoked.deck_id, 'Revoked question', ['Answer'])
            share_only = create_deck(other, 'Share Link Due Deck', is_public=False)
            share_card = add_card(share_only.deck_id, 'Share question', ['Answer'])
            db.session.add(DeckShareLink(
                token='due-view-token', deck_id=share_only.deck_id, permission='view',
            ))
            suspended = create_deck(uid, 'Suspended Due Deck')
            suspended_card = add_card(suspended.deck_id, 'Suspended question', ['Answer'])
            suspended.is_suspended = True
            for card in (owned_cards[0], owned_cards[1], shared_card, public_card,
                         revoked_card, share_card, suspended_card):
                db.session.add(CardMasteryProgress(
                    user_id=uid,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=self._due_at(5),
                ))
            # Another learner's progress must not inflate this learner's count.
            db.session.add(CardMasteryProgress(
                user_id=other,
                card_id=owned_cards[1].card_id,
                status='learning',
                next_review_at=self._due_at(5),
            ))
            db.session.commit()

        page = self.client.get('/master?share_token=due-view-token').get_data(as_text=True)
        rows = dict(self._due_rows(page))
        self.assertEqual(rows.get('Owned Due Deck'), '2')
        self.assertEqual(rows.get('Collaborator Due Deck'), '1')
        self.assertEqual(rows.get('Public Due Deck'), '1')
        self.assertNotIn('Revoked Due Deck', rows)
        self.assertNotIn('Share Link Due Deck', rows)
        self.assertNotIn('Suspended Due Deck', rows)

    def test_due_decks_use_one_grouped_query_and_render_responsively(self):
        uid = self.user_session('due-query-owner')
        with self.app.app_context():
            for index in range(22):
                deck = create_deck(uid, f'Query Deck {index:02d}')
                card = add_card(deck.deck_id, 'Question', ['Answer'])
                db.session.add(CardMasteryProgress(
                    user_id=uid,
                    card_id=card.card_id,
                    status='learning',
                    next_review_at=self._due_at(index + 1),
                ))
            db.session.commit()

            statements = []

            def record(_conn, _cursor, statement, *_args):
                if statement.lstrip().upper().startswith('SELECT'):
                    statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                result = get_due_review_decks(uid, page=1)
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

        self.assertEqual(len(result['items']), 20)
        self.assertTrue(result['has_next'])
        self.assertEqual(len(statements), 1)
        self.assertIn('GROUP BY', statements[0].upper())
        self.assertIn('LIMIT', statements[0].upper())

        page = self.client.get('/master').get_data(as_text=True)
        self.assertIn('class="due-decks', page)
        self.assertIn('class="due-deck-list"', page)
        css = (
            Path(__file__).resolve().parent.parent / 'static' / 'app.css'
        ).read_text(encoding='utf-8')
        section = css[css.index('/* Decks due for review:'):]
        self.assertIn('grid-template-columns: minmax(0, 1fr);', section)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr));', section)
        self.assertIn('min-height: 44px;', section)
        self.assertIn('@media (min-width: 768px)', section)


if __name__ == '__main__':
    import unittest

    unittest.main()
