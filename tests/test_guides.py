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

    def test_guide_menu_links_to_both_topic_lists(self):
        # Guests and members should reach the same public topics.
        for signed_in in (False, True):
            if signed_in:
                self.user_session()
            page = self.client.get('/guides').text
            for topic in ('import', 'getting-started'):
                self.assertIn(f'href="/guides#{topic}"', page)
                self.assertIn(f'id="{topic}"', page)
            self.assertIn('<summary class="fw-semibold mb-2">Create a collection', page)

    def test_getting_started_covers_quizzes_and_study_modes(self):
        # Each topic should open independently, even before sign-in.
        section = self.client.get('/guides').text.split('id="getting-started">', 1)[1].split('</section>', 1)[0]
        topics = re.findall(r'<details[^>]* id="([^"]+)"', section)
        self.assertEqual(len(topics), len(set(topics)))
        for topic in (
            'create-a-quiz', 'study-with-flashcards', 'type-answers', 'multiple-choice',
            'true-or-false', 'speed-round', 'master-deck-mastery', 'matching-game',
            'reorder-game', 'take-a-quiz', 'review-queue', 'exam-plan-and-mock-exam',
        ):
            self.assertIn(topic, topics)

    def test_member_shortcuts(self):
        self.user_session()
        page = self.client.get('/guides')
        self.assertIn('href="/edit?action=import"', page.text)
        self.assertIn('href="/collections">Open Collections', page.text)
        self.assertIn('/guides#import', self.client.get('/edit').text)
