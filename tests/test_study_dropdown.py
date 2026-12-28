"""Regression checks for the Study Cards checkbox dropdown picker."""

from pathlib import Path
import re

from models import DeckCollaborator, db
from services import add_card, create_deck, create_user
from tests.support import CardsTestCase

ROOT = Path(__file__).resolve().parent.parent


class StudyDropdownTests(CardsTestCase):
    def _decks(self, user_id, count, prefix='Picker Deck'):
        with self.app.app_context():
            decks = [
                create_deck(user_id, f'{prefix} {index:02d}', is_public=False)
                for index in range(count)
            ]
            return [(deck.deck_id, deck.slug) for deck in decks]

    def test_dropdown_lists_all_owned_decks_beyond_ten_without_loading_cards(self):
        uid = self.user_session('dropdown_owner')
        with self.app.app_context():
            decks = []
            for index in range(12):
                deck = create_deck(uid, f'Picker Deck {index:02d}', is_public=False)
                add_card(deck.deck_id, f'Private card prompt {index:02d}', ['Answer'])
                decks.append(deck)
            slugs = [deck.slug for deck in decks]

        page = self.client.get('/view').get_data(as_text=True)
        for index in range(12):
            self.assertIn(f'Picker Deck {index:02d}', page)
        self.assertEqual(page.count('name="deck"'), 12)
        self.assertNotIn('Private card prompt', page)
        self.assertIn('data-study-dropdown-form', page)
        self.assertIn('data-max-decks="20"', page)
        self.assertIn('data-study-together-url="/study/together"', page)
        self.assertIn('id="deck_id"', page)
        self.assertIn('Start Studying', page)
        self.assertIn('View all decks', page)
        self.assertNotIn('Study multiple decks here or in the visual library for multi-deck sessions.', page)
        self.assertNotIn('Select up to 20 decks to study together.', page)
        self.assertIn(f'data-study-url="/decks/{slugs[-1]}/study"', page)

    def test_dropdown_uses_accessible_rounded_controls_and_versioned_assets(self):
        uid = self.user_session('dropdown_assets')
        self._decks(uid, 1)

        response = self.client.get('/view')
        page = response.get_data(as_text=True)
        picker = re.search(
            r'<form[^>]*data-study-dropdown-form.*?</form>', page, re.S,
        ).group(0)
        self.assertIn('class="form-select study-dropdown-toggle"', picker)
        # Keep the custom menu off Bootstrap's delegated .dropdown-menu handler.
        self.assertIn('class="study-dropdown-menu"', picker)
        self.assertNotIn('class="dropdown-menu', picker)
        self.assertNotIn('aria-haspopup="true"', picker)
        self.assertIn('aria-expanded="false"', picker)
        self.assertIn('aria-controls="studyDeckMenu"', picker)
        self.assertIn('role="group"', picker)
        self.assertIn('data-study-dropdown-summary', picker)
        self.assertIn('data-study-dropdown-status', picker)
        self.assertIn('class="visually-hidden study-dropdown-status"', picker)
        self.assertIn('role="status"', picker)
        self.assertEqual(picker.count('id="studyPickerStatus"'), 1)
        self.assertIn('data-study-picker-url="/study/decks"', picker)
        self.assertIn('data-study-dropdown-search', picker)
        self.assertIn('data-study-dropdown-options', picker)
        self.assertIn('data-study-dropdown-more', picker)
        self.assertIn('for="studyDeckSearch"', picker)
        self.assertIn('id="studyDeckSearch"', picker)
        self.assertIn('aria-controls="studyDeckOptions"', picker)
        self.assertRegex(page, r'href="/static/study-dropdown\.css\?v=[0-9a-f]{16}"')
        self.assertRegex(
            page,
            r'<script nonce="[^"]+" src="/static/study-dropdown\.js\?v=[0-9a-f]{16}"',
        )

        script = (ROOT / 'static' / 'study-dropdown.js').read_text(encoding='utf-8')
        for marker in (
            'Escape', 'pointerdown', 'ArrowDown', 'maxDecks', 'studyUrl',
            'studyTogetherUrl', 'pageshow', 'window.location.assign',
            'getBoundingClientRect', 'innerHeight', 'scrollHeight',
            'style.maxHeight', 'dataset.placement', 'preventScroll',
            'dataset.studyPickerUrl', 'dataset.studyPickerPageSize',
            'setTimeout', 'fetch(', 'selectedDecks',
            'next_page', 'page_size', 'searchInput', 'moreButton',
            'pagerFocused', 'latestRequest += 1',
        ):
            self.assertIn(marker, script)
        self.assertIn("'/decks/'", script)
        stylesheet = (ROOT / 'static' / 'study-dropdown.css').read_text(encoding='utf-8')
        self.assertIn('border-radius: var(--dropdown-radius);', stylesheet)
        self.assertIn('border-radius: var(--dropdown-item-radius);', stylesheet)
        self.assertIn('padding: var(--dropdown-padding);', stylesheet)
        self.assertIn('min-height: 44px;', stylesheet)
        self.assertIn('.study-dropdown-menu[hidden]', stylesheet)
        self.assertIn('.study-dropdown-search-input', stylesheet)
        self.assertIn('.study-dropdown-more', stylesheet)
        self.assertNotIn('border-radius: 18px;', stylesheet)

    def test_dropdown_only_lists_owned_and_collaborator_decks(self):
        uid = self.user_session('dropdown_reader')
        with self.app.app_context():
            create_deck(uid, 'Owned picker deck', is_public=False)
            owner = create_user('dropdown_owner_other', 'password12345')
            shared = create_deck(owner.user_id, 'Collaborator picker deck', is_public=False)
            db.session.add(DeckCollaborator(deck_id=shared.deck_id, user_id=uid))
            create_deck(owner.user_id, 'Foreign private deck', is_public=False)
            create_deck(owner.user_id, 'Foreign public deck', is_public=True)
            db.session.commit()
            shared_slug = shared.slug

        page = self.client.get('/view').get_data(as_text=True)
        self.assertIn('Owned picker deck', page)
        self.assertIn('Collaborator picker deck', page)
        self.assertIn(f'value="{shared_slug}"', page)
        self.assertNotIn('Foreign private deck', page)
        self.assertNotIn('Foreign public deck', page)

    def test_single_and_multi_study_routes_and_twenty_deck_cap(self):
        uid = self.user_session('dropdown_routes')
        with self.app.app_context():
            decks = []
            for index in range(21):
                deck = create_deck(uid, f'Route Deck {index:02d}', is_public=False)
                add_card(deck.deck_id, f'Route prompt {index:02d}', ['Answer'])
                decks.append(deck)
            slugs = [deck.slug for deck in decks]

        page = self.client.get('/view').get_data(as_text=True)
        self.assertEqual(page.count('name="deck"'), 20)
        self.assertNotIn('Route Deck 20', page)
        self.assertIn('data-study-picker-next-page="2"', page)

        single = self.client.get(f'/decks/{slugs[0]}/study')
        self.assertEqual(single.status_code, 200)
        self.assertIn(b'Route prompt 00', single.data)

        multi_query = '&'.join('deck=' + slug for slug in slugs[:2])
        multi = self.client.get('/study/together?' + multi_query)
        self.assertEqual(multi.status_code, 200)
        self.assertIn(b'2 decks', multi.data)
        self.assertIn(b'Route prompt 00', multi.data)
        self.assertIn(b'Route prompt 01', multi.data)

        too_many_query = '&'.join('deck=' + slug for slug in slugs)
        self.assertEqual(self.client.get('/study/together?' + too_many_query).status_code, 302)

    def test_visual_library_keeps_ten_item_paging_unchanged(self):
        uid = self.user_session('dropdown_browse')
        self._decks(uid, 12, prefix='Browse Deck')

        regular = self.client.get('/view').get_data(as_text=True)
        self.assertEqual(regular.count('name="deck"'), 12)
        self.assertIn('data-study-dropdown-form', regular)

        browse = self.client.get('/view?browse=decks').get_data(as_text=True)
        self.assertEqual(browse.count('data-picker-preview'), 10)
        self.assertIn('id="studyPickerForm"', browse)
        self.assertIn('page=2', browse)
        self.assertNotIn('data-study-dropdown-form', browse)

        second = self.client.get('/view?browse=decks&page=2').get_data(as_text=True)
        self.assertEqual(second.count('data-picker-preview'), 2)
