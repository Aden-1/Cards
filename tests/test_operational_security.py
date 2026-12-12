"""Coverage for operational observability and account-security upgrades."""

import ssl
import time
from unittest.mock import patch

from models import AuditLog, Card, CardAnswer, Deck, User, db
from cards.observability import _before_send
from cards.csv_safety import spreadsheet_safe_cell
from scripts.check_dependency_licenses import approved
from services import (
    _send_email,
    _totp_code,
    begin_totp_setup,
    confirm_totp_setup,
    consume_totp_code,
    consume_two_factor_recovery_code,
    create_user,
    enable_email_two_factor,
    generate_email_verification_token,
    build_email_verification_url,
    issue_email_two_factor_code,
    regenerate_two_factor_recovery_codes,
    verify_email_two_factor_code,
    verify_email_with_token,
    export_deck_as_text,
)
from services.authorization import audit_event
from tests.support import CardsTestCase


class OperationalSecurityTests(CardsTestCase):
    def test_email_setup_explains_prerequisites_and_queue_failures(self):
        user_id = self.user_session()
        self.app.config['PASSWORD_RESET_EMAILS_ENABLED'] = True
        page = self.client.get('/account')
        self.assertIn(b'Add a recovery email', page.data)
        self.assertNotIn(b'Enable Email 2FA', page.data)
        with self.app.app_context():
            db.session.get(User, user_id).email = 'member@example.test'
            db.session.commit()
        page = self.client.get('/account')
        self.assertIn(b'Send verification link', page.data)
        self.assertNotIn(b'Enable Email 2FA', page.data)
        with patch('cards.routes._queue_account_email', return_value=False):
            failed = self.client.post('/account/verify-email', headers=self.csrf())
        self.assertEqual(failed.status_code, 503)
        self.assertIn(b'Could not queue', failed.data)

    def test_email_setup_shows_feedback_and_preserves_recovery_codes(self):
        user_id = self.user_session()
        self.app.config['PASSWORD_RESET_EMAILS_ENABLED'] = True
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.email = 'member@example.test'
            user.email_verified_at = db.func.now()
            db.session.commit()

        def enable(password):
            return self.client.post('/account/two-factor/email', headers=self.csrf(),
                                    data={'current_password': password})

        self.assertIn(b'Enable Email 2FA', self.client.get('/account').data)
        wrong = enable('incorrect')
        self.assertEqual(wrong.status_code, 400)
        self.assertLess(wrong.data.index(b'was incorrect'), wrong.data.index(b'Enable Email 2FA'))
        result = enable('password12345')
        self.assertEqual(result.status_code, 200)
        self.assertIn(b'Save these recovery codes now', result.data)
        with self.app.app_context():
            user = db.session.get(User, user_id)
            self.assertEqual(user.two_factor_method, 'email')
            hashes = user.two_factor_recovery_code_hashes
        # Replaying the form must not invalidate the codes that were just saved.
        self.assertEqual(enable('password12345').status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.session.get(User, user_id).two_factor_recovery_code_hashes, hashes)

    def test_email_verifies_server_identity_before_sending(self):
        self.app.config.update(
            IS_PRODUCTION=True, MAIL_SERVER='smtp.example.test', MAIL_DEFAULT_SENDER='cards@example.test',
        )
        # Inspect the actual TLS contexts passed to both SMTP transports.
        with self.app.app_context(), patch('smtplib.SMTP') as plain, patch('smtplib.SMTP_SSL') as secure:
            self.app.config.update(MAIL_USE_SSL=False, MAIL_USE_TLS=False)
            with self.assertRaisesRegex(RuntimeError, 'requires STARTTLS'):
                _send_email('recipient@example.test', 'Test', 'Message')
            plain.assert_not_called()

            self.app.config['MAIL_USE_TLS'] = True
            _send_email('recipient@example.test', 'Test', 'Message')
            starttls = plain.return_value.__enter__.return_value.starttls
            self.app.config.update(MAIL_USE_SSL=True, MAIL_USE_TLS=False)
            _send_email('recipient@example.test', 'Test', 'Message')
            for call in (starttls.call_args, secure.call_args):
                context = call.kwargs['context']
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def _user(self, username='operations_user'):
        user = create_user(username, 'password12345', email=f'{username}@example.test')
        return user

    def test_dependency_license_policy_accepts_mit_zero_without_weakening_composites(self):
        self.assertTrue(approved('MIT-0'))
        self.assertFalse(approved('MIT-0 OR AGPL-3.0-only'))

    def test_email_verification_token_is_consumed_for_matching_account(self):
        with self.app.app_context():
            user = self._user('verification_user')
            token = generate_email_verification_token(user)
            verified = verify_email_with_token(token)
            self.assertEqual(verified.user_id, user.user_id)
            self.assertIsNotNone(verified.email_verified_at)

    def test_email_verification_uses_fragment_exchange_and_clean_url(self):
        self.app.config['EMAIL_VERIFICATION_URL_BASE'] = (
            'https://cards.example.test/verify-email'
        )
        with self.app.app_context():
            user = self._user('verification_exchange_user')
            token = generate_email_verification_token(user)
            verification_url = build_email_verification_url(token)
            user_id = user.user_id

        self.assertIn('#token=', verification_url)
        self.assertNotIn('?token=', verification_url)
        with self.client.session_transaction() as current_session:
            current_session['csrf_token'] = 'contract-csrf-token'
        landing = self.client.get('/verify-email')
        self.assertEqual(landing.headers['Referrer-Policy'], 'no-referrer')
        self.assertIn(b'data-token-exchange="verify-email"', landing.data)
        self.assertNotIn(token.encode(), landing.data)

        exchanged = self.client.post(
            '/verify-email',
            json={'exchange_token': token},
            headers={
                **self.csrf(),
                'Accept': 'application/json',
            },
        )
        self.assertEqual(exchanged.status_code, 200)
        self.assertTrue(exchanged.get_json()['success'])
        completed = self.client.get('/verify-email')
        self.assertIn(b'Your email is verified', completed.data)
        self.assertNotIn(token.encode(), completed.data)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(User, user_id).email_verified_at)

    def test_email_and_totp_two_factor_codes_work(self):
        with self.app.app_context():
            email_user = self._user('email_2fa_user')
            email_user.email_verified_at = db.func.now()
            db.session.commit()
            self.assertTrue(enable_email_two_factor(email_user, 'password12345'))
            code = issue_email_two_factor_code(email_user)
            self.assertTrue(verify_email_two_factor_code(email_user, code))
            self.assertFalse(verify_email_two_factor_code(email_user, code))

            app_user = self._user('app_2fa_user')
            secret, provisioning_uri = begin_totp_setup(app_user, 'password12345')
            self.assertIn(f'secret={secret}', provisioning_uri)
            recovery_codes = confirm_totp_setup(app_user, _totp_code(secret))
            self.assertEqual(len(recovery_codes), 8)
            self.assertEqual(app_user.two_factor_method, 'totp')
            self.assertNotIn(secret, app_user.two_factor_totp_secret)
            self.assertNotIn(recovery_codes[0], app_user.two_factor_recovery_code_hashes)

    def test_overlapping_email_challenges_cannot_reuse_or_clear_a_code(self):
        with self.app.app_context():
            user = self._user('email_overlap')
            user.email_verified_at = db.func.now()
            db.session.commit()
            self.assertTrue(enable_email_two_factor(user, 'password12345'))
            code = issue_email_two_factor_code(user)
            # Keep the snapshot a second request would have read before the first commit.
            user_id = user.user_id
            db.session.expunge(user)
            current = db.session.get(User, user_id)
            self.assertTrue(verify_email_two_factor_code(current, code))
            self.assertFalse(verify_email_two_factor_code(user, code))
            replacement = issue_email_two_factor_code(current)
            self.assertFalse(verify_email_two_factor_code(user, code))
            self.assertTrue(verify_email_two_factor_code(current, replacement))

    def test_recovery_codes_are_one_time_and_regeneration_invalidates_old_codes(self):
        with self.app.app_context():
            user = self._user('recovery_code_user')
            secret, _ = begin_totp_setup(user, 'password12345')
            original_codes = confirm_totp_setup(user, _totp_code(secret))

            self.assertTrue(consume_two_factor_recovery_code(user, original_codes[0]))
            self.assertFalse(consume_two_factor_recovery_code(user, original_codes[0]))
            replacement_codes = regenerate_two_factor_recovery_codes(user, 'password12345')
            self.assertEqual(len(replacement_codes), 8)
            self.assertFalse(consume_two_factor_recovery_code(user, original_codes[1]))
            self.assertTrue(consume_two_factor_recovery_code(user, replacement_codes[0]))

    def test_recovery_code_can_complete_login_only_once(self):
        with self.app.app_context():
            user = self._user('recovery_login_user')
            secret, _ = begin_totp_setup(user, 'password12345')
            recovery_codes = confirm_totp_setup(user, _totp_code(secret))
            recovery_code = recovery_codes[0]

        def begin_login():
            self.client.get('/login')
            with self.client.session_transaction() as current_session:
                csrf_token = current_session['csrf_token']
            response = self.client.post('/login', data={
                'username': 'recovery_login_user',
                'password': 'password12345',
                'csrf_token': csrf_token,
            })
            self.assertEqual(response.status_code, 302)
            with self.client.session_transaction() as current_session:
                return current_session['csrf_token']

        csrf_token = begin_login()
        response = self.client.post('/two-factor', data={
            'code': recovery_code,
            'csrf_token': csrf_token,
        })
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as current_session:
            self.assertIn('user_id', current_session)
            current_session.clear()

        csrf_token = begin_login()
        reused = self.client.post('/two-factor', data={
            'code': recovery_code,
            'csrf_token': csrf_token,
        })
        self.assertEqual(reused.status_code, 401)

    def test_audit_events_are_persisted_and_admin_view_is_protected(self):
        with self.app.app_context():
            admin = create_user('audit_admin', 'password12345', role='admin')
            audit_event('test_event', admin, 'success', target_type='deck', target_id=12, source='test')
            self.assertEqual(AuditLog.query.filter_by(event='test_event').count(), 1)
            admin_id, auth_version = admin.user_id, admin.auth_version
        self.assertEqual(self.client.get('/admin/audit-log').status_code, 302)
        with self.client.session_transaction() as session:
            session.update(user_id=admin_id, auth_version=auth_version, csrf_token='contract-csrf-token')
        response = self.client.get('/admin/audit-log?event=test_event')
        self.assertEqual(response.status_code, 200)
        self.assertIn('test_event', response.get_data(as_text=True))

    def test_csv_exports_neutralize_spreadsheet_formulas(self):
        self.assertEqual(spreadsheet_safe_cell('  =SUM(1,1)'), "'  =SUM(1,1)")
        self.assertEqual(spreadsheet_safe_cell('ordinary text'), 'ordinary text')

        with self.app.app_context():
            admin = create_user('csv_admin', 'password12345', role='admin')
            deck = Deck(owned_by=admin.user_id, description='CSV safety')
            db.session.add(deck)
            db.session.flush()
            card = Card(deck_id=deck.deck_id, question='=HYPERLINK("https://bad.test")', position=1)
            db.session.add(card)
            db.session.flush()
            db.session.add(CardAnswer(card_id=card.card_id, answer=' +1+1'))
            audit_event(
                '=malicious_event', admin, 'success', target_type='deck',
                target_id=deck.deck_id, supplied='@external',
            )
            db.session.commit()
            exported_deck = export_deck_as_text(deck)
            admin_id, auth_version = admin.user_id, admin.auth_version

        self.assertIn("'=HYPERLINK", exported_deck)
        self.assertIn("' +1+1", exported_deck)
        with self.client.session_transaction() as session:
            session.update(user_id=admin_id, auth_version=auth_version, csrf_token='contract-csrf-token')
        response = self.client.get('/admin/audit-log?format=csv')
        self.assertEqual(response.status_code, 200)
        self.assertIn("'=malicious_event", response.get_data(as_text=True))

    def test_error_reports_exclude_signup_fields_and_private_form_data(self):
        from cards.observability import configure_error_tracking

        # Inspect the SDK configuration without sending any events.
        self.app.config['SENTRY_DSN'] = 'test'
        with patch('sentry_sdk.init') as initialize:
            configure_error_tracking(self.app)
            self.assertEqual(initialize.call_args.kwargs['max_request_body_size'], 'never')
            self.assertFalse(initialize.call_args.kwargs['include_local_variables'])

        event = _before_send({
            'extra': {'age_group': 'minor', 'guardian_permission': 'yes', 'accept_terms': 'yes'},
            'message': 'age_group=minor guardian_permission=yes',
        }, None)
        self.assertEqual(set(event['extra'].values()), {'[Filtered]'})
        self.assertNotIn('minor', event['message'])
        self.assertNotIn('yes', event['message'])

    def test_sentry_scrubber_removes_credentials_and_email(self):
        event = _before_send({
            'request': {
                'url': 'https://cards.example.test/reset-password?token=reset-secret',
                'query_string': 'token=reset-secret',
                'headers': {
                    'Authorization': 'secret',
                    'X-CSRFToken': 'csrf-secret',
                },
                'data': {
                    'email': 'person@example.test',
                    'new_password': 'password-secret',
                    'safe': 'yes',
                },
            },
            'message': 'delivery failed for person@example.test token=reset-secret',
        }, None)
        self.assertEqual(event['request']['headers']['Authorization'], '[Filtered]')
        self.assertEqual(event['request']['headers']['X-CSRFToken'], '[Filtered]')
        self.assertEqual(event['request']['data']['email'], '[Filtered]')
        self.assertEqual(event['request']['data']['new_password'], '[Filtered]')
        self.assertEqual(event['request']['data']['safe'], 'yes')
        self.assertEqual(event['request']['url'], 'https://cards.example.test/reset-password')
        self.assertEqual(event['request']['query_string'], '[Filtered]')
        self.assertNotIn('person@example.test', event['message'])
        self.assertNotIn('reset-secret', event['message'])

    def test_private_urls_are_filtered_in_error_reports_and_breadcrumbs(self):
        # These values can appear in URLs, request descriptions and breadcrumbs.
        for path in ('/s/', '/sq/', '/quiz/attempt/'):
            url = f'https://cards.example.test{path}private-id?quiz_share_token=private-query'
            event = _before_send({'url': url, 'message': f'GET {url}'}, None)
            self.assertNotIn('private-id', str(event))
            self.assertNotIn('private-query', str(event))

    def test_authenticator_rejects_used_and_older_steps(self):
        with self.app.app_context(), patch('cards.services.core.time.time', return_value=1800000000):
            user = self._user('one_time_login')
            secret, _ = begin_totp_setup(user, 'password12345')
            setup_code = _totp_code(secret)
            self.assertTrue(confirm_totp_setup(user, setup_code))
            self.assertFalse(consume_totp_code(user, setup_code))
            self.assertFalse(consume_totp_code(user, '１２３４５６'))
            # A slightly fast phone still works, but its code only works once.
            next_code = _totp_code(secret, 1800000030)
            self.assertTrue(consume_totp_code(user, next_code))
            self.assertFalse(consume_totp_code(user, next_code))
            self.assertFalse(consume_totp_code(user, setup_code))

    def test_totp_login_requires_a_second_code(self):
        with self.app.app_context():
            user = self._user('totp_login_user')
            secret, _ = begin_totp_setup(user, 'password12345')
            self.assertTrue(confirm_totp_setup(user, _totp_code(secret)))

        self.client.get('/login')
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']
        response = self.client.post('/login', data={'username': 'totp_login_user', 'password': 'password12345', 'csrf_token': csrf_token})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/two-factor', response.headers['Location'])
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']
        # Move to the next authenticator window after enrollment.
        next_code = _totp_code(secret, time.time() + 30)
        response = self.client.post('/two-factor', data={'code': next_code, 'csrf_token': csrf_token})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertIn('user_id', session)

    def test_pending_two_factor_challenge_is_revoked_by_auth_version_change(self):
        with self.app.app_context():
            user = self._user('revoked_totp_login')
            secret, _ = begin_totp_setup(user, 'password12345')
            self.assertTrue(confirm_totp_setup(user, _totp_code(secret)))
            user_id = user.user_id

        self.client.get('/login')
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']
        self.client.post('/login', data={
            'username': 'revoked_totp_login',
            'password': 'password12345',
            'csrf_token': csrf_token,
        })
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']

        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.set_password('newpassword123')
            user.auth_version += 1
            db.session.commit()

        response = self.client.post('/two-factor', data={
            'code': _totp_code(secret),
            'csrf_token': csrf_token,
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.headers['Location'])
        with self.client.session_transaction() as session:
            self.assertNotIn('user_id', session)

    def test_pending_two_factor_challenge_expires(self):
        with self.app.app_context():
            user = self._user('expired_totp_login')
            secret, _ = begin_totp_setup(user, 'password12345')
            self.assertTrue(confirm_totp_setup(user, _totp_code(secret)))

        self.client.get('/login')
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']
        self.client.post('/login', data={
            'username': 'expired_totp_login',
            'password': 'password12345',
            'csrf_token': csrf_token,
        })
        with self.client.session_transaction() as session:
            csrf_token = session['csrf_token']
            session['pending_two_factor_issued_at'] = 0

        response = self.client.post('/two-factor', data={
            'code': _totp_code(secret),
            'csrf_token': csrf_token,
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.headers['Location'])
