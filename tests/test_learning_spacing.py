"""Regression coverage for mobile flashcard focus spacing and quiz ready widths."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
LEARNING_CSS = (ROOT / 'static' / 'learning.css').read_text(encoding='utf-8')


class LearningSpacingTests(unittest.TestCase):
    def section(self, start_marker, end_marker=None):
        start = APP_CSS.index(start_marker)
        end = APP_CSS.index(end_marker, start) if end_marker else len(APP_CSS)
        return APP_CSS[start:end]

    def test_mobile_flashcard_focus_hides_chrome_and_fills_the_viewport(self):
        section = self.section(
            '/* Mobile flashcard focus:',
            '/* Desktop quiz ready panel:',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus \.study-settings,\s*'
            r'body\.mobile-flashcards\.practice-focus \.study-deck-title,\s*'
            r'body\.mobile-flashcards\.practice-focus \.study-reader-hint\s*\{[^}]*display:\s*none;',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus main\s*\{[^}]*padding-block:\s*0;',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus main#main-content \.flash-stage\s*\{'
            r'[^}]*height:\s*100dvh;[^}]*padding:\s*0 !important;',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus \.study-reader\s*\{'
            r'[^}]*min-height:\s*0;[^}]*grid-template-rows:\s*auto minmax\(0, 1fr\) auto;',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus \.study-reader #studySection\s*\{'
            r'[^}]*grid-template-rows:\s*none;[^}]*grid-auto-rows:\s*minmax\(0, 1fr\);',
        )
        self.assertRegex(
            section,
            r'body\.mobile-flashcards\.practice-focus \.study-reader #studySection \.flash-pane\s*\{'
            r'[^}]*min-height:\s*0;',
        )
        # Every rule stays focus-scoped so normal mode restores settings/title after exit.
        self.assertNotRegex(section, r'(?m)^\s*\.study-(?:settings|deck-title|reader-hint)')
        # learning.css keeps the exit control fixed and reserves one reader top inset.
        self.assertIn('body.mobile-flashcards.practice-focus .focus-exit', LEARNING_CSS)
        self.assertIn('position: fixed;', LEARNING_CSS)
        self.assertIn(
            'padding-top: max(3.5rem, calc(env(safe-area-inset-top) + 3.25rem));',
            LEARNING_CSS,
        )
        self.assertNotIn('.focus-exit', section)

    def test_quiz_ready_panel_matches_picker_width_with_comfortable_controls(self):
        section = self.section(
            '/* Desktop quiz ready panel:',
            '/* Coarse-pointer tablets:',
        )
        ready = 'main[data-page="quiz"] section.surface:has(#ready_question_count)'
        self.assertIn(ready, section)
        self.assertRegex(
            section,
            r'main\[data-page="quiz"\] section\.surface:has\(#ready_question_count\)\s*\{'
            r'[^}]*max-width:\s*64rem;[^}]*margin-inline:\s*auto;',
        )
        self.assertRegex(
            section,
            r'main\[data-page="quiz"\] section\.surface:has\(#ready_question_count\) \.quiz-limits\s*\{'
            r'[^}]*max-width:\s*36rem;',
        )
        self.assertRegex(section, r'\.quiz-limits > \.quiz-launch-field\s*\{[^}]*max-width:\s*18rem;')
        self.assertRegex(
            section,
            r'\.quiz-timer-native,\s*'
            r'main\[data-page="quiz"\] section\.surface:has\(#ready_question_count\) \.quiz-timer-controls\s*\{'
            r'[^}]*max-width:\s*16rem;',
        )
        self.assertRegex(section, r'\.quiz-launch-actions\s*\{[^}]*max-width:\s*30rem;')
        # Ready-panel scoping only; timer behavior and other launcher states stay untouched.
        self.assertIn(':has(#ready_question_count)', section)
        self.assertNotIn('.quiz-timer-step', section)

    def test_coarse_tablet_summary_touch_targets_are_44px(self):
        marker = APP_CSS.index('/* Coarse-pointer tablets:')
        media_start = APP_CSS.index('@media (pointer: coarse) {', marker)
        depth = 0
        media_end = None
        for index in range(media_start, len(APP_CSS)):
            if APP_CSS[index] == '{':
                depth += 1
            elif APP_CSS[index] == '}':
                depth -= 1
                if depth == 0:
                    media_end = index + 1
                    break
        self.assertIsNotNone(media_end, 'Coarse-pointer media block must close.')
        section = APP_CSS[media_start:media_end]
        self.assertIn('@media (pointer: coarse)', section)
        for selector in (
            'main[data-page="master"] details > summary',
            'main[data-page="match"] details > summary',
            'main[data-page="quiz"] details.quiz-optional-filter > summary',
        ):
            self.assertIn(selector, section)
        self.assertIn('min-height: 44px;', section)
        self.assertNotIn('display:', section)


if __name__ == '__main__':
    unittest.main()
