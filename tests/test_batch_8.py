"""Regression coverage for navbar search, favicon, and pre-paint theming."""

from pathlib import Path
import re

from extensions import db
from models import User
from tests.support import CardsTestCase

ROOT = Path(__file__).resolve().parent.parent


class Batch8NavThemeTests(CardsTestCase):
    def test_navbar_search_button_and_search_fields(self):
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        page = home.get_data(as_text=True)

        form_match = re.search(
            r'<form class="nav-search".*?</form>', page, re.S
        )
        self.assertIsNotNone(form_match)
        form = form_match.group(0)
        self.assertIn('action="/search"', form)
        self.assertIn('method="get"', form)
        self.assertIn('role="search"', form)
        self.assertRegex(
            form,
            r'<input[^>]+id="navSearchInput"[^>]+type="search"[^>]+name="q"',
        )
        self.assertIn('aria-label="Search decks and quizzes"', form)
        self.assertIn('enterkeyhint="search"', form)
        self.assertRegex(
            form,
            r'<button[^>]+class="nav-search-submit"[^>]+type="submit"',
        )
        self.assertIn('aria-label="Search"', form)

        # The navbar keeps the submit control visible on the right, with room
        # for the icon and placeholder text on small touch targets.
        css = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
        submit_start = css.index('.nav-search-submit {')
        submit_block = css[submit_start:submit_start + 500]
        self.assertIn('position: absolute', submit_block)
        self.assertIn('right:', submit_block)
        self.assertIn('touch-action: manipulation', submit_block)
        self.assertRegex(
            css,
            re.compile(
                r'\.nav-search \.form-control \{.*?'
                r'padding: 0\.5rem 2\.65rem 0\.5rem 2\.35rem;',
                re.S,
            ),
        )
        self.assertRegex(
            css,
            re.compile(
                r'\.nav-search \.form-control \{.*?min-height: 44px;',
                re.S,
            ),
        )

        # Home and public search fields stay named GET searches too.
        search = self.client.get('/search').get_data(as_text=True)
        self.assertIn('id="homeSearchInput"', page)
        self.assertIn('aria-label="Search decks, quizzes, or topics"', page)
        self.assertIn('id="publicSearchInput"', search)
        self.assertIn('aria-label="Search the public library"', search)
        self.assertIn('data-ajax="page"', search)
        for field_id in ('homeSearchInput', 'publicSearchInput'):
            markup = page if field_id == 'homeSearchInput' else search
            self.assertRegex(
                markup,
                rf'<input[^>]+id="{field_id}"[^>]+type="search"[^>]+name="q"',
            )
            self.assertIn('enterkeyhint="search"', markup)
            self.assertIn('autocomplete="off"', markup)

    def test_favicon_matches_navbar_c_mark(self):
        home = self.client.get('/').get_data(as_text=True)
        self.assertIn(
            'rel="icon" type="image/svg+xml" href="/static/favicon.svg"',
            home,
        )
        navbar_path = re.search(r'<path d="(M49 26\.5[^"]+)"', home)
        self.assertIsNotNone(navbar_path)

        favicon_path = ROOT / 'static' / 'favicon.svg'
        self.assertTrue(favicon_path.is_file())
        favicon = favicon_path.read_text(encoding='utf-8')
        self.assertIn(f'<path d="{navbar_path.group(1)}"', favicon)
        self.assertIn('stroke-linecap="round"', favicon)

        response = self.client.get('/static/favicon.svg')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'image/svg+xml')
        self.assertIn(b'<svg', response.data)

    def test_prepaint_theme_script_keeps_guest_default_light_before_paint(self):
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        page = home.get_data(as_text=True)
        csp = home.headers['Content-Security-Policy']
        self.assertIn("script-src 'self' 'nonce-", csp)
        self.assertNotIn('unsafe-inline', csp)

        theme_script = page.index("localStorage.getItem('cards-theme')")
        bootstrap_css = page.index('bootstrap.min.css')
        self.assertLess(theme_script, bootstrap_css)
        self.assertNotIn('prefers-color-scheme', page[:bootstrap_css])
        self.assertIn('validTheme(userTheme)', page)
        self.assertIn("setAttribute('data-theme'", page)
        self.assertIn('var authenticated = false;', page)
        self.assertIn("theme = savedTheme() || 'light';", page)
        # Signed-in account preferences win, then an explicit guest choice, then dark.
        self.assertIn("theme = validTheme(userTheme) || savedTheme() || 'dark';", page)

        css = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
        self.assertIn('color-scheme: dark;', css)
        self.assertIn('color-scheme: light;', css)

        app_js = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
        self.assertNotIn('prefers-color-scheme', app_js)
        self.assertIn("accountTheme || guestTheme || 'dark'", app_js)
        self.assertIn("guestTheme || 'light'", app_js)

    def test_prepaint_theme_defaults_guest_light_when_storage_is_blocked(self):
        page = self.client.get('/').get_data(as_text=True)
        before_css = page[:page.index('bootstrap.min.css')]

        self.assertIn('function savedTheme()', before_css)
        self.assertNotIn('prefersDarkTheme', before_css)
        self.assertIn("localStorage.getItem('cards-theme')", before_css)
        self.assertNotIn('matchMedia', before_css)
        self.assertRegex(before_css, r"theme = savedTheme\(\) \|\| 'light';")

    def test_authenticated_light_theme_is_available_before_paint(self):
        user_id = self.user_session('batch8_light_user')
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.theme_preference = 'light'
            db.session.commit()

        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('var authenticated = true;', page)
        self.assertIn('var userTheme = "light";', page)
        nonce = re.search(r'<script nonce="([^"]+)">', page).group(1)
        self.assertIn(f"'nonce-{nonce}'", response.headers['Content-Security-Policy'])


if __name__ == '__main__':
    import unittest
    unittest.main()
