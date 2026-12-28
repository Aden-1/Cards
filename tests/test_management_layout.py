"""Regression coverage for management action rows and quiz visibility touch targets."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
EDIT_TEMPLATE = (ROOT / 'templates' / 'edit.html').read_text(encoding='utf-8')
EDIT_QUIZ_TEMPLATE = (ROOT / 'templates' / 'edit_quiz.html').read_text(encoding='utf-8')
IMPORT_PREVIEW_TEMPLATE = (ROOT / 'templates' / 'import_preview.html').read_text(encoding='utf-8')
SAVED_QUIZZES_TEMPLATE = (ROOT / 'templates' / 'saved_quizzes.html').read_text(encoding='utf-8')


class ManagementLayoutTests(unittest.TestCase):
    def section(self, start_marker, end_marker=None):
        start = APP_CSS.index(start_marker)
        end = APP_CSS.index(end_marker, start) if end_marker else len(APP_CSS)
        return APP_CSS[start:end]

    def test_responsive_action_rows_cover_management_pages_and_nested_controls(self):
        section = self.section(
            '/* Management action rows:',
            '/* Quiz editor disclosure:',
        )
        self.assertIn('@media (max-width: 640px)', section)
        for page in ('edit', 'edit_quiz_route', 'saved_quizzes'):
            self.assertIn(f'[data-page="{page}"]', section)
        self.assertIn('main[data-page="import_deck_preview"] .toolbar-row', section)
        self.assertIn('display: grid;', section)
        self.assertIn('grid-template-columns: minmax(0, 1fr);', section)
        self.assertIn('min-height: 44px;', section)
        self.assertIn('> :is(a, button, form)', section)
        self.assertIn('> :is(form, details) > :is(button, summary)', section)
        self.assertIn('.delete-confirm .deck-actions', section)
        self.assertIn('overflow-wrap: anywhere;', section)

    def test_nested_delete_details_stays_block_layout_in_phone_action_rows(self):
        section = self.section(
            '/* Management action rows:',
            '/* Quiz editor disclosure:',
        )
        rules = list(re.finditer(r'([^{}]+)\{([^{}]*)\}', section))
        flex_rules = [match for match in rules if 'display: flex;' in match.group(2)]
        self.assertTrue(flex_rules)
        for match in flex_rules:
            selectors = match.group(1)
            # Flex/centering may target summaries and inner buttons, never <details>.
            self.assertNotRegex(
                selectors,
                r'\.deck-actions\s*>\s*:is\([^)]*\bdetails\b[^)]*\)\s*(?:,|\Z)',
            )
            self.assertNotRegex(
                selectors,
                r'\.deck-actions\s*>\s*details\s*(?:,|\Z)',
            )
        details_rule = next(
            match.group(2)
            for match in rules
            if match.group(1).strip().endswith('.deck-card .deck-actions > details')
        )
        self.assertIn('display: block;', details_rule)
        self.assertIn('width: 100%;', details_rule)
        self.assertIn('min-width: 0;', details_rule)
        self.assertIn('max-width: 100%;', details_rule)
        self.assertNotIn('display: flex;', details_rule)

    def test_management_templates_keep_action_row_hooks(self):
        for template in (EDIT_TEMPLATE, EDIT_QUIZ_TEMPLATE, SAVED_QUIZZES_TEMPLATE):
            self.assertIn('class="deck-actions mt-auto"', template)
        self.assertIn('<details class="delete-confirm">', EDIT_TEMPLATE)
        self.assertIn('<details class="delete-confirm">', EDIT_QUIZ_TEMPLATE)
        self.assertIn(
            '<form method="post" action="{{ url_for(\'toggle_quiz_favorite\') }}" data-ajax="page">',
            SAVED_QUIZZES_TEMPLATE,
        )
        self.assertIn('<div class="toolbar-row">', IMPORT_PREVIEW_TEMPLATE)
        self.assertIn('>Confirm Import</button>', IMPORT_PREVIEW_TEMPLATE)
        self.assertIn('>Refresh preview</button>', IMPORT_PREVIEW_TEMPLATE)
        self.assertIn('>Cancel</a>', IMPORT_PREVIEW_TEMPLATE)

    def test_quiz_visibility_rows_have_44px_targets_on_coarse_and_mobile(self):
        section = self.section('/* Touch targets: quiz visibility checkbox rows')
        self.assertIn('@media (pointer: coarse), (max-width: 640px)', section)
        self.assertRegex(
            section,
            r'main\[data-page="edit_quiz_route"\] \.form-check\s*\{'
            r'[^}]*display:\s*flex;[^}]*min-height:\s*44px;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="edit_quiz_route"\] \.form-check-label\s*\{'
            r'[^}]*min-width:\s*44px;[^}]*min-height:\s*44px;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="edit_quiz_route"\] \.form-check \.form-check-input\s*\{'
            r'[^}]*width:\s*1\.25rem;[^}]*height:\s*1\.25rem;',
        )
        # Both create and edit visibility controls keep their label/selectors.
        self.assertIn('id="is_public" name="is_public"', EDIT_QUIZ_TEMPLATE)
        self.assertIn('id="editQuizPublic" name="is_public"', EDIT_QUIZ_TEMPLATE)
        self.assertIn('class="form-check-label" for="is_public"', EDIT_QUIZ_TEMPLATE)
        self.assertIn('class="form-check-label" for="editQuizPublic"', EDIT_QUIZ_TEMPLATE)


if __name__ == '__main__':
    unittest.main()
