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

    def test_home_guide_cards_use_concise_create_discover_practice_copy(self):
        home = self.client.get('/').get_data(as_text=True)

        for label, description in (
            ('Create', 'Build flashcards, quizzes, and collections.'),
            ('Discover', 'Explore study materials shared by others.'),
            ('Practice', 'Learn at your own pace and track your progress.'),
        ):
            with self.subTest(label=label):
                self.assertIn(
                    f'<div class="metric-card"><span class="metric-value">{label}</span>'
                    f'<span class="metric-label">{description}</span></div>',
                    home,
                )
        self.assertNotIn('Build and organize your own study decks', home)
        self.assertNotIn('Find public decks and quizzes by topic', home)
        self.assertNotIn('Study, play, quiz, and track your progress', home)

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

    def template(self, name):
        return (ROOT / 'templates' / name).read_text(encoding='utf-8')

    def test_redundant_page_kickers_are_removed_without_changing_content(self):
        search = self.client.get('/search').get_data(as_text=True)
        self.assertNotIn('<span class="page-kicker">Search Library</span>', search)
        self.assertIn('<h1 class="page-title">Search the public library</h1>', search)

        home = self.client.get('/').get_data(as_text=True)
        self.assertNotIn('<span class="page-kicker">Featured', home)
        for section in ('decks', 'quizzes', 'collections'):
            self.assertIn(f'Explore {section} from the community.', home)
        for metric in ('Create', 'Discover', 'Practice'):
            self.assertIn(f'<span class="metric-value">{metric}</span>', home)
        self.assertIn('<a class="btn-surface home-cta" href="/search">Search Library</a>', home)

        removed = {
            'edit.html': ('Manage', 'Library', 'New Deck', 'Import'),
            'edit_quiz.html': ('Manage', 'Library', 'New Quiz'),
            'collections.html': ('New',),
            'guides.html': ('Help',),
            'dashboard.html': ('Learning Dashboard',),
            'login.html': ('Account Access', 'Welcome Back'),
            'register.html': ('Join', 'Create Your Space'),
            'forgot_password.html': ('Account Recovery',),
            'reset_password.html': ('Secure Reset', 'New Password'),
            'quiz.html': ('Quiz Launcher', 'Deck Source', 'Custom Source'),
            'quiz_history.html': ('Learning Analytics',),
            'saved_decks.html': ('Personal Library',),
            'saved_quizzes.html': ('Personal Library',),
            'statistics.html': ('Your dashboard',),
            'view.html': ('Deck selection',),
        }
        for name, labels in removed.items():
            source = self.template(name)
            for label in labels:
                with self.subTest(template=name, label=label):
                    self.assertNotIn(f'<span class="page-kicker">{label}</span>', source)

        kept = {
            'collections.html': ('Manage',),
            'account.html': ('Account', 'Recovery', 'Security', 'Danger Zone', 'Study preferences'),
            'edit.html': ('Editing',),
            'edit_quiz.html': ('Editing',),
            'dashboard.html': ('Recommended next', 'All caught up', 'Start learning', 'Deck health'),
            'email_verification.html': ('Email verification',),
            'forgot_password.html': ('Recovery Email',),
            'import_preview.html': ('Import preview',),
            'library.html': ('Public library',),
            'match.html': ('Matching Game',),
            'master.html': ('Mastery Mode', 'Deck Snapshot'),
            'quiz.html': ('Practice quiz',),
            'review_queue.html': ('Scheduled Practice',),
            'reorder.html': ('Order Game',),
            'two_factor_challenge.html': ('Two-factor authentication',),
            'view.html': ('Public library', 'Adaptive Session'),
        }
        for name, labels in kept.items():
            source = self.template(name)
            for label in labels:
                with self.subTest(template=name, kept=label):
                    self.assertIn(f'<span class="page-kicker">{label}</span>', source)

    def rule_mobile(self, css):
        start = css.index('main details > summary')
        return css[start:css.index('}', start)]
