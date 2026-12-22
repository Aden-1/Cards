"""Keep unrelated forms out of each management screen."""

from models import CuratedCollection, Quiz, db
from services import add_card, create_deck
from tests.support import CardsTestCase


class ManagementPagesTests(CardsTestCase):
    def test_library_creation_and_editor_are_separate(self):
        owner = self.user_session()
        with self.app.app_context():
            deck = create_deck(owner, 'Sample deck')
            card = add_card(deck.deck_id, 'Question', ['Answer'])
            quiz = Quiz(owned_by=owner, title='Sample quiz')
            collection = CuratedCollection(owned_by=owner, title='Sample collection')
            db.session.add_all([quiz, collection])
            db.session.commit()
            pages = [
                ('/edit', 'deckDescription', 'deck-editor', f'deck_id={deck.deck_id}'),
                ('/edit_quiz', 'title', 'quiz-editor', f'quiz_id={quiz.quiz_id}'),
                ('/collections', 'newCollectionTitle', 'collection-editor', f'collection_id={collection.collection_id}'),
            ]
            card_id = card.card_id

        for path, field, editor, selection in pages:
            with self.subTest(path=path):
                library = self.client.get(path).text
                self.assertIn(f'href="{path}?action=new"', library)
                self.assertNotIn(f'id="{field}"', library)
                self.assertNotIn(f'id="{editor}"', library)
                new = self.client.get(path + '?action=new').text
                self.assertIn(f'id="{field}"', new)
                self.assertNotIn(f'id="{editor}"', new)
                editing = self.client.get(path + '?' + selection).text
                self.assertIn(f'id="{editor}"', editing)
                self.assertNotIn(f'id="{field}"', editing)
                if path == '/edit':
                    self.assertIn(f'Card #{card_id}', editing)
                    self.assertNotIn('id="importPaste"', editing)
        self.assertIn('id="importPaste"', self.client.get('/edit?action=import').text)
