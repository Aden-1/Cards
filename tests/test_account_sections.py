"""Structure coverage for account details, 2FA, and study preferences."""

from html.parser import HTMLParser

from models import User, db
from tests.support import CardsTestCase


class _Node:
    """Small DOM node so tests can check which controls share a panel."""

    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def text(self):
        def collect(node):
            if isinstance(node, str):
                return node
            return " ".join(filter(None, (collect(child) for child in node.children)))

        return " ".join(collect(self).split())

    def classes(self):
        return self.attrs.get("class", "").split()


class _TreeParser(HTMLParser):
    """Build enough of a tree to assert section containment."""

    _VOID = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self._VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_Node(tag, attrs))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if data.strip():
            self.stack[-1].children.append(data)


def _parse(html):
    parser = _TreeParser()
    parser.feed(html)
    return parser.root


def _iter_nodes(node):
    for child in node.children:
        if isinstance(child, _Node):
            yield child
            yield from _iter_nodes(child)


def _find(node, predicate):
    return next(
        (item for item in _iter_nodes(node) if predicate(item)),
        None,
    )


def _find_all(node, predicate):
    return [item for item in _iter_nodes(node) if predicate(item)]


def _is_form(action):
    return lambda node: node.tag == "form" and node.attrs.get("action") == action


class AccountSectionsTests(CardsTestCase):
    def _user_with_email(self, username):
        user_id = self.user_session(username)
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.email = f"{username}@example.test"
            db.session.commit()
        return user_id

    def test_email_edit_and_verification_share_one_explained_section(self):
        self.app.config["PASSWORD_RESET_EMAILS_ENABLED"] = True
        user_id = self._user_with_email("shared_email_user")
        root = _parse(self.client.get("/account").get_data(as_text=True))

        shared = [
            article for article in _find_all(root, lambda node: node.tag == "article")
            if _find(article, lambda node: node.attrs.get("id") == "email")
            and _find(article, lambda node: node.attrs.get("id") == "email-verification")
        ]
        self.assertEqual(len(shared), 1)
        article = shared[0]

        # The account form and verification resend form live in this same panel.
        profile_form = _find(article, _is_form("/account"))
        self.assertIsNotNone(profile_form)
        self.assertIsNotNone(_find(article, _is_form("/account/verify-email")))
        self.assertEqual(_find(profile_form, lambda node: node.attrs.get("id") == "email").attrs["name"], "email")

        copy = article.text().lower()
        for phrase in (
            "password recovery",
            "email two-factor authentication",
            "one email address",
            "email verification",
            "shared_email_user@example.test",
        ):
            self.assertIn(phrase, copy)

        # Preserve profile field constraints and the existing controls.
        fields = {
            node.attrs["name"]: node.attrs
            for node in _find_all(profile_form, lambda node: node.tag == "input")
            if node.attrs.get("name") != "csrf_token"
        }
        self.assertEqual(
            set(fields),
            {"username", "email", "current_password", "new_password", "confirm_password"},
        )
        self.assertEqual(fields["username"]["minlength"], "3")
        self.assertEqual(fields["username"]["maxlength"], "40")
        self.assertIn("required", fields["current_password"])
        self.assertEqual(fields["new_password"]["minlength"], "12")
        self.assertEqual(fields["confirm_password"]["minlength"], "12")
        self.assertIn("required", fields["username"])

        # Verified users see their verified address in the same shared panel.
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.email_verified_at = db.func.now()
            db.session.commit()
        verified = _parse(self.client.get("/account").get_data(as_text=True))
        verified_articles = [
            article for article in _find_all(verified, lambda node: node.tag == "article")
            if _find(article, lambda node: node.attrs.get("id") == "email-verification")
        ]
        self.assertEqual(len(verified_articles), 1)
        self.assertIn(
            "shared_email_user@example.test is verified.",
            verified_articles[0].text(),
        )

    def test_security_2fa_controls_and_recovery_codes_remain_intact(self):
        user_id = self._user_with_email("two_factor_user")
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.two_factor_method = "totp"
            db.session.commit()
        root = _parse(self.client.get("/account").get_data(as_text=True))

        security = [
            article for article in _find_all(root, lambda node: node.tag == "article")
            if _find(article, _is_form("/account/two-factor/disable"))
        ]
        self.assertEqual(len(security), 1)
        card = security[0]
        self.assertIsNotNone(_find(card, _is_form("/account/two-factor/recovery-codes")))
        self.assertIn("Two-factor authentication", card.text())
        self.assertIn("Replace Recovery Codes", card.text())
        self.assertIn("Disable Two-Factor Authentication", card.text())

        # Every POST form keeps its CSRF field.
        post_forms = _find_all(
            root,
            lambda node: node.tag == "form" and node.attrs.get("method") == "post",
        )
        self.assertTrue(post_forms)
        for form in post_forms:
            tokens = [
                node for node in _find_all(
                    form,
                    lambda item: item.tag == "input"
                    and item.attrs.get("name") == "csrf_token"
                    and item.attrs.get("type") == "hidden",
                )
                if node.attrs.get("value")
            ]
            self.assertEqual(len(tokens), 1, form.attrs.get("action"))

    def test_daily_reminder_is_a_separate_study_preferences_panel(self):
        user_id = self.user_session("study_preferences_user")
        with self.app.app_context():
            user = db.session.get(User, user_id)
            user.study_reminder_enabled = True
            user.study_reminder_minutes = 465
            db.session.commit()
        root = _parse(self.client.get("/account").get_data(as_text=True))

        preferences = [
            section for section in _find_all(root, lambda node: node.tag == "section")
            if _find(section, _is_form("/account/reminder"))
        ]
        self.assertEqual(len(preferences), 1)
        panel = preferences[0]
        account_layout = _find(
            root,
            lambda node: node.tag == "section" and "account-layout" in node.classes(),
        )
        self.assertIsNotNone(account_layout)
        self.assertIsNone(_find(account_layout, _is_form("/account/reminder")))
        self.assertIsNone(_find(panel, _is_form("/account")))
        self.assertIsNone(_find(panel, lambda node: node.attrs.get("id") == "email"))

        copy = panel.text().lower()
        for phrase in ("study preferences", "daily reminder", "in-app", "browser", "no email", "push"):
            self.assertIn(phrase, copy)

        reminder_form = _find(panel, _is_form("/account/reminder"))
        self.assertEqual(reminder_form.attrs.get("data-ajax"), "page")
        enabled = _find(
            reminder_form,
            lambda node: node.attrs.get("id") == "studyReminderEnabled",
        )
        self.assertEqual(enabled.attrs.get("name"), "enabled")
        self.assertEqual(enabled.attrs.get("value"), "yes")
        self.assertIn("checked", enabled.attrs)
        time_input = _find(
            reminder_form,
            lambda node: node.attrs.get("id") == "studyReminderTime",
        )
        self.assertEqual(time_input.attrs.get("name"), "reminder_time")
        self.assertEqual(time_input.attrs.get("type"), "time")
        self.assertEqual(time_input.attrs.get("value"), "07:45")
        self.assertIn("required", time_input.attrs)
        self.assertIsNotNone(
            _find(reminder_form, lambda node: node.attrs.get("name") == "csrf_token")
        )
