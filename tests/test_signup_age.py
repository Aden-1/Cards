"""Registration checks must apply even when browser validation is skipped."""

import json

from models import AuditLog, User
from tests.support import CardsTestCase


class SignupAgeTests(CardsTestCase):
    def test_header_checks_do_not_submit_account_forms(self):
        # Link checkers can inspect both pages without logging a failed login.
        for path in ('/login', '/register'):
            self.assertEqual(self.client.head(path).status_code, 200)
        with self.app.app_context():
            self.assertEqual(AuditLog.query.count(), 0)

    def signup(self, **changes):
        # Exercise the real form with valid credentials unless a test overrides them.
        fields = dict(username='age_test', password='password12345',
                      confirm_password='password12345', accept_terms='yes')
        return self.client.post('/register', headers=self.csrf(), data=fields | changes)

    def choose(self, group):
        return self.client.post('/register', headers=self.csrf(), data={'age_group': group})

    def test_age_screen_precedes_account_fields(self):
        html = self.client.get('/register').data
        self.assertIn(b'name="age_group"', html)
        for field in ('username', 'email', 'password', 'accept_terms'):
            self.assertNotIn(f'name="{field}"'.encode(), html)
        self.assertEqual(self.signup().status_code, 400)
        self.assertEqual(self.choose('unknown').status_code, 400)
        self.assertEqual(self.client.post('/register', headers=self.csrf(),
                                          json={'age_group': ['adult']}).status_code, 400)
        with self.app.app_context():
            self.assertEqual(User.query.count(), 0)

    def test_underage_cannot_retry_in_same_session(self):
        self.assertEqual(self.choose('under13').status_code, 403)
        self.assertEqual(self.client.get('/register').status_code, 403)
        self.assertEqual(self.signup(age_group='adult').status_code, 403)
        with self.app.app_context():
            self.assertEqual(User.query.count(), 0)
            self.assertEqual(AuditLog.query.count(), 0)

    def test_minor_needs_both_confirmations(self):
        self.assertEqual(self.choose('minor').status_code, 303)
        self.assertIn(b'name="guardian_permission"', self.client.get('/register').data)
        # Changing the posted age cannot override the signed session.
        self.assertEqual(self.signup(age_group='adult').status_code, 400)
        self.assertEqual(self.signup(guardian_permission='yes', accept_terms='no').status_code, 400)
        self.assertEqual(self.signup(guardian_permission='yes').status_code, 302)
        with self.app.app_context():
            audit = AuditLog.query.filter_by(event='account_registered').one()
            details = json.loads(audit.metadata_json)
            self.assertTrue(details['guardian_permission_attested'])
            self.assertIn(details['terms_accepted'], self.client.get('/terms').get_data(as_text=True))
        with self.client.session_transaction() as session:
            self.assertNotIn('signup_age_group', session)

    def test_adult_must_accept_terms_in_form(self):
        self.assertEqual(self.choose('adult').status_code, 303)
        form = self.client.get('/register').data
        self.assertNotIn(b'name="guardian_permission"', form)
        self.assertIn(b'name="accept_terms"', form)
        response = self.client.post('/register?accept_terms=yes', headers=self.csrf(), data={
            'username': 'age_test', 'password': 'password12345', 'confirm_password': 'password12345',
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.signup().status_code, 302)

    def test_closed_registration_blocks_both_steps(self):
        # An application can close registration between the two screens.
        self.assertEqual(self.choose('adult').status_code, 303)
        self.app.config['PUBLIC_REGISTRATION_ENABLED'] = False
        self.assertEqual(self.signup().status_code, 403)
        self.client = self.app.test_client()
        self.assertEqual(self.choose('adult').status_code, 403)
