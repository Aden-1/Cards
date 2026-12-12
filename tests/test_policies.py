"""Check the public policy links and the shared contact information."""

from tests.support import CardsTestCase


class PolicyTests(CardsTestCase):
    def test_pages_work_without_registration_or_login(self):
        # A closed beta must still let visitors read the policies and get help.
        self.app.config["PUBLIC_REGISTRATION_ENABLED"] = False
        home = self.client.get("/").get_data(as_text=True)
        for path in ("/privacy", "/terms", "/cookies", "/acceptable-use", "/contact"):
            with self.subTest(path=path):
                self.assertIn(f'href="{path}"', home)
                page = self.client.get(path)
                self.assertEqual(page.status_code, 200)
                self.assertIn(b"mailto:help@email.cardslearning.app", page.data)
                # The footer can be correct while a nested email link is blank.
                self.assertNotIn(b'href="mailto:"', page.data)
                self.assertIn(b"Pennsylvania", page.data)
                # Pass CSRF validation so the router can reject writes.
                self.assertEqual(self.client.post(path, headers=self.csrf()).status_code, 405)

    def test_signup_shows_policies_before_submit(self):
        # Check the form itself, so footer links alone cannot satisfy this test.
        html = self.client.get("/register").get_data(as_text=True)
        form = html.split('action="/register"', 1)[1].split('type="submit"', 1)[0]
        for path in ("/terms", "/privacy", "/acceptable-use"):
            self.assertIn(f'href="{path}"', form)

    def test_policy_content_is_available_after_login(self):
        self.user_session()
        privacy = self.client.get("/privacy").get_data(as_text=True)
        for provider in ("Heroku", "Aiven", "Mailgun", "Sentry", "GitHub"):
            self.assertIn(provider, privacy)
        self.assertIn(b"parent or legal guardian", self.client.get("/terms").data)
