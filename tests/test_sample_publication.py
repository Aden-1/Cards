"""Startup publishing against a temporary repository and isolated database."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app as entry
from cards.content.publisher import publish_samples
from cards.models import Card, CardMasteryProgress, CuratedCollection, Deck, Quiz, SamplePublication, User, db
from cards.services import core
from tests.support import CardsTestCase

EXAMPLES = Path(__file__).resolve().parents[1] / 'docs' / 'sample-content'


class PublicationTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.app.config['SAMPLE_OWNER_ID'] = None
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def sample(self, key, **changes):
        data = json.loads((EXAMPLES / (key + '.json')).read_text(encoding='utf8'))
        data.update(changes)
        path = self.folder / (data['id'] + '.json')
        path.write_text(json.dumps(data), encoding='utf8')
        return path

    def boot(self):
        # A real boot gets its own session, independent of preceding requests.
        with self.app.app_context():
            return publish_samples(self.folder)

    def test_only_web_startup_publishes(self):
        self.sample('water-cycle')
        with patch.object(entry, 'app', self.app), patch(
            'cards.content.publisher.publish_samples', side_effect=lambda: publish_samples(self.folder)
        ) as publish:
            self.client.get('/')
            self.assertFalse(publish.called)
            self.assertIs(entry.start_web(), self.app)
            self.client.get('/search?q=water')
            publish.assert_called_once()
            self.sample('water-check')
            with self.app.app_context():
                self.assertEqual(Quiz.query.count(), 0)
            entry.start_web()
        with self.app.app_context():
            self.assertEqual(Deck.query.count(), 1)
            self.assertEqual(Quiz.query.count(), 1)

    def test_examples_are_playable_and_searchable(self):
        self.sample('water-cycle', featured=True)
        self.sample('water-check')
        self.sample('earth-science')
        result = self.app.test_cli_runner().invoke(args=['check-samples', str(self.folder)])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.boot(), 3)
        self.assertEqual(self.boot(), 0)
        with self.app.app_context():
            owner = User.query.one()
            self.assertEqual((owner.username, owner.role), ('cards', 'standard'))
            deck, quiz, collection = Deck.query.one(), Quiz.query.one(), CuratedCollection.query.one()
            for item in (deck, quiz, collection):
                self.assertEqual(item.owned_by, owner.user_id)
                self.assertTrue(item.is_public)
            self.assertTrue(deck.sortable and deck.is_featured)
            self.assertEqual({t.tag_normalized for t in deck.tag_rows}, {'earth science', 'water'})
            self.assertEqual(collection.entries[0].deck_id, deck.deck_id)
            cards = Card.query.order_by(Card.position).all()
            self.assertEqual([card.position for card in cards], [1, 2, 3, 4])
            self.assertEqual({a.answer for a in cards[-1].answers}, {'Collection', 'Accumulation'})
            self.assertEqual(quiz.tags, 'earth science, water')
            typed = next(q for q in quiz.questions if q.answer_mode == 'typed')
            self.assertEqual(typed.pool, 'Weather')
            self.assertIn('snow', typed.explanation)
            quiz_id = quiz.quiz_id
        for path in ('/decks/the-water-cycle/study', '/decks/the-water-cycle/reorder',
                     '/decks/the-water-cycle/match', '/collections/earth-science-essentials'):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        # A guest can start the curated deck directly from Study.
        self.assertIn(b'href="/decks/the-water-cycle/study"', self.client.get('/view').data)
        # Suggestions should point to real public topics before the first search.
        landing = self.client.get('/search').data
        self.assertIn(b'href="/search?q=water"', landing)
        self.assertNotIn(b'0 results', landing)
        search = self.client.get('/search?q=water').data
        self.assertNotIn(b'Explore by topic', search)
        # Both titles should open previews, leaving the game actions separate.
        self.assertIn(b'href="/decks/the-water-cycle">The water cycle</a>', search)
        self.assertIn(b'href="/quizzes/water-cycle-practice">Water cycle practice</a>', search)
        response = self.client.post('/quiz/start', data={'quiz_source': f'custom:{quiz_id}'},
                                    headers=self.csrf(), follow_redirects=True)
        self.assertIn(b'id="quizForm"', response.data)

    def test_restart_preserves_existing_owner_progress_and_moderation(self):
        uid = self.user_session('Cards')
        path = self.sample('water-cycle')
        self.assertEqual(self.boot(), 1)
        with self.app.app_context():
            deck = Deck.query.one()
            self.assertEqual(deck.owned_by, uid)
            self.assertTrue(db.session.get(User, uid).check_password('password12345'))
            core.record_mastery_rating(uid, deck.deck_id, deck.cards[0].card_id, 'understood')
            deck.is_suspended = True
            db.session.commit()
        self.sample('water-cycle', title='Changed title')
        (self.folder / 'science').mkdir()
        path.rename(self.folder / 'science' / 'new-name.json')
        self.assertEqual(self.boot(), 0)
        with self.app.app_context():
            deck = Deck.query.one()
            self.assertTrue(deck.is_suspended)
            self.assertEqual(deck.description, 'The water cycle')
            self.assertEqual(CardMasteryProgress.query.count(), 1)
            db.session.delete(deck)
            db.session.commit()
        self.assertEqual(self.boot(), 0)
        with self.app.app_context():
            self.assertEqual(Deck.query.count(), 0)
            self.assertIsNone(SamplePublication.query.one().deck_id)

    def test_bad_files_do_not_block_valid_items_or_publish_partial_content(self):
        (self.folder / 'broken.json').write_text('{')
        self.sample('water-cycle', cards=[{'question': 'Test', 'answers': []}])
        self.sample('earth-science')
        self.sample('water-check')
        result = self.app.test_cli_runner().invoke(args=['check-samples', str(self.folder)])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('broken.json', result.output)
        self.assertEqual(self.boot(), 1)
        with self.app.app_context():
            self.assertEqual(SamplePublication.query.one().sample_id, 'water-check')
            self.assertEqual(Deck.query.count(), 0)
            self.assertEqual(CuratedCollection.query.count(), 0)
        self.sample('water-cycle')
        self.assertEqual(self.boot(), 2)

    def test_no_duplicate_ids_or_silent_boolean_conversion(self):
        path = self.sample('water-cycle')
        (self.folder / 'duplicate.json').write_bytes(path.read_bytes())
        self.sample('water-check', questions=[{'question': 'Q', 'type': 'dynamic',
                                              'options': [{'text': 'A', 'is_correct': 'false'}]}])
        self.assertEqual(self.boot(), 0)
        with self.app.app_context():
            self.assertEqual(User.query.count(), 0)

    def test_existing_private_titles_and_inactive_or_wrong_owner_are_protected(self):
        uid = self.user_session('cards')
        with self.app.app_context():
            core.create_deck(uid, 'The water cycle')
        self.sample('water-cycle')
        self.assertEqual(self.boot(), 0)
        self.sample('water-check')
        self.app.config['SAMPLE_OWNER_ID'] = str(uid + 1)
        self.assertEqual(self.boot(), 0)
        self.app.config['SAMPLE_OWNER_ID'] = str(uid)
        with self.app.app_context():
            db.session.get(User, uid).is_active = False
            db.session.commit()
        self.assertEqual(self.boot(), 0)
        with self.app.app_context():
            self.assertFalse(Deck.query.one().is_public)
            self.assertEqual(Quiz.query.count(), 0)
