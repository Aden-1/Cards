"""Regression coverage for featured bundled samples and clean stylesheets."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cards.content.publisher import publish_samples
from cards.content.sample_files import SAMPLE_FOLDER, read_samples
from cards.models import Deck, SamplePublication, db
from tests.support import CardsTestCase


class SampleFeatureTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.app.config['SAMPLE_OWNER_ID'] = None

    def sample(self, folder, key, **changes):
        # Start from the checked-in example so each test varies one field.
        data = json.loads(
            (Path(__file__).resolve().parents[1] / 'docs' / 'sample-content' / 'water-cycle.json')
            .read_text(encoding='utf-8')
        )
        # Drop the example flag so omitted featured exercises the default.
        data.pop('featured', None)
        data.update(id=key, title=key.replace('-', ' ').title(), **changes)
        path = folder / (key + '.json')
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def test_bundled_sample_decks_are_featured_and_explicit_opt_out_is_honored(self):
        with self.app.app_context():
            samples, errors = read_samples(SAMPLE_FOLDER)
            self.assertEqual(errors, [])
            decks = [item for item in samples.values() if item['type'] == 'deck']
            self.assertTrue(decks)
            self.assertTrue(all(item['featured'] for item in decks))

            with TemporaryDirectory() as root:
                folder = Path(root)
                self.sample(folder, 'default-featured')
                self.sample(folder, 'explicit-opt-out', featured=False)
                parsed, errors = read_samples(folder)
        self.assertEqual(errors, [])
        self.assertTrue(parsed['default-featured']['featured'])
        self.assertFalse(parsed['explicit-opt-out']['featured'])

    def test_fresh_publication_features_samples_but_admin_changes_stick(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            self.sample(folder, 'fresh-deck')
            self.sample(folder, 'opted-out-deck', featured=False)
            with self.app.app_context():
                self.assertEqual(publish_samples(folder), 2)
                fresh = Deck.query.order_by(Deck.deck_id).all()
                self.assertEqual(sorted(deck.is_featured for deck in fresh), [False, True])
                admin_deck = next(deck for deck in fresh if deck.is_featured)
                admin_deck.is_featured = False
                admin_deck.description = 'Admin edited title'
                db.session.commit()
                deck_id = admin_deck.deck_id
                # Restarting must not recreate or overwrite the admin's edits.
                self.assertEqual(publish_samples(folder), 0)
                stored = db.session.get(Deck, deck_id)
                self.assertFalse(stored.is_featured)
                self.assertEqual(stored.description, 'Admin edited title')
                self.assertEqual(SamplePublication.query.count(), 2)


if __name__ == '__main__':
    import unittest

    unittest.main()
