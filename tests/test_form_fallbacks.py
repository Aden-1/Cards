"""Regression checks for server-rendered form and fallback behavior."""

from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

from services import add_card, create_deck
from tests.support import CardsTestCase

ROOT = Path(__file__).resolve().parents[1]
POST_FORM_TEMPLATES = (
    'master.html',
    '_exam.html',
    'edit.html',
    'edit_quiz.html',
    'admin_users.html',
    'admin_performance.html',
    'admin_featured_content.html',
)


class _PostForms(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self._form = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'form':
            self._form = {
                'method': (attributes.get('method') or 'get').lower(),
                'action': attributes.get('action') or '',
                'csrf': False,
            }
            self.forms.append(self._form)
        elif tag == 'input' and self._form is not None:
            if (
                attributes.get('name') == 'csrf_token'
                and attributes.get('type') == 'hidden'
                and 'ensure_csrf_token()' in (attributes.get('value') or '')
            ):
                self._form['csrf'] = True

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == 'form':
            self._form = None


class FormFallbackTests(unittest.TestCase):
    def test_every_post_form_has_a_hidden_csrf_token(self):
        for name in POST_FORM_TEMPLATES:
            parser = _PostForms()
            parser.feed((ROOT / 'templates' / name).read_text(encoding='utf-8'))
            posts = [form for form in parser.forms if form['method'] == 'post']
            if name != 'admin_performance.html':
                self.assertTrue(posts, name)
            for form in posts:
                with self.subTest(template=name, action=form['action']):
                    self.assertTrue(
                        form['csrf'],
                        f'{name} POST form {form["action"]} needs hidden ensure_csrf_token()',
                    )

    def test_admin_table_wrappers_are_named_keyboard_regions(self):
        expected_labels = {
            'admin_users.html': 'User accounts',
            'admin_performance.html': 'Request performance',
            'admin_featured_content.html': 'Featured public decks',
        }
        for name, label in expected_labels.items():
            template = (ROOT / 'templates' / name).read_text(encoding='utf-8')
            match = re.search(r'<div class="table-responsive"[^>]*>', template)
            self.assertIsNotNone(match, name)
            wrapper = match.group(0)
            self.assertIn('role="region"', wrapper)
            self.assertIn(f'aria-label="{label}"', wrapper)
            self.assertIn('tabindex="0"', wrapper)

    def test_public_collection_mirrors_wait_for_picker_javascript(self):
        template = (ROOT / 'templates' / 'public_collection.html').read_text(encoding='utf-8')
        self.assertIn('action="{{ url_for(\'study_together\') }}" method="get"', template)
        self.assertIn('name="deck"', template)
        self.assertRegex(
            template,
            r'<label[^>]*data-collection-preview-mirror[^>]*\bhidden\b',
        )
        self.assertIn("document.querySelector('[data-collection-start]')", template)
        self.assertIn('start.disabled', template)
        self.assertIn('mirror.hidden = false;', template)


class ExamPrepVisibilityTests(CardsTestCase):
    def test_exam_prep_stays_open_in_active_exam_strategy_after_refresh(self):
        owner = self.user_session('exam_fallback_owner')
        with self.app.app_context():
            deck = create_deck(owner, 'Exam Fallback Deck')
            card = add_card(deck.deck_id, 'Exam question', ['Exam answer'])
            deck_id, card_id, slug = deck.deck_id, card.card_id, deck.slug

        initial = self.client.get(f'/decks/{slug}/master?strategy=exam')
        self.assertEqual(initial.status_code, 200)
        self.assertIn(
            '<details class="surface p-3 p-md-4 active-game master-options mt-3" open>',
            initial.get_data(as_text=True),
        )
        self.assertRegex(
            initial.get_data(as_text=True),
            r'<details class="surface p-3 my-3"\s+open>',
        )

        # Rating redirects and replaces main via AJAX with fresh server markup.
        refreshed = self.client.post(
            '/master/rate',
            data={
                'deck_id': deck_id,
                'card_id': card_id,
                'rating': 'understood',
                'strategy': 'exam',
            },
            headers=self.csrf(),
            follow_redirects=True,
        )
        self.assertEqual(refreshed.status_code, 200)
        page = refreshed.get_data(as_text=True)
        self.assertIn(
            '<details class="surface p-3 p-md-4 active-game master-options mt-3" open>',
            page,
        )
        self.assertRegex(page, r'<details class="surface p-3 my-3"\s+open>')


class DeckEditorAnswerConfirmationTests(unittest.TestCase):
    def test_remove_answer_confirmation_stays_inside_narrow_cards(self):
        stylesheet = (ROOT / 'static' / 'deck-editor.css').read_text(encoding='utf-8')
        marker = stylesheet.index('/* Keep the open answer confirmation inside narrow card columns. */')
        section = stylesheet[marker:stylesheet.index('main[data-page="edit"] #deck-editor #editableCardsList .card-actions', marker)]
        section = re.sub(r'/\*.*?\*/', '', section, flags=re.S)

        # Rules stay scoped to the editor's answer confirmation so other pages are untouched.
        for selector in re.findall(r'([^{}]+)\{', section):
            self.assertIn(
                'main[data-page="edit"] #deck-editor #editableCardsList .answer-row .delete-confirm',
                selector.strip(),
            )
        self.assertRegex(section, r'\.delete-confirm\[open\]\s*\{[^}]*flex:\s*1 1 100%;')
        self.assertRegex(section, r'\.delete-confirm\[open\]\s*\{[^}]*min-width:\s*0;')
        self.assertRegex(section, r'\.delete-confirm\[open\]\s*\{[^}]*max-width:\s*100%;')
        self.assertRegex(section, r'\.delete-confirm-panel\s*\{[^}]*box-sizing:\s*border-box;')
        self.assertRegex(section, r'\.delete-confirm-panel\s*\{[^}]*width:\s*100%;')
        self.assertRegex(section, r'\.delete-confirm-panel\s*\{[^}]*max-width:\s*100%;')
        self.assertRegex(section, r'\.delete-confirm-panel\s*\{[^}]*overflow-wrap:\s*anywhere;')
        self.assertRegex(section, r'\.delete-confirm-panel\s+form\s*\{[^}]*max-width:\s*100%;')
        self.assertRegex(section, r'\.btn-danger-surface\s*\{[^}]*white-space:\s*normal;')


if __name__ == '__main__':
    unittest.main()
