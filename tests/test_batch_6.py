"""Regression coverage for auth CSRF forms and the mobile registration hero."""

from html.parser import HTMLParser
from pathlib import Path
import re
import time

from models import User, db
from services import create_user, generate_password_reset_token
from tests.support import CardsTestCase


class _PostFormParser(HTMLParser):
    """Collect POST forms and their input attributes without needing a browser."""

    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'form':
            if (attributes.get('method') or 'get').lower() == 'post':
                self.current = {
                    'action': attributes.get('action') or '',
                    'inputs': [],
                }
                self.forms.append(self.current)
            else:
                self.current = None
        elif tag == 'input' and self.current is not None:
            self.current['inputs'].append(attributes)

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None


def _post_forms(html):
    parser = _PostFormParser()
    parser.feed(html)
    return parser.forms


def _csrf_token(html, action):
    for form in _post_forms(html):
        if form['action'].split('?', 1)[0] == action:
            for field in form['inputs']:
                if field.get('name') == 'csrf_token':
                    return field.get('value') or ''
    raise AssertionError(f'No CSRF field for {action}')


class AuthCsrfAndHeroTests(CardsTestCase):
    def assert_all_post_forms_have_csrf(self, html, page):
        forms = _post_forms(html)
        self.assertTrue(forms, f'{page} should contain a POST form')
        for form in forms:
            tokens = [
                field.get('value') or ''
                for field in form['inputs']
                if field.get('name') == 'csrf_token'
                and (field.get('type') or '').lower() == 'hidden'
            ]
            self.assertEqual(len(tokens), 1, (page, form['action']))
            self.assertTrue(tokens[0], (page, form['action']))

    def test_registration_hero_is_hidden_when_auth_grid_stacks(self):
        html = self.client.get('/register').get_data(as_text=True)

        self.assertRegex(
            html,
            r'<article\b[^>]*class="[^"]*\bhero-panel\b[^"]*'
            r'\bd-none\b[^"]*\bd-lg-block\b[^"]*"',
        )
        css = (
            Path(__file__).resolve().parent.parent / 'static' / 'app.css'
        ).read_text(encoding='utf-8')
        # Find the 1100px auth block even if other media queries use the same breakpoint.
        blocks = re.findall(
            r'@media \(max-width: 1100px\) \{\n(.*?)\n\}',
            css,
            re.S,
        )
        stacked = [block for block in blocks if '.auth-grid > .hero-panel' in block]
        self.assertTrue(stacked, 'No 1100px auth hero rule found')
        self.assertIn('display: none !important;', stacked[0])

    def test_auth_pages_render_hidden_csrf_inputs_for_non_js_forms(self):
        login_page = self.client.get('/login').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(login_page, '/login')
        self.assertIn('/login', [form['action'] for form in _post_forms(login_page)])

        register_page = self.client.get('/register').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(register_page, '/register age step')
        token = _csrf_token(register_page, '/register')
        self.assertEqual(
            self.client.post(
                '/register',
                data={'csrf_token': token, 'age_group': 'adult'},
            ).status_code,
            303,
        )
        details_page = self.client.get('/register').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(details_page, '/register details')

        forgot_page = self.client.get('/forgot-password').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(forgot_page, '/forgot-password')
        self.assertIn('data-ajax="page"', forgot_page)

        with self.app.app_context():
            user = create_user(
                'reset_csrf_page',
                'password12345',
                email='reset-csrf-page@example.test',
            )
            reset_token = generate_password_reset_token(user)
        reset_page = self.client.get(
            f'/reset-password?token={reset_token}',
            follow_redirects=True,
        ).get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(reset_page, '/reset-password')

        self.user_session('account_csrf_page')
        account_page = self.client.get('/account').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(account_page, '/account')
        # The profile form keeps its AJAX marker while also carrying a server token.
        self.assertRegex(
            account_page,
            r'<form[^>]*action="/account"[^>]*data-ajax="page"[^>]*>\s*'
            r'<input type="hidden" name="csrf_token" value="[^"]+"',
        )

    def test_non_js_login_posts_rendered_csrf_and_keeps_credential_checks(self):
        with self.app.app_context():
            create_user('non_js_login', 'password12345')

        page = self.client.get('/login').get_data(as_text=True)
        token = _csrf_token(page, '/login')

        invalid = self.client.post(
            '/login',
            data={
                'csrf_token': token,
                'username': 'non_js_login',
                'password': 'wrong-password',
            },
        )
        self.assertEqual(invalid.status_code, 401)
        self.assertIn(b'Invalid username or password.', invalid.data)

        valid = self.client.post(
            '/login',
            data={
                'csrf_token': token,
                'username': 'non_js_login',
                'password': 'password12345',
            },
        )
        self.assertEqual(valid.status_code, 302)

    def test_non_js_registration_posts_rendered_csrf_and_keeps_terms_check(self):
        page = self.client.get('/register').get_data(as_text=True)
        token = _csrf_token(page, '/register')
        self.assertEqual(
            self.client.post(
                '/register',
                data={'csrf_token': token, 'age_group': 'adult'},
            ).status_code,
            303,
        )

        page = self.client.get('/register').get_data(as_text=True)
        token = _csrf_token(page, '/register')
        fields = {
            'csrf_token': token,
            'username': 'non_js_signup',
            'password': 'password12345',
            'confirm_password': 'password12345',
        }
        rejected = self.client.post('/register', data=fields)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn(b'Please agree to the Terms of Service', rejected.data)

        created = self.client.post('/register', data=fields | {'accept_terms': 'yes'})
        self.assertEqual(created.status_code, 302)
        with self.app.app_context():
            self.assertIsNotNone(User.query.filter_by(username='non_js_signup').one_or_none())

    def test_non_js_account_profile_and_delete_posts_use_rendered_csrf(self):
        user_id = self.user_session('non_js_account')
        page = self.client.get('/account').get_data(as_text=True)
        token = _csrf_token(page, '/account')

        rejected = self.client.post(
            '/account',
            data={
                'csrf_token': token,
                'username': 'non_js_account',
                'current_password': 'incorrect-password',
            },
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn(b'Enter your current password', rejected.data)

        updated = self.client.post(
            '/account',
            data={
                'csrf_token': token,
                'username': 'non_js_account_renamed',
                'current_password': 'password12345',
            },
        )
        self.assertEqual(updated.status_code, 200)
        self.assertIn(b'Account updated.', updated.data)

        page = self.client.get('/account').get_data(as_text=True)
        delete_token = _csrf_token(page, '/account/delete')
        denied = self.client.post(
            '/account/delete',
            data={
                'csrf_token': delete_token,
                'current_password': 'incorrect-password',
                'confirmation': 'DELETE',
            },
        )
        self.assertEqual(denied.status_code, 400)
        self.assertIn(b'Enter your current password to delete your account.', denied.data)

        deleted = self.client.post(
            '/account/delete',
            data={
                'csrf_token': delete_token,
                'current_password': 'password12345',
                'confirmation': 'DELETE',
            },
        )
        self.assertEqual(deleted.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(db.session.get(User, user_id))

    def test_two_factor_challenge_renders_server_csrf_for_non_js_and_ajax(self):
        with self.app.app_context():
            user = create_user(
                'two_factor_csrf_page',
                'password12345',
                email='two-factor-csrf@example.test',
            )
            user.two_factor_method = 'email'
            db.session.commit()
            user_id = user.user_id
            auth_version = user.auth_version

        with self.client.session_transaction() as current_session:
            current_session.clear()
            current_session.update({
                'pending_two_factor_user_id': user_id,
                'pending_two_factor_auth_version': auth_version,
                'pending_two_factor_method': 'email',
                'pending_two_factor_issued_at': time.time(),
                'pending_two_factor_next': '/',
                'csrf_token': 'two-factor-csrf-token',
            })

        page = self.client.get('/two-factor').get_data(as_text=True)
        self.assert_all_post_forms_have_csrf(page, '/two-factor recovery')
        self.assertEqual(_csrf_token(page, ''), 'two-factor-csrf-token')
        self.assertEqual(_csrf_token(page, '/two-factor/resend'), 'two-factor-csrf-token')
        self.assertIn('data-token="two-factor-csrf-token"', page)
        self.assertIn('window.cardsCsrfToken = "two-factor-csrf-token";', page)

        invalid = self.client.post(
            '/two-factor',
            data={'csrf_token': 'two-factor-csrf-token', 'code': '000000'},
        )
        self.assertEqual(invalid.status_code, 401)
        self.assertIn(b'That verification or recovery code is invalid or expired.', invalid.data)

    def test_non_js_recovery_forms_post_rendered_csrf_and_keep_validation(self):
        self.app.config['PASSWORD_RESET_EMAILS_ENABLED'] = False
        page = self.client.get('/forgot-password').get_data(as_text=True)
        token = _csrf_token(page, '/forgot-password')

        invalid_email = self.client.post(
            '/forgot-password',
            data={'csrf_token': token, 'email': 'not-an-email'},
        )
        self.assertEqual(invalid_email.status_code, 400)
        self.assertIn(b'Enter a valid email address.', invalid_email.data)

        requested = self.client.post(
            '/forgot-password',
            data={'csrf_token': token, 'email': 'recover@example.test'},
        )
        self.assertEqual(requested.status_code, 200)
        self.assertIn(b'If that email matches an active account', requested.data)

        with self.app.app_context():
            user = create_user(
                'non_js_reset',
                'password12345',
                email='non-js-reset@example.test',
            )
            reset_token = generate_password_reset_token(user)
            user_id = user.user_id

        page = self.client.get(
            f'/reset-password?token={reset_token}',
            follow_redirects=True,
        ).get_data(as_text=True)
        token = _csrf_token(page, '/reset-password')

        weak = self.client.post(
            '/reset-password',
            data={
                'csrf_token': token,
                'password': 'short',
                'confirm_password': 'short',
            },
        )
        self.assertEqual(weak.status_code, 400)
        self.assertIn(b'Passwords must be at least 12 characters', weak.data)

        mismatch = self.client.post(
            '/reset-password',
            data={
                'csrf_token': token,
                'password': 'newpassword123',
                'confirm_password': 'different12345',
            },
        )
        self.assertEqual(mismatch.status_code, 400)
        self.assertIn(b'Passwords do not match.', mismatch.data)

        changed = self.client.post(
            '/reset-password',
            data={
                'csrf_token': token,
                'password': 'newpassword123',
                'confirm_password': 'newpassword123',
            },
        )
        self.assertEqual(changed.status_code, 302)
        with self.app.app_context():
            self.assertTrue(
                db.session.get(User, user_id).check_password('newpassword123')
            )
