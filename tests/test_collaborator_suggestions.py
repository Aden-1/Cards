"""Co-author lookup must stay restricted to content owners."""

from models import Quiz, db
from services import create_deck, create_user
from tests.support import CardsTestCase


class SuggestionTests(CardsTestCase):
    def test_suggestions(self):
        owner = self.user_session()
        with self.app.app_context():
            deck_id = create_deck(owner, 'Test').deck_id
            quiz = Quiz(owned_by=owner, title='Test')
            db.session.add(quiz)
            db.session.commit()
            quiz_id = quiz.quiz_id
            create_user('CardsTeacher', 'password12345')
            inactive = create_user('CardsInactive', 'password12345')
            inactive.is_active = False
            db.session.commit()

        def lookup(name, **resource):
            return self.client.post('/collaborators/suggest', headers=self.csrf(),
                                    json=dict(username=name, **resource))

        self.assertEqual(lookup('CARds', deck_id=deck_id).json, {'names': ['CardsTeacher']})
        self.assertEqual(lookup('car', quiz_id=quiz_id).json, {'names': ['CardsTeacher']})
        for prefix in ('ca', 'ca_', 'contract'):
            self.assertEqual(lookup(prefix, deck_id=deck_id).json, {'names': []})
        self.user_session('other_owner')
        self.assertEqual(lookup('car', deck_id=deck_id).status_code, 403)
        self.assertEqual(lookup('car', quiz_id=quiz_id).status_code, 403)
