"""Layout and behavior coverage for the redesigned desktop deck editor."""

from pathlib import Path
import re

from models import db
from services import add_card, create_deck
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parents[1]
EDITOR_CSS = (ROOT / 'static' / 'deck-editor.css').read_text(encoding='utf-8')
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')
EDIT_TEMPLATE = (ROOT / 'templates' / 'edit.html').read_text(encoding='utf-8')
QUIZ_EDIT_TEMPLATE = (ROOT / 'templates' / 'edit_quiz.html').read_text(encoding='utf-8')


class DeckEditorLayoutTests(CardsTestCase):
    def make_deck(self, owner, name, *, sortable=True):
        with self.app.app_context():
            deck = create_deck(owner, name, sortable=sortable)
            return deck.deck_id

    def test_deck_list_uses_ordered_and_unordered_badges(self):
        owner = self.user_session('editor-list-badges')
        self.make_deck(owner, 'Ordered list deck', sortable=True)
        self.make_deck(owner, 'Unordered list deck', sortable=False)

        response = self.client.get('/edit')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('>Ordered</span>', page)
        self.assertIn('>Unordered</span>', page)
        self.assertNotIn('>Sorted</span>', page)
        self.assertNotIn('>Shuffled</span>', page)

        # The editor-only stylesheet is not pulled into the deck list.
        self.assertNotIn('deck-editor.css', page)

    def test_editor_stylesheet_is_loaded_only_for_an_open_deck_and_is_csp_safe(self):
        owner = self.user_session('editor-stylesheet')
        deck_id = self.make_deck(owner, 'Styled editor deck')

        editor = self.client.get(f'/edit?deck_id={deck_id}')
        self.assertEqual(editor.status_code, 200)
        page = editor.get_data(as_text=True)
        self.assertRegex(
            page,
            r'<link href="/static/deck-editor\.css\?v=[0-9a-f]{16}" rel="stylesheet">',
        )
        self.assertLess(page.index('app.css?v='), page.index('deck-editor.css?v='))

        csp = editor.headers['Content-Security-Policy']
        self.assertIn("style-src 'self'", csp)
        self.assertNotIn('unsafe-inline', csp)
        # No inline style attributes or blocks are introduced into the template.
        self.assertIsNone(re.search(r'<style\b|\bstyle\s*=', EDIT_TEMPLATE, re.I))

        for path in ('/', '/edit', '/edit?action=new', '/edit?action=import'):
            other = self.client.get(path)
            self.assertEqual(other.status_code, 200, path)
            self.assertNotIn('deck-editor.css', other.get_data(as_text=True), path)

    def test_tool_groups_are_closed_and_ordered_for_desktop(self):
        owner = self.user_session('editor-tools')
        with self.app.app_context():
            deck = create_deck(owner, 'Grouped tools deck', sortable=True)
            add_card(deck.deck_id, 'Grouped question', ['Grouped answer'])
            create_deck(owner, 'Bulk destination deck')
            deck_id = deck.deck_id

        response = self.client.get(f'/edit?deck_id={deck_id}')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)

        for tool_id in (
            'deck-settings', 'sharing', 'deck-export', 'bulk-card-tools', 'add-card',
        ):
            tag = re.search(
                rf'<details\b[^>]*id="{tool_id}"[^>]*>', page, re.S,
            )
            self.assertIsNotNone(tag, tool_id)
            self.assertNotRegex(tag.group(0), r'\bopen\b', tool_id)

        labels = (
            'id="deck-settings"', '>Deck settings<',
            'id="sharing"', '>Sharing and co-authors<',
            'id="deck-export"', '>Export deck<',
            'id="bulk-card-tools"', '>Bulk card tools<',
            'id="add-card"', '>Add card<',
            'id="editableCardsList"',
        )
        positions = [page.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(
            page.index('id="deck-settings"'),
            page.index('id="sharing"'),
        )
        self.assertLess(
            page.index('id="deck-export"'),
            page.index('id="bulk-card-tools"'),
        )
        self.assertEqual(page.count('<div class="deck-editor-tool-row">'), 2)
        # Add card is the last details block immediately before the cards list.
        self.assertRegex(
            page,
            r'</details>\s*<div class="cards-list-stack deck-cards-list" '
            r'id="editableCardsList"',
        )
        self.assertIn('action="/add_card"', page)
        self.assertIn('id="question"', page)
        self.assertIn('id="answersInput"', page)
        self.assertIn('data-make-blank', page)

    def test_card_previews_keep_interactions_and_use_trash_and_concise_edit(self):
        owner = self.user_session('editor-cards')
        with self.app.app_context():
            deck = create_deck(owner, 'Interactive cards deck', sortable=True)
            first = add_card(deck.deck_id, 'First card question', ['Paris', 'France'])
            second = add_card(deck.deck_id, 'Second card question', ['Madrid'])
            create_deck(owner, 'Bulk target deck')
            deck_id = deck.deck_id
            first_id = first.card_id
            second_id = second.card_id

        response = self.client.get(f'/edit?deck_id={deck_id}')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('card-editor-item sortable-card', page)
        self.assertIn('class="drag-grip"', page)
        self.assertIn("closest('.card-delete-confirm')", page)
        self.assertNotIn('Delete Card</summary>', page)
        self.assertNotIn('Edit Question + Answers', page)
        self.assertIn('<summary class="btn-primary-surface card-edit-summary">Edit</summary>', page)

        # Bulk controls and their association with per-card checkboxes survive.
        self.assertIn('action="/cards/bulk"', page)
        self.assertIn('id="bulkCardForm"', page)
        self.assertIn('id="toggleAllCards"', page)
        self.assertIn('id="bulkCardAction"', page)
        self.assertIn('id="bulkTargetDeck"', page)
        self.assertIn('form="bulkCardForm"', page)
        self.assertIn('>Bulk target deck<', page)

        for card_id, question, answers in (
            (first_id, 'First card question', ('Paris', 'France')),
            (second_id, 'Second card question', ('Madrid',)),
        ):
            block = re.search(
                rf'<article class="card-editor-item[^>]*data-card-id="{card_id}".*?</article>',
                page,
                re.S,
            )
            self.assertIsNotNone(block, card_id)
            card = block.group(0)

            # The visible identifier is numeric; its accessible label keeps context.
            self.assertRegex(
                card,
                rf'<span class="card-editor-id" aria-label="Card #{card_id}">{card_id}</span>',
            )
            self.assertIn(f'aria-label="Select {question}"', card)
            self.assertIn(question, card)
            self.assertIn(
                f'<span class="visually-hidden card-editor-position" '
                f'data-role="card-position">Position ',
                card,
            )

            # Trash icon keeps its accessible name and existing confirmation form.
            self.assertIn(f'aria-label="Delete card {card_id}"', card)
            self.assertIn('class="card-trash-icon"', card)
            self.assertIn('Delete this card and all of its answers?', card)
            self.assertRegex(
                card,
                r'<form method="post" action="/delete_card" data-ajax="page">'
                rf'\s*<input type="hidden" name="card_id" value="{card_id}">',
            )
            self.assertIn('Yes, delete card', card)

            # Answers, removal confirmation, move controls and edit form stay intact.
            for answer in answers:
                self.assertIn(answer, card)
            self.assertIn(', '.join(answers), card)
            self.assertIn('action="/delete_answer"', card)
            self.assertIn('name="context" value="edit"', card)
            self.assertIn('>Remove answer</summary>', card)
            self.assertIn('action="/move_card"', card)
            self.assertIn('>Move up</button>', card)
            self.assertIn('>Move down</button>', card)
            self.assertIn('action="/edit_card"', card)
            self.assertIn('track-unsaved-form', card)
            self.assertIn('data-make-blank', card)
            self.assertIn('>Save Changes</button>', card)

            if card_id == first_id:
                self.assertRegex(
                    card,
                    r'aria-label="Move up: First card question"[^>]*disabled>Move up</button>',
                )
            else:
                self.assertRegex(
                    card,
                    r'aria-label="Move down: Second card question"[^>]*disabled>Move down</button>',
                )

    def test_suspended_deck_keeps_owner_controls_but_hides_sharing(self):
        owner = self.user_session('editor-suspended')
        with self.app.app_context():
            deck = create_deck(owner, 'Suspended editor deck')
            add_card(deck.deck_id, 'Suspended question', ['Suspended answer'])
            deck.is_suspended = True
            db.session.commit()
            deck_id = deck.deck_id

        response = self.client.get(f'/edit?deck_id={deck_id}')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('id="deck-settings"', page)
        self.assertIn('action="/edit_deck"', page)
        self.assertNotIn('Sharing and co-authors', page)
        self.assertNotIn('id="sharing"', page)
        self.assertIn('Visibility: suspended by moderation.', page)
        self.assertIn('<input type="hidden" name="is_public" value="">', page)

    def test_editor_css_is_scoped_responsive_and_keeps_chevrons_inline(self):
        self.assertRegex(
            EDITOR_CSS,
            r'main\[data-page="edit"\] #deck-editor #editableCardsList \{\s*'
            r'grid-template-columns: minmax\(0, 1fr\);',
        )
        self.assertRegex(
            EDITOR_CSS,
            r'@media \(min-width: 992px\) \{\s*'
            r'main\[data-page="edit"\] #deck-editor #editableCardsList \{\s*'
            r'grid-template-columns: repeat\(2, minmax\(0, 1fr\)\);',
        )
        mobile = EDITOR_CSS[EDITOR_CSS.index('@media (max-width: 820px)'):]
        self.assertIn(
            'grid-template-columns: minmax(0, 1fr);',
            mobile,
        )
        self.assertRegex(
            mobile,
            r'\.deck-editor-tool-row \{\s*grid-template-columns: minmax\(0, 1fr\);',
        )
        self.assertRegex(
            mobile,
            r'#editableCardsList \{\s*grid-template-columns: minmax\(0, 1fr\);',
        )

        # Custom chevrons stay inline beside labels and native markers are gone.
        self.assertIn('flex-wrap: nowrap;', EDITOR_CSS)
        self.assertIn('margin-left: auto;', EDITOR_CSS)
        self.assertIn('flex: 0 0 auto;', EDITOR_CSS)
        self.assertIn('details > summary::-webkit-details-marker', EDITOR_CSS)
        self.assertIn('list-style: none;', EDITOR_CSS)
        self.assertIn('summary::marker', EDITOR_CSS)
        self.assertIn('content: "";', EDITOR_CSS)

        # Every selector is scoped to the editor; nothing changes global layout.
        clean_css = re.sub(r'/\*.*?\*/', '', EDITOR_CSS, flags=re.S)
        for selector_group in re.findall(r'([^{}]+)\{', clean_css):
            selector_group = selector_group.strip()
            if not selector_group or selector_group.startswith('@media'):
                continue
            for selector in selector_group.split(','):
                self.assertIn('#deck-editor', selector, selector)

    def test_quiz_editor_sharing_tools_are_collapsed_and_secondary(self):
        details_tag = re.search(
            r'<details[^>]*id="quiz-sharing"[^>]*>', QUIZ_EDIT_TEMPLATE,
        )
        self.assertIsNotNone(details_tag)
        self.assertNotRegex(details_tag.group(0), r'\bopen\b')
        self.assertIn('quiz-sharing-disclosure', details_tag.group(0))
        self.assertIn(
            '<summary class="quiz-sharing-summary"><span class="h5 mb-0">Sharing and co-authors</span></summary>',
            QUIZ_EDIT_TEMPLATE,
        )
        # Preserve sharing forms, CSRF fields, labels and selectors inside the disclosure.
        for endpoint in (
            'create_quiz_share_link', 'delete_quiz_share_link',
            'add_quiz_collaborator', 'remove_quiz_collaborator',
        ):
            self.assertIn(f"url_for('{endpoint}')", QUIZ_EDIT_TEMPLATE)
        for selector in ('id="quizSharePermission"', 'id="quizCollaboratorUsername"'):
            self.assertIn(selector, QUIZ_EDIT_TEMPLATE)
        self.assertRegex(
            QUIZ_EDIT_TEMPLATE,
            re.compile(
                r'<details[^>]*id="quiz-sharing"[^>]*>.*?<div class="quiz-sharing-body">'
                r'.*?create_quiz_share_link.*?add_quiz_collaborator.*?</div>\s*</details>',
                re.S,
            ),
        )
        # Sharing actions are secondary to primary quiz editing.
        self.assertIn('<button class="btn-surface" type="submit">Create link</button>', QUIZ_EDIT_TEMPLATE)
        self.assertIn('<button class="btn-surface" type="submit">Add co-author</button>', QUIZ_EDIT_TEMPLATE)
        self.assertNotIn(
            '<button class="btn-primary-surface" type="submit">Create link</button>',
            QUIZ_EDIT_TEMPLATE,
        )
        self.assertNotIn(
            '<button class="btn-primary-surface" type="submit">Add co-author</button>',
            QUIZ_EDIT_TEMPLATE,
        )
        marker = APP_CSS.index('/* Quiz editor disclosure:')
        section = APP_CSS[marker:APP_CSS.index('/* Touch targets: quiz visibility', marker)]
        self.assertIn('main[data-page="edit_quiz_route"] #quiz-sharing > summary', section)
        self.assertIn('min-height: 44px;', section)
        self.assertIn('#quiz-sharing[open] > summary::after', section)


if __name__ == '__main__':
    import unittest
    unittest.main()
