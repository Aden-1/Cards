"""Regression coverage for the targeted mobile controls stylesheet."""

from pathlib import Path

from services import add_card, create_deck
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent
MOBILE_CSS = (ROOT / 'static' / 'mobile-controls.css').read_text(encoding='utf-8')


class Batch5MobileControlsTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.user_session('batch5_owner')
        with self.app.app_context():
            deck = create_deck(self.owner, 'Batch 5 Public Deck', is_public=True)
            add_card(deck.deck_id, 'Batch 5 question', ['Batch 5 answer'])
            self.public_deck_id = deck.deck_id

    def rule(self, selector):
        start = MOBILE_CSS.index(selector)
        return MOBILE_CSS[start:MOBILE_CSS.index('}', start)]

    def assert_targeted_link(self, page, path):
        self.assertEqual(page.status_code, 200, path)
        html = page.get_data(as_text=True)
        self.assertIn('mobile-controls.css?v=', html, path)
        self.assertLess(
            html.index('app.css?v='),
            html.index('mobile-controls.css?v='),
            path,
        )
        return html

    def test_targeted_pages_load_mobile_controls_after_app_css(self):
        guest = self.app.test_client()
        for path in ('/guides', '/register', '/match'):
            self.assert_targeted_link(guest.get(path), path)

        for path in ('/dashboard', '/quiz/history', '/edit_quiz'):
            self.assert_targeted_link(self.client.get(path), path)

        public_deck = self.client.get(
            f'/public_deck?deck_id={self.public_deck_id}', follow_redirects=True,
        )
        html = self.assert_targeted_link(public_deck, '/public_deck')
        self.assertIn('class="star-rating-button', html)

        match_page = self.client.get('/match').get_data(as_text=True)
        self.assertLess(
            match_page.index('mobile-controls.css?v='),
            match_page.index('learning.css?v='),
        )

    def test_homepage_does_not_load_the_targeted_mobile_stylesheet(self):
        page = self.app.test_client().get('/')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('mobile-controls.css', page.get_data(as_text=True))

    def test_match_countdown_uses_non_overlapping_mobile_header(self):
        header_rule = self.rule('main[data-page="match"] #matchGrid .match-column-header')
        self.assertIn('display: grid;', header_rule)
        self.assertIn('grid-template-columns: minmax(0, 1fr) auto;', header_rule)
        self.assertIn('min-width: 0;', header_rule)
        self.assertIn(
            'min-width: 0;',
            self.rule('main[data-page="match"] #matchGrid .match-column-copy'),
        )
        self.assertIn(
            'max-width: 100%;',
            self.rule('main[data-page="match"] #matchGrid .match-column-copy .status-chip'),
        )
        timer_rule = self.rule('main[data-page="match"] #matchGrid .match-timer-shell')
        self.assertIn('flex: 0 0 auto;', timer_rule)
        self.assertIn('justify-self: end;', timer_rule)
        self.assertIn('@media (max-width: 430px)', MOBILE_CSS)

    def test_dashboard_quiz_history_and_edit_quiz_stats_use_mobile_grids(self):
        self.assertIn(
            'grid-template-columns: repeat(2, minmax(0, 1fr));',
            self.rule('main[data-page="dashboard"] .dashboard-metrics'),
        )
        for selector in (
            'main[data-page="quiz_history"] .metrics-grid',
            'main[data-page="edit_quiz_route"] .metrics-grid',
        ):
            self.assertIn(
                'grid-template-columns: repeat(3, minmax(0, 1fr));',
                self.rule(selector),
                selector,
            )

    def test_mobile_touch_targets_are_44px_for_summaries_stars_and_age_options(self):
        self.assertIn('min-height: 44px;', self.rule('main details > summary'))
        star_rule = self.rule('.star-rating-button')
        for declaration in ('width: 44px;', 'height: 44px;', 'min-height: 44px;'):
            self.assertIn(declaration, star_rule)
        age_rule = self.rule('.auth-card .form-check')
        self.assertIn('display: flex;', age_rule)
        self.assertIn('min-height: 44px;', age_rule)
        self.assertIn('min-height: 44px;', self.rule('.deck-rating-login'))

    def test_mobile_controls_stylesheet_does_not_change_nav_dropdowns(self):
        self.assertNotIn('.dropdown', MOBILE_CSS)
        self.assertNotIn('.nav-', MOBILE_CSS)
        self.assertNotIn('#nav', MOBILE_CSS)
