"""Check the help page against the live routes and file parser."""

import re

from services import parse_import_file
from tests.support import CardsTestCase


class GuideTests(CardsTestCase):
    def test_public_guides(self):
        page = self.client.get('/guides')
        self.assertEqual(page.status_code, 200)
        for source in ('Quizlet', 'Knowt', 'Anki', 'Brainscape', 'RemNote'):
            self.assertIn(source, page.text)
        self.assertIn('Sign in to import', page.text)
        self.assertIn('/guides</loc>', self.client.get('/sitemap.xml').text)

        # Test the actual example so future edits still produce two cards.
        sample = re.search(r'<code>(.*?)</code>', page.text, re.S).group(1)
        parsed, _ = parse_import_file(sample.encode())
        self.assertEqual(parsed['invalid_lines'], 0)
        self.assertEqual(len(parsed['cards']), 2)

    def test_member_shortcuts(self):
        self.user_session()
        page = self.client.get('/guides')
        self.assertIn('href="/edit#deck-import"', page.text)
        self.assertIn('href="/collections">Open Collections', page.text)
        self.assertIn('/guides#import', self.client.get('/edit').text)
