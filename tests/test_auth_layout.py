"""Focused layout tests for the auth pages' form-first breakpoints."""

from pathlib import Path
import re

from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')


class AuthLayoutTests(CardsTestCase):
    def test_auth_form_card_comes_before_hero_on_every_page(self):
        for path in ('/login', '/register', '/forgot-password', '/reset-password'):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200, path)
            html = page.get_data(as_text=True)
            section = re.search(
                r'<section class="auth-grid[^"]*">(.*?)</section>',
                html,
                re.S,
            ).group(1)
            card = re.search(r'<article\b[^>]*\bauth-card\b', section)
            hero = re.search(r'<article\b[^>]*\bhero-panel\b', section)
            self.assertIsNotNone(card, path)
            self.assertIsNotNone(hero, path)
            self.assertLess(card.start(), hero.start(), path)

    def test_auth_grid_stacks_after_1100_and_keeps_two_columns_above(self):
        base = re.search(r'\.auth-grid\s*\{([^}]*)\}', APP_CSS).group(1)
        self.assertIn('grid-template-columns: minmax(0, 1fr) minmax(0, 0.92fr);', base)

        # Several 1100px breakpoints exist; select the one that actually
        # targets the auth grid instead of stopping at the dashboard block.
        media_blocks = re.findall(
            r'@media \(max-width: 1100px\) \{\n(.*?)\n\}',
            APP_CSS,
            re.S,
        )
        stacked = next(
            (block for block in media_blocks if '.auth-grid' in block),
            None,
        )
        self.assertIsNotNone(stacked, 'no 1100px breakpoint targets .auth-grid')
        self.assertRegex(
            stacked,
            r'\.auth-grid\b[^{]*\{[^}]*grid-template-columns:\s*1fr;',
        )
