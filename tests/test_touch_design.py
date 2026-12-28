"""Regression coverage for shared controls, disclosure icons and touch targets."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
MOBILE_CSS = (ROOT / 'static' / 'mobile-controls.css').read_text(encoding='utf-8')
EDITOR_CSS = (ROOT / 'static' / 'deck-editor.css').read_text(encoding='utf-8')
RATING_TEMPLATE = (ROOT / 'templates' / '_rating_card.html').read_text(encoding='utf-8')
EDIT_QUIZ_TEMPLATE = (ROOT / 'templates' / 'edit_quiz.html').read_text(encoding='utf-8')
STUDY_LIMIT_TEMPLATE = (ROOT / 'templates' / 'study_limit.html').read_text(encoding='utf-8')
VIEW_TEMPLATE = (ROOT / 'templates' / 'view.html').read_text(encoding='utf-8')
EXAM_TEMPLATE = (ROOT / 'templates' / '_exam.html').read_text(encoding='utf-8')
MASTER_TEMPLATE = (ROOT / 'templates' / 'master.html').read_text(encoding='utf-8')


class SharedControlsTests(unittest.TestCase):
    def test_dont_know_uses_neutral_styling_in_both_learning_modes(self):
        self.assertIn("('dont_know', \"Don't Know\", 'btn-surface')", RATING_TEMPLATE)
        self.assertNotIn("\"Don't Know\", 'btn-danger-surface'", RATING_TEMPLATE)

    def test_missing_disclosures_share_rotating_chevrons(self):
        marker = APP_CSS.index('/* Shared disclosure chevrons for Mastery/Match options')
        section = APP_CSS[marker:APP_CSS.index('/* Keep the study-limit and guest-study CTAs compact', marker)]
        for selector in (
            'main[data-page="master"] details > summary',
            'main[data-page="match"] details > summary',
            'main[data-page="statistics"] details > summary',
            'main[data-page="quiz"] details.quiz-optional-filter > summary',
        ):
            self.assertIn(selector, section)
        self.assertIn('content: "";', section)
        self.assertIn('transition: transform var(--transition-fast);', section)
        base_rule = section[:section.index('}') + 1]
        self.assertIn('position: relative;', base_rule)
        self.assertIn('padding-right: 1.75rem;', base_rule)
        # Rich summaries keep their original flex/inline child layout.
        self.assertNotIn('display:', base_rule)
        self.assertNotIn('justify-content:', base_rule)
        self.assertNotIn('gap:', base_rule)
        self.assertIn('<summary class="fw-semibold">Exam preparation', EXAM_TEMPLATE)
        self.assertIn('<time', EXAM_TEMPLATE)
        self.assertIn('<summary class="panel-header">', MASTER_TEMPLATE)
        self.assertIn('Show Cards</span>', MASTER_TEMPLATE)
        self.assertRegex(
            section,
            r'::after\s*\{[^}]*position:\s*absolute;[^}]*right:\s*0\.45rem;[^}]*'
            r'top:\s*50%;[^}]*transform:\s*translateY\(-50%\) rotate\(45deg\);',
        )
        self.assertRegex(
            section,
            r'main\[data-page="master"\] details\[open\] > summary::after,\s*'
            r'main\[data-page="match"\] details\[open\] > summary::after,\s*'
            r'main\[data-page="statistics"\] details\[open\] > summary::after,\s*'
            r'main\[data-page="quiz"\] details\.quiz-optional-filter\[open\] > summary::after\s*\{'
            r'[^}]*transform:\s*translateY\(-50%\) rotate\(225deg\);',
        )
        # Existing Guides and Study option chevrons stay in their original sections.
        self.assertNotIn('main[data-page="guides"]', section)
        self.assertNotIn('.study-options', section)

    def test_quiz_editor_correct_choices_use_label_targets(self):
        self.assertEqual(
            EDIT_QUIZ_TEMPLATE.count('<label class="input-group-text static-only-tick"'),
            2,
        )
        self.assertNotIn('<div class="input-group-text static-only-tick"', EDIT_QUIZ_TEMPLATE)

    def test_standalone_and_grid_cta_layout_stays_compact(self):
        marker = APP_CSS.index('/* Keep the study-limit and guest-study CTAs compact')
        section = APP_CSS[marker:APP_CSS.index('/* Touch targets: feedback', marker)]
        self.assertIn('study-limit-cta', STUDY_LIMIT_TEMPLATE)
        self.assertIn('guest-study-cta', VIEW_TEMPLATE)
        self.assertRegex(
            section,
            r'\.page-intro > \.study-limit-cta[^{]*\{[^}]*justify-self:\s*start;[^}]*width:\s*fit-content;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="view"\] \.section-stack > \.guest-study-cta[^{]*\{'
            r'[^}]*justify-self:\s*start;[^}]*width:\s*fit-content;',
        )
        self.assertNotIn('.page-intro > .btn-primary-surface', section)
        self.assertNotIn('.section-stack > .btn-primary-surface', section)
        for grid in ('.deck-grid', '.quiz-grid', '.public-grid'):
            self.assertIn(f'{grid} .deck-actions', section)
        self.assertIn('justify-content: center;', section)

    def test_feedback_and_link_button_touch_targets_are_44px(self):
        marker = APP_CSS.index('/* Touch targets: feedback close/label')
        section = APP_CSS[marker:]
        self.assertRegex(section, r'\.feedback-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;')
        self.assertRegex(section, r'\.feedback-dialog \.form-check\s*\{[^}]*min-height:\s*44px;')
        self.assertRegex(
            section,
            r'main a:is\(\.btn-surface, \.btn-primary-surface, \.btn-danger-surface, \.btn-ghost-surface\),\s*'
            r'main \.visual-picker-link\s*\{[^}]*display:\s*inline-flex;[^}]*min-height:\s*44px;',
        )

    def test_tablet_stars_and_editor_controls_have_44px_touch_targets(self):
        marker = MOBILE_CSS.index('/* Touch targets: tablet stars')
        section = MOBILE_CSS[marker:]
        self.assertIn('@media (pointer: coarse), (max-width: 640px)', section)
        self.assertIn('.star-rating-button', section)
        self.assertIn('width: 44px;', section)
        self.assertIn('height: 44px;', section)
        self.assertIn('.quiz-panel .option-row', section)
        # Stars and live quiz options live only in the shared touch block.
        self.assertEqual(MOBILE_CSS.count('.deck-star-rating {'), 1)
        self.assertEqual(MOBILE_CSS.count('.star-rating-button {'), 1)
        self.assertEqual(MOBILE_CSS.count('.deck-rating-login {'), 1)
        self.assertEqual(MOBILE_CSS.count('.quiz-panel .option-row {'), 1)
        self.assertEqual(MOBILE_CSS.count('.quiz-panel .option-checkbox {'), 1)
        self.assertIn('main[data-page="edit_quiz_route"] .input-group-sm > .form-control', section)
        self.assertIn('main[data-page="edit"] .form-check-label', section)
        self.assertIn('min-height: 44px;', section)
        self.assertRegex(
            section,
            r'\.quiz-panel \.option-checkbox\s*\{[^}]*width:\s*1\.25rem;[^}]*height:\s*1\.25rem;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="edit_quiz_route"\] \.static-only-tick \.form-check-input\s*\{'
            r'[^}]*width:\s*1\.25rem;[^}]*height:\s*1\.25rem;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="edit"\] \.form-check \.form-check-input\s*\{[^}]*width:\s*1\.25rem;[^}]*height:\s*1\.25rem;',
        )

        editor_marker = EDITOR_CSS.index('/* Touch targets: card trash')
        editor_section = EDITOR_CSS[editor_marker:]
        self.assertIn('.card-trash-button', editor_section)
        self.assertIn('min-width: 44px;', editor_section)
        self.assertIn('min-height: 44px;', editor_section)
        self.assertIn('.answer-row .delete-confirm > summary', editor_section)
        self.assertIn('.card-move-form > button', editor_section)
        self.assertIn('.delete-confirm-panel .btn-danger-surface', editor_section)


if __name__ == '__main__':
    unittest.main()
