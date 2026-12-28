"""Regression tests for responsive public and shared deck card grids."""

import re
from html import unescape
from pathlib import Path

from models import Deck, DeckShareLink, db
from services import add_card, create_deck, create_user
from tests.support import CardsTestCase


class DeckGridTests(CardsTestCase):
    def _deck(self, count=25, *, is_public=True, username='grid-owner'):
        with self.app.app_context():
            owner = create_user(username, 'password12345')
            deck = create_deck(
                owner.user_id, f'{username} deck', is_public=is_public,
            )
            for index in range(1, count + 1):
                add_card(
                    deck.deck_id,
                    f'Grid Question {index:02d}',
                    [f'Grid Answer {index:02d}'],
                )
            db.session.commit()
            return deck.deck_id, db.session.get(Deck, deck.deck_id).slug

    def _next_href(self, html, marker):
        start = html.index(marker)
        block = html[start:]
        next_block = block.find('data-deck-grid-pagination=', 1)
        if next_block != -1:
            block = block[:next_block]
        match = re.search(r'<a[^>]*href="([^"]+)"[^>]*rel="next"', block)
        self.assertIsNotNone(match, marker)
        return unescape(match.group(1))

    def test_public_deck_keeps_ten_default_and_adds_hidden_twenty_controls(self):
        deck_id, slug = self._deck(25)
        response = self.client.get(f'/decks/{slug}')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        # No-JS visitors receive the original ten-card page only; the remaining
        # cards live in an inert template for desktop enhancement.
        visible, template = html.split('<template data-deck-grid-desktop-extra>', 1)
        template = template.split('</template>', 1)[0]
        self.assertEqual(visible.count('class="card-editor-item'), 10)
        self.assertIn('Grid Question 01', visible)
        self.assertIn('Grid Question 10', visible)
        self.assertNotIn('Grid Question 11', visible)
        self.assertEqual(template.count('class="card-editor-item'), 10)
        self.assertIn('Grid Question 11', template)
        self.assertIn('Grid Question 20', template)
        self.assertNotIn('Grid Question 21', template)
        self.assertIn('data-deck-grid', visible)
        self.assertRegex(html, r'deck-grid\.css\?v=[0-9a-f]{16}')
        self.assertRegex(html, r'deck-grid\.js\?v=[0-9a-f]{16}')
        self.assertIn('data-deck-grid-pagination="default"', html)
        self.assertIn('data-deck-grid-pagination="desktop" hidden', html)

        default_next = self._next_href(
            html, 'data-deck-grid-pagination="default"',
        )
        self.assertIn('page=2', default_next)
        self.assertIn('page_size=10', default_next)
        desktop_next = self._next_href(
            html, 'data-deck-grid-pagination="desktop"',
        )
        self.assertIn('page=2', desktop_next)
        self.assertIn('page_size=20', desktop_next)

        # Deep links keep standard page numbers when requesting twenty at once.
        second = self.client.get(f'/decks/{slug}?page=2')
        self.assertEqual(second.status_code, 200)
        second_html = second.get_data(as_text=True)
        self.assertEqual(second_html.count('class="card-editor-item'), 10)
        self.assertIn('Grid Question 11', second_html)
        self.assertNotIn('Grid Question 21', second_html)

        twenty = self.client.get(f'/decks/{slug}?page_size=20')
        self.assertEqual(twenty.status_code, 200)
        twenty_html = twenty.get_data(as_text=True)
        self.assertEqual(twenty_html.count('class="card-editor-item'), 20)
        self.assertIn('Grid Question 20', twenty_html)
        self.assertNotIn('Grid Question 21', twenty_html)

        last = self.client.get(f'/decks/{slug}?page=2&page_size=20')
        self.assertEqual(last.status_code, 200)
        last_html = last.get_data(as_text=True)
        self.assertEqual(last_html.count('class="card-editor-item'), 5)
        self.assertIn('Grid Question 21', last_html)
        self.assertIn('Grid Question 25', last_html)
        self.assertNotIn('Grid Question 20', last_html)

    def test_shared_deck_pagination_preserves_token_on_both_page_sizes(self):
        deck_id, _ = self._deck(25, is_public=False, username='shared-grid')
        with self.app.app_context():
            link = DeckShareLink(
                token='grid-share-token', deck_id=deck_id, permission='copy',
            )
            db.session.add(link)
            db.session.commit()

        response = self.client.get('/s/grid-share-token')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        visible, template = html.split('<template data-deck-grid-desktop-extra>', 1)
        template = template.split('</template>', 1)[0]
        self.assertEqual(visible.count('class="card-editor-item'), 10)
        self.assertNotIn('Grid Question 11', visible)
        self.assertIn('Grid Question 11', template)

        default_next = self._next_href(
            html, 'data-deck-grid-pagination="default"',
        )
        self.assertTrue(default_next.startswith('/s/grid-share-token?'))
        self.assertIn('page_size=10', default_next)
        desktop_next = self._next_href(
            html, 'data-deck-grid-pagination="desktop"',
        )
        self.assertTrue(desktop_next.startswith('/s/grid-share-token?'))
        self.assertIn('page_size=20', desktop_next)

        second = self.client.get(
            '/s/grid-share-token?page=1&page_size=20',
        )
        self.assertEqual(second.status_code, 200)
        self.assertIn(
            'Grid Question 20', second.get_data(as_text=True),
        )

    def test_grid_assets_are_responsive_and_avoid_reloads_or_duplicate_fetches(self):
        root = Path(__file__).resolve().parents[1] / 'static'
        css = (root / 'deck-grid.css').read_text(encoding='utf-8')
        script = (root / 'deck-grid.js').read_text(encoding='utf-8')

        self.assertIn('grid-template-columns: minmax(0, 1fr);', css)
        self.assertIn('@media (min-width: 992px)', css)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr));', css)
        self.assertIn('matchMedia(\'(min-width: 992px)\')', script)
        self.assertIn("addEventListener('change'", script)
        self.assertIn('pushState', script)
        self.assertIn('replaceState', script)
        self.assertIn('desktop-extra', script)
        self.assertIn("referrerPolicy: 'no-referrer'", script)
        self.assertIn("cache: 'no-store'", script)
        self.assertNotIn('location.reload', script)
        self.assertNotIn('localStorage', script)
        self.assertNotIn('sessionStorage', script)
