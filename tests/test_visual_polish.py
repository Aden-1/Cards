"""Focused regression coverage for shared visual polish and accessibility fixes."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
PAGINATION_TEMPLATE = (ROOT / 'templates' / '_pagination.html').read_text(encoding='utf-8')
SEARCH_TEMPLATE = (ROOT / 'templates' / 'search.html').read_text(encoding='utf-8')
SEARCH_SECTION_TEMPLATE = (ROOT / 'templates' / '_search_section.html').read_text(encoding='utf-8')
LIBRARY_TEMPLATE = (ROOT / 'templates' / 'library.html').read_text(encoding='utf-8')
LOGIN_TEMPLATE = (ROOT / 'templates' / 'login.html').read_text(encoding='utf-8')
REGISTER_TEMPLATE = (ROOT / 'templates' / 'register.html').read_text(encoding='utf-8')
GUIDES_TEMPLATE = (ROOT / 'templates' / 'guides.html').read_text(encoding='utf-8')
ADMIN_TEMPLATES = {
    'admin_users.html': 'User account pages',
    'admin_audit_log.html': 'Audit log pages',
    'admin_featured_content.html': 'Featured deck pages',
    'admin_feedback.html': 'Feedback pages',
    'moderation_reports.html': 'Deck report pages',
    'moderation_quiz_reports.html': 'Quiz report pages',
}


class VisualPolishTests(unittest.TestCase):
    def test_dark_fields_use_theme_tokens_placeholders_arrows_and_focus(self):
        marker = APP_CSS.index('/* Keep dark fields on theme tokens')
        section = APP_CSS[marker:APP_CSS.index('/* Rounded option pickers', marker)]
        self.assertIn('background-color: var(--surface-strong);', section)
        self.assertIn('color: var(--ink);', section)
        self.assertIn('border-color: var(--line-strong);', section)
        self.assertIn('caret-color: var(--primary);', section)
        self.assertIn('color: var(--muted);', section)
        self.assertIn('stroke=\'%23a9b8db\'', section)
        self.assertNotIn('background-color: #ffffff;', section)
        supports = APP_CSS[APP_CSS.index('@supports (appearance: base-select)'):]
        self.assertRegex(
            supports,
            r':root\[data-theme="dark"\] select\.form-select:not\(\[multiple\]\):not\(\[size\]\)\s*\{'
            r'[^}]*background-image:\s*none;',
        )
        focus_start = APP_CSS.index('.form-check-input:focus,')
        focus = APP_CSS[focus_start:APP_CSS.index('}', focus_start) + 1]
        self.assertIn('border-color: var(--focus);', focus)
        self.assertIn('box-shadow: 0 0 0 0.25rem color-mix(in srgb, var(--focus) 25%, transparent);', focus)
        self.assertIn('outline: 2px solid var(--focus);', focus)

    def test_statistics_caption_is_above_table_and_readable_in_dark_mode(self):
        marker = APP_CSS.index('/* Keep the statistics caption readable')
        section = APP_CSS[marker:APP_CSS.index('/* A long URL or formula', marker)]
        self.assertIn('main[data-page="statistics"] .game-totals caption', section)
        self.assertIn('caption-side: top;', section)
        self.assertIn('color: var(--muted);', section)
        self.assertRegex(
            section,
            r':root\[data-theme="dark"\] main\[data-page="statistics"\] \.game-totals caption\s*\{[^}]*color:\s*var\(--ink\);',
        )

    def test_inline_links_are_recognizable_in_guides_and_auth_copy(self):
        marker = APP_CSS.index('.account-layout a[href^="#"],')
        section = APP_CSS[marker:APP_CSS.index('@media (max-width: 840px)', marker)]
        for selector in (
            '.auth-card .form-check-label a',
            '.auth-card .auth-help-link',
            'main[data-page="guides"] a:not(.btn-surface)',
        ):
            self.assertIn(selector, section)
        self.assertIn('color: var(--primary);', section)
        self.assertIn('text-decoration: underline;', section)
        self.assertNotIn('text-decoration-none', LOGIN_TEMPLATE)
        self.assertIn('policy_terms', REGISTER_TEMPLATE)
        self.assertIn('policy_privacy', REGISTER_TEMPLATE)
        self.assertIn('class="auth-help-link"', REGISTER_TEMPLATE)
        self.assertIn('https://help.quizlet.com', GUIDES_TEMPLATE)
        self.assertIn('mailto:help@email.cardslearning.app', GUIDES_TEMPLATE)
        self.assertIn("url_for('search')", GUIDES_TEMPLATE)

    def test_auth_hero_is_hidden_when_auth_grid_stacks_at_1024(self):
        blocks = re.findall(
            r'@media \(max-width: 1100px\) \{\n(.*?)\n\}',
            APP_CSS,
            re.S,
        )
        matching = [block for block in blocks if '.auth-grid > .hero-panel' in block]
        self.assertTrue(matching, 'no 1100px auth-grid hero rule')
        block = matching[0]
        self.assertRegex(
            block,
            r'\.auth-grid\s*>\s*\.hero-panel\s*\{[^}]*display:\s*none !important;',
        )
        for template in (LOGIN_TEMPLATE, REGISTER_TEMPLATE):
            self.assertIn('hero-panel d-none d-lg-block', template)

    def test_disabled_pagination_is_distinct_noninteractive_and_landmark_labeled(self):
        self.assertEqual(PAGINATION_TEMPLATE.count('pagination-disabled'), 2)
        self.assertEqual(PAGINATION_TEMPLATE.count('aria-disabled="true"'), 2)
        self.assertIn('default_labels.get(endpoint', PAGINATION_TEMPLATE)
        self.assertIn("'edit': 'Deck pages'", PAGINATION_TEMPLATE)
        self.assertIn("'edit_quiz_route': 'Quiz pages'", PAGINATION_TEMPLATE)
        self.assertIn("'saved_decks': 'Saved deck pages'", PAGINATION_TEMPLATE)
        self.assertIn("'saved_quizzes': 'Saved quiz pages'", PAGINATION_TEMPLATE)
        css = APP_CSS[APP_CSS.index('/* Disabled pagination arrows'):]
        css = css[:css.index('}') + 1]
        self.assertIn('.toolbar-row > .btn-surface.pagination-disabled', css)
        self.assertIn('pointer-events: none;', css)
        self.assertIn('cursor: not-allowed;', css)
        self.assertIn('border-style: dashed;', css)
        self.assertIn('transform: none;', css)
        for filename, label in ADMIN_TEMPLATES.items():
            template = (ROOT / 'templates' / filename).read_text(encoding='utf-8')
            self.assertIn(f"'{label}'", template, filename)

    def test_search_collection_rating_uses_shared_preview_summary(self):
        preview_template = (ROOT / 'templates' / '_preview.html').read_text(encoding='utf-8')
        self.assertIn('{% macro preview_rating(', preview_template)
        self.assertIn('<strong>Not rated</strong>', preview_template)
        self.assertIn(
            '{% from "_search_section.html" import render_search_section with context %}',
            SEARCH_TEMPLATE,
        )
        self.assertIn("rating_label='Collection rating'", SEARCH_SECTION_TEMPLATE)
        self.assertNotIn('>Rating</span>', SEARCH_SECTION_TEMPLATE)
        self.assertNotIn('>Collection rating (1–5 stars)<', SEARCH_SECTION_TEMPLATE)

    def test_pagination_layout_uses_stable_nav_class(self):
        self.assertIn(
            '<nav class="mt-4 pagination-nav" aria-label="{{ nav_label }}">',
            PAGINATION_TEMPLATE,
        )
        learning_css = (ROOT / 'static' / 'learning.css').read_text(encoding='utf-8')
        self.assertEqual(learning_css.count('nav.pagination-nav'), 8)
        self.assertNotIn('nav[aria-label="Collection pages"]', learning_css)

    def test_empty_public_library_state_spans_full_grid_width(self):
        self.assertIn('<p class="empty-card">No public {{ heading | lower }} yet.</p>', LIBRARY_TEMPLATE)
        marker = APP_CSS.index('/* Empty public library notices')
        section = APP_CSS[marker:APP_CSS.index('/* Keep the same actions and table headers', marker)]
        self.assertIn('main[data-page="library"] .public-grid > .empty-card', section)
        self.assertIn('grid-column: 1 / -1;', section)
        self.assertIn('width: 100%;', section)


if __name__ == '__main__':
    unittest.main()
