"""Regression coverage for whole-tile public collection study selection."""

from pathlib import Path
import unittest

from models import CuratedCollection, CuratedCollectionDeck, db
from services import add_card, create_deck
from tests.support import CardsTestCase


ROOT = Path(__file__).resolve().parents[1]


class CollectionSelectionTests(CardsTestCase):
    def test_template_keeps_native_tile_checkbox_and_primary_form(self):
        template = (ROOT / 'templates' / 'public_collection.html').read_text(encoding='utf-8')
        self.assertIn('action="{{ url_for(\'study_together\') }}" method="get"', template)
        self.assertIn('name="deck"', template)
        self.assertIn('data-collection-study-form', template)
        self.assertIn('class="collection-preview-toggle"', template)
        self.assertIn('data-collection-preview-mirror hidden', template)
        self.assertIn('class="form-check-input collection-preview-checkbox"', template)
        self.assertIn('data-collection-preview-toggle', template)
        self.assertIn('aria-label="Select {{ entry.deck.description }} for study"', template)
        self.assertNotIn('collection-preview-select', template)
        self.assertNotIn('Select for study</span>', template)
        self.assertIn('mirror.hidden = false;', template)

    def test_css_and_js_support_tile_click_and_keyboard_focus(self):
        stylesheet = (ROOT / 'static' / 'collection-picker.css').read_text(encoding='utf-8')
        script = (ROOT / 'static' / 'collection-picker.js').read_text(encoding='utf-8')
        self.assertIn('.collection-preview-toggle', stylesheet)
        self.assertIn('clip-path: inset(50%);', stylesheet)
        self.assertIn(':has(.collection-preview-checkbox:focus-visible)', stylesheet)
        self.assertIn('.collection-preview-item.is-selected > .public-card', stylesheet)
        self.assertIn("preview.classList.toggle('is-selected', active);", script)
        self.assertIn("toggle.addEventListener('change', () => input.click());", script)
        self.assertIn(
            "event.target.closest('a, button, form, label, input, summary')",
            script,
        )

    def test_guest_and_authenticated_collection_pages_render_tile_controls(self):
        owner = self.user_session('selection-owner')
        with self.app.app_context():
            deck = create_deck(owner, 'Selection Deck', is_public=True)
            add_card(deck.deck_id, 'Selection question', ['Selection answer'])
            collection = CuratedCollection(
                owned_by=owner, title='Selection Collection', is_public=True,
            )
            db.session.add(collection)
            db.session.flush()
            db.session.add(CuratedCollectionDeck(
                collection_id=collection.collection_id, deck_id=deck.deck_id, position=1,
            ))
            db.session.commit()
            slug = collection.slug

        guest = self.app.test_client()
        for client, label in ((guest, 'guest'), (self.client, 'authenticated')):
            page = client.get(f'/collections/{slug}').get_data(as_text=True)
            self.assertEqual(page.count('data-collection-preview-toggle'), 1, label)
            self.assertIn('class="collection-preview-toggle"', page, label)
            self.assertIn('data-collection-preview-mirror hidden', page, label)
            self.assertIn('aria-label="Select Selection Deck for study"', page, label)
            self.assertIn('data-collection-study-form', page, label)
            self.assertIn('name="deck"', page, label)


if __name__ == '__main__':
    unittest.main()
