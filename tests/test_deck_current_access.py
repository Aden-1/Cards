"""Current deck permissions govern saved reviews and unlisted study links."""

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from models import Card, CardMasteryProgress, Deck, DeckCollaborator, DeckShareLink, User, db
from services import (
    add_card, create_deck, create_user, get_due_review_cards,
    get_mastery_snapshot, record_mastery_rating,
)
from tests.support import CardsTestCase


class _StudyLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.study_link = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            values = dict(attrs)
            if values.get('class') == 'btn-primary-surface' and '/study?' in values.get('href', ''):
                self.study_link = values['href']


class DeckCurrentAccessTests(CardsTestCase):
    def _use_account(self, user_id):
        with self.client.session_transaction() as state:
            state.clear()
            if user_id:
                with self.app.app_context():
                    version = db.session.get(User, user_id).auth_version
                state.update(user_id=user_id, auth_version=version, csrf_token='contract-csrf-token')

    def _due_progress(self, user_id, deck_id, card_id):
        with self.app.app_context():
            self.assertTrue(record_mastery_rating(user_id, deck_id, card_id, 'understood')['success'])
            progress = CardMasteryProgress.query.filter_by(user_id=user_id, card_id=card_id).one()
            progress.next_review_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
            db.session.commit()

    def test_former_public_learner_cannot_read_new_private_edits_or_submit_review(self):
        with self.app.app_context():
            owner = create_user('review_owner', 'password12345')
            learner = create_user('review_learner', 'password12345')
            deck = create_deck(owner.user_id, 'Review deck', is_public=True)
            card = add_card(deck.deck_id, 'Old prompt', ['Old answer'])
            owner_id, learner_id, deck_id, card_id = owner.user_id, learner.user_id, deck.deck_id, card.card_id
        self._due_progress(learner_id, deck_id, card_id)
        self._use_account(learner_id)
        self.assertIn(b'Old prompt', self.client.get('/review').data)

        with self.app.app_context():
            deck = db.session.get(Deck, deck_id)
            deck.is_public = False
            card = db.session.get(Card, card_id)
            card.question = 'New private prompt'
            card.answers[0].answer = 'New private answer'
            db.session.commit()
            self.assertEqual(get_due_review_cards(learner_id), [])
            self.assertIsNone(get_mastery_snapshot(learner_id, deck_id))

        for path in ('/review', '/master'):
            page = self.client.get(path)
            self.assertNotIn(b'New private prompt', page.data)
            self.assertNotIn(b'New private answer', page.data)
        denied = self.client.post('/review/rate', data={
            'deck_id': deck_id, 'card_id': card_id, 'rating': 'understood',
        }, headers=self.csrf())
        self.assert_json_error(denied, 404)
        with self.app.app_context():
            self.assertEqual(CardMasteryProgress.query.filter_by(user_id=learner_id, card_id=card_id).one().reviewed_count, 1)
        self._use_account(owner_id)
        self.assertIn(b'New private prompt', self.client.get(f'/view?deck_id={deck_id}', follow_redirects=True).data)

    def test_removed_collaborator_loses_due_review_and_current_content(self):
        with self.app.app_context():
            owner = create_user('collab_owner', 'password12345')
            learner = create_user('collab_learner', 'password12345')
            deck = create_deck(owner.user_id, 'Collaborative review')
            card = add_card(deck.deck_id, 'Before removal', ['Answer'])
            db.session.add(DeckCollaborator(deck_id=deck.deck_id, user_id=learner.user_id))
            db.session.commit()
            learner_id, deck_id, card_id = learner.user_id, deck.deck_id, card.card_id
        self._due_progress(learner_id, deck_id, card_id)
        self._use_account(learner_id)
        self.assertIn(b'Before removal', self.client.get('/review').data)
        with self.app.app_context():
            db.session.delete(db.session.get(DeckCollaborator, (deck_id, learner_id)))
            db.session.get(Card, card_id).question = 'After removal secret'
            db.session.commit()
        self.assertNotIn(b'After removal secret', self.client.get('/review').data)
        self.assertNotIn(b'After removal secret', self.client.get(f'/view?deck_id={deck_id}', follow_redirects=True).data)
        self.assert_json_error(self.client.post('/review/rate', data={
            'deck_id': deck_id, 'card_id': card_id, 'rating': 'understood',
        }, headers=self.csrf()), 404)

    def test_unlisted_study_capability_is_bound_revocable_and_read_only(self):
        with self.app.app_context():
            owner = create_user('link_owner', 'password12345')
            recipient = create_user('link_recipient', 'password12345')
            deck = create_deck(owner.user_id, 'Unlisted study deck')
            other = create_deck(owner.user_id, 'Other private deck')
            add_card(deck.deck_id, 'Unlisted question', ['Unlisted answer'])
            db.session.add_all([
                DeckShareLink(token='study-view-link', deck_id=deck.deck_id, permission='view'),
                DeckShareLink(token='study-copy-link', deck_id=deck.deck_id, permission='copy'),
            ])
            db.session.commit()
            deck_id, other_id, recipient_id = deck.deck_id, other.deck_id, recipient.user_id

        preview = self.client.get('/s/study-view-link')
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.headers['Cache-Control'], 'no-store, private')
        self.assertEqual(preview.headers['Referrer-Policy'], 'no-referrer')
        parser = _StudyLinkParser()
        parser.feed(preview.get_data(as_text=True))
        self.assertIsNotNone(parser.study_link)
        self.assertIn('share_token=study-view-link', parser.study_link)
        for user_id in (None, recipient_id):
            self._use_account(user_id)
            page = self.client.get(parser.study_link)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'Unlisted question', page.data)
            self.assertIn(b'Unlisted answer', page.data)
            self.assertEqual(page.headers['Cache-Control'], 'no-store, private')
            self.assertEqual(page.headers['Referrer-Policy'], 'no-referrer')
            self.assertNotIn('X-Cards-Public', page.headers)
            if user_id:
                self.assertIn(b'id="studyShareToken"', page.data)

        for url in (
            f'/view?deck_id={deck_id}',
            f'/view?deck_id={deck_id}&share_token=invalid',
            f'/view?deck_id={other_id}&share_token=study-view-link',
        ):
            self.assertNotIn(b'Unlisted question', self.client.get(url).data)
        self.assertEqual(self.client.get('/s/invalid').status_code, 302)
        self.assert_json_error(self.client.post('/add_card', data={
            'deck_id': deck_id, 'question': 'Unauthorized edit', 'answers': 'No',
        }, headers=self.csrf()), 403)
        self.assertNotIn(b'Unlisted question', self.client.get(f'/edit?deck_id={deck_id}').data)
        view_copy = self.client.post('/copy_public_deck', data={
            'deck_id': deck_id, 'share_token': 'study-view-link',
        }, headers=self.csrf())
        self.assertEqual(view_copy.status_code, 302)
        self.assertTrue(view_copy.headers['Location'].endswith('/search'))
        wrong_deck_copy = self.client.post('/copy_public_deck', data={
            'deck_id': other_id, 'share_token': 'study-copy-link',
        }, headers=self.csrf())
        self.assertTrue(wrong_deck_copy.headers['Location'].endswith('/search'))
        allowed_copy = self.client.post('/copy_public_deck', data={
            'deck_id': deck_id, 'share_token': 'study-copy-link',
        }, headers=self.csrf())
        self.assertIn('/edit?', allowed_copy.headers['Location'])

        with self.app.app_context():
            db.session.delete(db.session.get(DeckShareLink, 'study-view-link'))
            db.session.commit()
        self.assertNotIn(b'Unlisted question', self.client.get(parser.study_link).data)
        self.assertEqual(self.client.get('/s/study-view-link').status_code, 302)
        with self.app.app_context():
            db.session.get(Deck, deck_id).is_suspended = True
            db.session.commit()
        self.assertNotIn(b'Unlisted question', self.client.get(
            f'/view?deck_id={deck_id}&share_token=study-copy-link',
        ).data)
        self.assertEqual(self.client.get('/s/study-copy-link').status_code, 302)
        denied_copy = self.client.post('/copy_public_deck', data={
            'deck_id': deck_id, 'share_token': 'study-copy-link',
        }, headers=self.csrf())
        self.assertTrue(denied_copy.headers['Location'].endswith('/search'))
