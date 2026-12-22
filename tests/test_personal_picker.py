"""The quiz picker lists personal content while direct links keep their own checks."""

from models import Quiz, QuizFavorite, db
from services import create_user
from tests.support import CardsTestCase


class PickerTests(CardsTestCase):
    def test_owned_saved_and_direct_quizzes(self):
        uid = self.user_session()
        with self.app.app_context():
            other = create_user('quiz_author', 'password12345').user_id
            saved = Quiz(owned_by=other, title='Bookmarked quiz', is_public=True)
            public = Quiz(owned_by=other, title='Unrelated public quiz', is_public=True)
            db.session.add_all([saved, public, Quiz(owned_by=uid, title='Personal quiz')])
            db.session.flush()
            db.session.add(QuizFavorite(user_id=uid, quiz_id=saved.quiz_id))
            db.session.commit()
            path = f'/quizzes/{public.slug}/take'
            saved_id = saved.quiz_id

        page = self.client.get('/quiz').text
        self.assertIn('Personal quiz', page)
        self.assertIn('Bookmarked quiz', page)
        self.assertNotIn('Unrelated public quiz', page)
        self.assertIn('Next custom quizzes', self.client.get('/quiz?page_size=1').text)
        self.assertIn('Unrelated public quiz', self.app.test_client().get(path).text)
        with self.app.app_context():
            db.session.get(Quiz, saved_id).is_public = False
            db.session.commit()
        self.assertNotIn('Bookmarked quiz', self.client.get('/quiz').text)
