"""Regression tests for search deck actions, badges, labels, and layout CSS."""

from pathlib import Path
import re

from models import db
from services import (
    add_card,
    check_deck_order,
    create_deck,
    create_user,
    move_card_in_deck,
)
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parent.parent
APP_CSS = (ROOT / 'static' / 'app.css').read_text(encoding='utf-8')


class SearchDeckActionsTests(CardsTestCase):
    def preview_for(self, html, title):
        previews = re.findall(
            r'<article class="public-card public-deck-preview-card">.*?</article>',
            html,
            re.S,
        )
        for preview in previews:
            if title in preview:
                return preview
        self.fail(f'Preview not found for {title!r}')

    def actions_html(self, preview):
        marker = preview.index('public-deck-preview-actions')
        start = preview.rfind('<div', 0, marker)
        end = preview.index('</div>', start)
        return preview[start:end]

    def create_public_decks(self, owner_id):
        with self.app.app_context():
            ordered = create_deck(
                owner_id,
                'Ordered Action Deck',
                sortable=True,
                is_public=True,
            )
            add_card(ordered.deck_id, 'Ordered question', ['Ordered answer'])
            ordered.is_featured = True
            unordered = create_deck(
                owner_id,
                'Unordered Action Deck',
                sortable=False,
                is_public=True,
            )
            add_card(unordered.deck_id, 'Unordered question', ['Unordered answer'])
            db.session.commit()
            return {
                'ordered_slug': ordered.slug,
                'unordered_slug': unordered.slug,
            }

    def test_guest_search_actions_mirror_homepage_and_preserve_login_behavior(self):
        with self.app.app_context():
            owner = create_user('search-actions-guest-owner', 'password12345')
            owner_id = owner.user_id
        decks = self.create_public_decks(owner_id)

        search_html = self.client.get('/search?q=Action+Deck').get_data(as_text=True)
        ordered = self.preview_for(search_html, 'Ordered Action Deck')
        unordered = self.preview_for(search_html, 'Unordered Action Deck')

        # Public result badges identify the deck type.
        self.assertIn('status-chip public', ordered)
        self.assertIn('>Ordered<', ordered)
        self.assertNotIn('>Unordered<', ordered)
        self.assertIn('>Unordered<', unordered)
        self.assertNotIn('>Ordered<', unordered)

        actions = self.actions_html(ordered)
        slug = decks['ordered_slug']
        expected_links = (
            ('View', f'href="/decks/{slug}"'),
            ('Study', f'href="/decks/{slug}/study"'),
            ('Match', f'href="/decks/{slug}/match"'),
            ('Take Quiz', f'href="/decks/{slug}/quiz"'),
            ('Reorder', f'href="/decks/{slug}/reorder"'),
        )
        for label, link in expected_links:
            self.assertIn(link, actions)
            self.assertIn(f'>{label}<', actions)
        self.assertRegex(
            actions,
            rf'href="/login\?next=(?:/|%2F)decks(?:/|%2F){re.escape(slug)}(?:/|%2F)master"',
        )
        self.assertIn('title="Log in to master this deck"', actions)
        self.assertIn('aria-label="Master (log in required)"', actions)
        self.assertNotIn(f'href="/decks/{slug}/master"', actions)
        self.assertNotIn('>Copy Deck<', ordered)
        positions = [
            actions.index('>View<'),
            actions.index('>Study<'),
            actions.index('>Match<'),
            actions.index('>Take Quiz<'),
            actions.index('>Reorder<'),
            actions.index('aria-label="Master (log in required)"'),
        ]
        self.assertEqual(positions, sorted(positions))

        # Unordered decks hide Reorder but keep every other action.
        unordered_actions = self.actions_html(unordered)
        self.assertIn('>View<', unordered_actions)
        self.assertIn('>Study<', unordered_actions)
        self.assertIn('>Match<', unordered_actions)
        self.assertIn('>Take Quiz<', unordered_actions)
        self.assertNotIn('>Reorder<', unordered_actions)
        self.assertNotIn(f'/decks/{decks["unordered_slug"]}/reorder', unordered_actions)
        self.assertIn('aria-label="Master (log in required)"', unordered_actions)

        # Homepage renders the same action row for the same deck.
        home_html = self.client.get('/').get_data(as_text=True)
        home_ordered = self.preview_for(home_html, 'Ordered Action Deck')
        self.assertEqual(self.actions_html(home_ordered), actions)

        # Retain copy access on the deck detail page.
        detail_html = self.client.get(f'/decks/{slug}').get_data(as_text=True)
        self.assertIn('Log In To Copy', detail_html)

    def test_signed_in_search_keeps_direct_master_and_detail_copy(self):
        with self.app.app_context():
            owner = create_user('search-actions-owner', 'password12345')
            owner_id = owner.user_id
        decks = self.create_public_decks(owner_id)
        self.user_session('search-actions-viewer')

        page = self.client.get('/search?q=Ordered+Action+Deck').get_data(as_text=True)
        preview = self.preview_for(page, 'Ordered Action Deck')
        actions = self.actions_html(preview)
        slug = decks['ordered_slug']
        self.assertIn(f'href="/decks/{slug}/master"', actions)
        self.assertIn('>Master<', actions)
        self.assertNotIn('Log in to master this deck', actions)
        self.assertNotIn('>Copy Deck<', preview)

        detail = self.client.get(f'/decks/{slug}').get_data(as_text=True)
        self.assertIn('action="/copy_public_deck"', detail)
        self.assertIn('>Copy Deck<', detail)

    def test_ordered_labels_messages_and_scoped_action_layout_css(self):
        # User-facing deck type labels and validation messages use ordered wording.
        guides = self.client.get('/guides').get_data(as_text=True)
        self.assertIn('Only ordered decks', guides)
        self.assertNotIn('Only sorted decks', guides)

        reorder = self.client.get('/reorder').get_data(as_text=True)
        self.assertIn('Shuffle an ordered deck', reorder)
        self.assertNotIn('sorted deck', reorder.lower())

        # The signed-in reorder library also uses ordered terminology.
        self.user_session('search-actions-label-user')
        reorder_library = self.client.get('/reorder?browse=decks').get_data(as_text=True)
        self.assertIn('Ordered decks', reorder_library)
        self.assertNotIn('Choose an ordered deck to rebuild its original sequence.', reorder_library)
        self.assertIn('You do not have any ordered decks yet.', reorder_library)
        self.assertNotIn('Sorted decks', reorder_library)

        with self.app.app_context():
            owner = create_user('search-actions-label-owner', 'password12345')
            deck = create_deck(owner.user_id, 'Unordered Message Deck')
            card = add_card(deck.deck_id, 'Question', ['Answer'])
            self.assertEqual(
                check_deck_order(deck.deck_id, [card.card_id])['error'],
                'Deck is not ordered',
            )
            self.assertEqual(
                move_card_in_deck(card.card_id, 'up')['error'],
                'Card order can only be changed in ordered decks',
            )

        # The appended CSS scopes filling deck actions to homepage decks and
        # search previews, leaving other homepage actions alone and keeping a
        # phone-friendly two-column layout.
        css = APP_CSS[APP_CSS.index('/* Homepage quiz/collection previews'):]
        for selector in (
            '#homepageFeatured .public-deck-preview-actions,',
            '#homepageFeatured #featuredDecks .public-deck-preview-actions,',
            'main[data-page="search"] .public-deck-preview-actions',
        ):
            self.assertIn(selector, css)
        for declaration in (
            'justify-content: space-evenly;',
            'align-items: center;',
            'flex-wrap: wrap;',
            'text-align: center;',
            'flex: 1 1 29%;',
            'min-width: 5.5rem;',
            'align-items: stretch;',
            'gap: 0.4rem;',
            'line-height: 1.2;',
            'grid-template-columns: repeat(2, minmax(0, 1fr));',
            'min-height: 44px;',
        ):
            self.assertIn(declaration, css)
        self.assertIn('@media (max-width: 640px)', css)

    def test_select_icons_stay_right_aligned_visible_and_centered(self):
        support_start = APP_CSS.index('@supports (appearance: base-select)')
        support_css = APP_CSS[support_start:]
        # Base-select controls need flex layout so Bootstrap's display:block
        # cannot put ::picker-icon under the selected text.
        select_rule = support_css[
            support_css.index('select:not([multiple]):not([size]) {'):
            support_css.index('}', support_css.index('select:not([multiple]):not([size]) {') + 1)
        ]
        for declaration in (
            'display: inline-flex;',
            'align-items: center;',
            'justify-content: space-between;',
            'flex-wrap: nowrap;',
            'background-image: none;',
        ):
            self.assertIn(declaration, select_rule)
        self.assertIn(
            'select.form-select:not([multiple]):not([size]) {', support_css,
        )

        picker_start = support_css.index('::picker-icon {')
        picker_rule = support_css[picker_start:support_css.index('}', picker_start) + 1]
        for declaration in (
            'display: block;',
            'flex: none;',
            'margin-left: auto;',
            'color: currentColor;',
            'opacity: 1;',
        ):
            self.assertIn(declaration, picker_rule)
        self.assertNotIn('var(--muted)', picker_rule)
