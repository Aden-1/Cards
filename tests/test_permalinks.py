"""Permanent names survive edits while access follows current visibility."""

from models import CuratedCollection, Deck, Quiz, db
from tests.support import CardsTestCase


class PermanentLinkTests(CardsTestCase):
    def test_duplicate_numeric_and_deleted_names_do_not_hijack_links(self):
        owner = self.user_session()
        with self.app.app_context():
            first, second = [Deck(owned_by=owner, description='Biology 101', is_public=True)
                             for _ in range(2)]
            db.session.add_all([first, second])
            db.session.commit()
            self.assertEqual(first.slug, 'biology-101-flashcards')
            self.assertNotEqual(first.slug, second.slug)
            original = '/decks/' + first.slug
            first.description = 'Cell Biology'
            db.session.commit()
            self.assertEqual('/decks/' + first.slug, original)
            db.session.delete(first)
            db.session.commit()
            replacement = Deck(owned_by=owner, description='Biology 101', is_public=True)
            db.session.add(replacement)
            db.session.commit()
            self.assertNotEqual('/decks/' + replacement.slug, original)
        self.assertEqual(self.client.get(original).status_code, 404)

    def test_old_bookmarks_redirect_to_the_right_activity(self):
        owner = self.user_session()
        with self.app.app_context():
            deck = Deck(owned_by=owner, description='Physics', is_public=True, sortable=True)
            quiz = Quiz(owned_by=owner, title='Motion', is_public=True)
            collection = CuratedCollection(owned_by=owner, title='Science', is_public=True)
            db.session.add_all([deck, quiz, collection])
            db.session.commit()
            old = {
                f'/collections/{collection.collection_id}': '/collections/science',
                f'/quiz?custom_quiz_id={quiz.quiz_id}': '/quizzes/motion/take',
                f'/quiz?quiz_source=deck:{deck.deck_id}': '/decks/physics/quiz',
                f'/view?deck_id={deck.deck_id}': '/decks/physics/study',
                f'/match?deck_id={deck.deck_id}': '/decks/physics/match',
                f'/reorder?deck_id={deck.deck_id}': '/decks/physics/reorder',
                f'/master?deck_id={deck.deck_id}&strategy=spaced': '/decks/physics/master?strategy=spaced',
            }
        for source, target in old.items():
            with self.subTest(source=source):
                response = self.client.get(source)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response.location, target)
                self.assertEqual(self.client.get(target).status_code, 200)

    def test_private_links_are_not_permissions(self):
        owner = self.user_session()
        with self.app.app_context():
            db.session.add_all([
                Deck(owned_by=owner, description='Hidden'),
                Quiz(owned_by=owner, title='Hidden'),
                CuratedCollection(owned_by=owner, title='Hidden'),
            ])
            db.session.commit()
        guest = self.app.test_client()
        for path in ('/decks/hidden', '/quizzes/hidden', '/collections/hidden',
                     '/decks/hidden/study', '/decks/hidden/quiz', '/quizzes/hidden/take'):
            self.assertEqual(guest.get(path).status_code, 404, path)
