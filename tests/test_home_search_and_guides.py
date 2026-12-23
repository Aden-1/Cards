"""Focused regression tests for the homepage hero search and guide spacing."""

from pathlib import Path
import re

from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')


class HomeHeroSearchAndGuidesTests(CardsTestCase):
    def rule(self, selector):
        start = APP_CSS.index(selector)
        return APP_CSS[start:APP_CSS.index('}', start)]

    def test_home_hero_search_uses_accessible_icon_submit_inside_field(self):
        page = self.client.get('/').get_data(as_text=True)
        form = re.search(
            r'<form class="hero-search home-search".*?</form>', page, re.S,
        ).group(0)

        self.assertIn('action="/search"', form)
        self.assertIn('role="search"', form)
        self.assertIn('id="homeSearchInput"', form)
        self.assertRegex(form, r'<input[^>]+type="search"[^>]+name="q"')
        self.assertIn(
            '<button class="home-search-submit" type="submit" aria-label="Search">',
            form,
        )
        self.assertRegex(
            form,
            r'<svg[^>]*aria-hidden="true"[^>]*focusable="false">',
        )
        self.assertNotIn('>Search</button>', form)
        self.assertNotIn('home-cta', form)

        # The separate Search Library link remains outside the hero search form.
        self.assertIn(
            '<a class="btn-surface home-cta" href="/search">Search Library</a>',
            page,
        )
        self.assertNotIn('Search Library</a>', form)

        container_rule = self.rule('main[data-page="index"] .home-search {')
        self.assertIn('position: relative;', container_rule)
        input_rule = self.rule('main[data-page="index"] .home-search .form-control {')
        self.assertIn('padding-right: 3.5rem;', input_rule)
        submit_rule = self.rule('main[data-page="index"] .home-search-submit {')
        for declaration in (
            'position: absolute;',
            'right: 0.25rem;',
            'width: 44px;',
            'height: 44px;',
            'min-width: 44px;',
            'min-height: 44px;',
            'touch-action: manipulation;',
        ):
            self.assertIn(declaration, submit_rule)

        # Keep the browser's native search clear control available.
        self.assertNotIn('home-search .form-control::-webkit-search-cancel-button', APP_CSS)

    def test_guides_use_roomier_scoped_spacing_and_full_width_targets(self):
        page = self.client.get('/guides').get_data(as_text=True)
        self.assertIn('<div class="section-stack guide-sections">', page)
        details_tags = re.findall(r'<details[^>]*>', page)
        self.assertTrue(details_tags)
        for tag in details_tags:
            self.assertIn('guide-item', tag)
            self.assertNotIn('py-2', tag)

        sections_rule = self.rule('main[data-page="guides"] .guide-sections {')
        self.assertIn('gap: 1.5rem;', sections_rule)
        item_rule = self.rule('main[data-page="guides"] .guide-item {')
        self.assertIn('width: 100%;', item_rule)
        self.assertIn('padding: 0.75rem 0.35rem;', item_rule)
        summary_rule = self.rule('main[data-page="guides"] details > summary {')
        self.assertIn('width: 100%;', summary_rule)
        self.assertIn('min-height: 44px;', summary_rule)

        mobile_css = (ROOT / 'static' / 'mobile-controls.css').read_text(encoding='utf-8')
        self.assertIn('main details > summary', mobile_css)
        self.assertIn('min-height: 44px;', self.rule_mobile(mobile_css))

    def rule_mobile(self, css):
        start = css.index('main details > summary')
        return css[start:css.index('}', start)]
