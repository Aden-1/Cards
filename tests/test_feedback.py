"""Exercise the in-app feedback inbox without using any mail services."""

from unittest.mock import patch

from sqlalchemy.exc import SQLAlchemyError

from models import Feedback, User, db
from tests.support import CardsTestCase


class FeedbackTests(CardsTestCase):
    def test_guest_cannot_view_or_submit_feedback(self):
        page = self.client.get('/')
        self.assertNotIn(b'feedbackLauncher', page.data)
        self.assertNotIn(b'feedbackForm', page.data)
        self.assertEqual(page.headers['X-Cards-Public'], '1')
        self.assertNotIn('Set-Cookie', page.headers)
        self.assertEqual(self.client.get('/feedback/token').status_code, 404)
        # A valid guest CSRF token must never substitute for signing in.
        result = self.client.post('/feedback', headers=self.csrf(), json={'message': 'Test'})
        self.assertEqual(result.status_code, 401)
        with self.app.app_context():
            self.assertEqual(Feedback.query.count(), 0)

    def test_signed_in_user_can_submit_without_page_details(self):
        self.user_session()
        self.assertIn(b'feedbackLauncher', self.client.get('/', follow_redirects=True).data)
        headers = self.csrf()
        with patch('services.enqueue_account_email') as email:
            result = self.client.post('/feedback', headers=headers, json={
                'message': '  Please add audio.  ', 'page': 'search', 'include_page': False,
            })
            self.assertEqual(result.status_code, 201)
            email.assert_not_called()
        with self.app.app_context():
            feedback = Feedback.query.one()
            self.assertEqual(feedback.message, 'Please add audio.')
            self.assertIsNone(feedback.page)
            self.assertIsNotNone(feedback.created_at)

    def test_opt_in_only_saves_a_known_page_label(self):
        self.user_session()
        headers = self.csrf()
        result = self.client.post('/feedback', headers=headers, json={
            'message': 'Great!', 'include_page': True, 'page': 'view',
            'url': '/view?share_token=private', 'created_at': '1999-01-01',
        })
        self.assertEqual(result.status_code, 201)
        invalid = self.client.post('/feedback', headers=headers, json={
            'message': 'Test', 'include_page': True, 'page': '/s/private',
        })
        self.assertEqual(invalid.status_code, 400)
        with self.app.app_context():
            feedback = Feedback.query.one()
            self.assertEqual(feedback.page, 'Study Cards')
            self.assertNotEqual(feedback.created_at.year, 1999)

    def test_invalid_and_unprotected_submissions_are_rejected(self):
        self.user_session()
        self.assertEqual(self.client.post('/feedback', json={'message': 'Test'}).status_code, 400)
        for message in (None, [], '   ', 'x' * 2001, 'a\x00b'):
            result = self.client.post('/feedback', headers=self.csrf(), json={'message': message})
            self.assertEqual(result.status_code, 400)
        with self.app.app_context():
            self.assertEqual(Feedback.query.count(), 0)

    def test_feedback_is_rate_limited(self):
        self.user_session()
        with patch.dict(self.app.config['RATE_LIMITS'], feedback='1 per minute'):
            headers = self.csrf()
            for status in (201, 429):
                result = self.client.post('/feedback', headers=headers, json={'message': 'Hi'})
                self.assertEqual(result.status_code, status)

    def test_failed_save_does_not_leak_or_keep_the_message(self):
        self.user_session()
        with patch.object(db.session, 'commit', side_effect=SQLAlchemyError('private message')):
            with self.assertLogs(self.app.logger, level='ERROR') as logs:
                result = self.client.post('/feedback', headers=self.csrf(), json={'message': 'private message'})
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('private message', str(logs.output))
        self.assertNotIn(b'private message', result.data)
        with self.app.app_context():
            self.assertEqual(Feedback.query.count(), 0)

    def test_inbox_is_private_escaped_and_paginated(self):
        self.assertEqual(self.client.get('/admin/feedback').status_code, 302)
        user_id = self.user_session()
        self.assertEqual(self.client.get('/admin/feedback', headers={'Accept': 'application/json'}).status_code, 403)
        with self.app.app_context():
            db.session.get(User, user_id).role = 'admin'
            db.session.add_all([Feedback(message=f'Message #{i}.') for i in range(20)])
            db.session.add(Feedback(message='<b>Newest</b>'))
            db.session.commit()
        page = self.client.get('/admin/feedback')
        self.assertEqual(page.status_code, 200)
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertIn(b'&lt;b&gt;Newest&lt;/b&gt;', page.data)
        self.assertNotIn(b'Message #0.', page.data)
        self.assertIn(b'Message #0.', self.client.get('/admin/feedback?page=2').data)

    def _admin_message(self):
        user_id = self.user_session()
        with self.app.app_context():
            db.session.get(User, user_id).role = 'admin'
            item = Feedback(message='Review this idea')
            db.session.add(item)
            db.session.commit()
            return f'/admin/feedback/{item.feedback_id}'

    def test_save_filter_change_category_restore_and_delete(self):
        url = self._admin_message()
        for category in ('feature', 'bug', 'other'):
            response = self.client.post(url, headers=self.csrf(), data={'action': 'save', 'category': category})
            self.assertEqual(response.status_code, 303)
            self.assertNotIn(b'Review this idea', self.client.get('/admin/feedback').data)
            for view in ('saved', 'feature', 'bug', 'other'):
                page = self.client.get('/admin/feedback?view=' + view)
                self.assertEqual(b'Review this idea' in page.data, view in ('saved', category))
        self.client.post(url, headers=self.csrf(), data={'action': 'restore'})
        self.assertIn(b'Review this idea', self.client.get('/admin/feedback').data)
        result = self.client.post(url, headers=self.csrf(), data={'action': 'delete', 'confirm': 'delete'})
        self.assertEqual(result.status_code, 303)
        with self.app.app_context():
            self.assertEqual(Feedback.query.count(), 0)

    def test_feedback_changes_require_admin_valid_category_and_confirmation(self):
        url = self._admin_message()
        delete = {'action': 'delete', 'confirm': 'delete'}
        self.assertEqual(self.client.post(url, data=delete).status_code, 400)
        for data in ({'action': 'delete'}, {'action': 'save', 'category': 'unknown'}, {'action': 'save'}):
            self.assertEqual(self.client.post(url, headers=self.csrf(), data=data).status_code, 400)
        self.user_session('ordinary_user')
        headers = {**self.csrf(), 'Accept': 'application/json'}
        self.assertEqual(self.client.post(url, headers=headers, data=delete).status_code, 403)
        with self.app.app_context():
            self.assertIsNone(Feedback.query.one().category)

    def test_last_saved_message_on_second_page_returns_to_same_filter(self):
        url = self._admin_message()
        with self.app.app_context():
            Feedback.query.one().category = 'bug'
            db.session.add_all([Feedback(message='Remaining', category='bug') for _ in range(20)])
            db.session.commit()
        page = self.client.get('/admin/feedback?view=bug')
        self.assertIn(b'view=bug', page.data)
        response = self.client.post(url + '?view=bug&page=2', headers=self.csrf(),
                                    data={'action': 'restore'}, follow_redirects=True)
        self.assertEqual(response.request.args['view'], 'bug')
        self.assertEqual(response.request.args['page'], '1')
        self.assertIn(b'Remaining', response.data)
