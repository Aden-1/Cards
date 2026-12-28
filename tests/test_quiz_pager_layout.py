"""Regression checks for the compact phone layout of the active quiz pager."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class QuizPagerLayoutTests(unittest.TestCase):
    def setUp(self):
        self.template = (ROOT / 'templates' / 'quiz.html').read_text(encoding='utf-8')
        self.styles = (ROOT / 'static' / 'learning.css').read_text(encoding='utf-8')

    def test_pager_keeps_accessible_arrows_and_labeled_status(self):
        nav = re.search(r'<nav[^>]*id="quizPager"[^>]*>', self.template).group(0)
        self.assertIn('aria-label="Quiz pages"', nav)

        prev_button = re.search(r'<button[^>]*id="quizPrevPage"[^>]*>.*?</button>', self.template, re.S).group(0)
        next_button = re.search(r'<button[^>]*id="quizNextPage"[^>]*>.*?</button>', self.template, re.S).group(0)
        for button, label, arrow in ((prev_button, 'Previous page', '←'), (next_button, 'Next page', '→')):
            self.assertIn('type="button"', button)
            self.assertIn(f'aria-label="{label}"', button)
            self.assertIn(arrow, button)
            self.assertIn('class="quiz-pager-label"', button)

        self.assertRegex(
            self.template,
            r'<p id="quizPageStatus"[^>]*role="status"[^>]*aria-live="polite"',
        )
        self.assertIn('quiz-pager-status', self.template)

    def test_pager_navigation_focuses_first_new_question_without_initial_focus(self):
        script = (ROOT / 'static' / 'quiz.js').read_text(encoding='utf-8')
        render_page = script[script.index('function renderPage'):script.index('function changePage')]
        change_page = script[script.index('function changePage'):script.index('// Wire the bottom pager')]
        setup_pager = script[script.index('function setupPager'):script.index('function saveLocalDraft')]
        self.assertIn('firstQuestion.tabIndex = -1;', change_page)
        self.assertIn('firstQuestion.focus({ preventScroll: true });', change_page)
        self.assertIn("firstQuestion.scrollIntoView({ block: 'start' });", change_page)
        self.assertNotIn('.focus(', render_page)
        self.assertNotIn('.focus(', setup_pager)

    def test_phone_pager_stays_on_one_row_with_44px_targets_and_long_counts(self):
        # Extract the narrow-phone media block that holds the quiz pager rules.
        marker = self.styles.index('/* Fit the active quiz pager')
        media_start = self.styles.rfind('@media (max-width: 430px)', 0, marker)
        self.assertGreaterEqual(media_start, 0, 'Quiz pager rules must stay inside the phone media query.')
        block_start = self.styles.index('{', media_start)
        depth = 0
        block_end = None
        for index in range(block_start, len(self.styles)):
            if self.styles[index] == '{':
                depth += 1
            elif self.styles[index] == '}':
                depth -= 1
                if depth == 0:
                    block_end = index
                    break
        self.assertIsNotNone(block_end, 'Phone media query must close correctly.')
        mobile_block = self.styles[block_start:block_end + 1]
        self.assertIn('/* Fit the active quiz pager', mobile_block)
        self.assertIn('grid-template-columns: 44px minmax(0, 1fr) 44px;', mobile_block)
        self.assertRegex(mobile_block, r'#quizPager\s*\{[^}]*display:\s*grid;')
        self.assertRegex(mobile_block, r'#quizPager\[hidden\]\s*\{[^}]*display:\s*none;')
        self.assertRegex(
            mobile_block,
            r'#quizPager\s*>\s*button\s*\{[^}]*min-height:\s*44px;',
        )
        self.assertRegex(mobile_block, r'#quizPager\s*>\s*button\s*\{[^}]*width:\s*44px;')
        self.assertRegex(mobile_block, r'#quizPager\s*\.\s*quiz-pager-status\s*\{[^}]*min-width:\s*0;')
        self.assertRegex(mobile_block, r'#quizPager\s*\.\s*quiz-pager-status\s*\{[^}]*overflow-wrap:\s*anywhere;')
        # Keep keyboard focus indicators supplied by the shared focus-visible rule.
        self.assertNotIn('outline: none', mobile_block)
        self.assertNotIn('outline: 0', mobile_block)


if __name__ == '__main__':
    unittest.main()
