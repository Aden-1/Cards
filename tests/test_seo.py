"""Check the public discovery surface as an anonymous and signed-in visitor."""

import json
import re
from unittest.mock import patch
from xml.etree import ElementTree

from models import CuratedCollection, Deck, Quiz, User, db
from services import add_card
from tests.support import CardsTestCase


class DiscoveryTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.user_session()
        self.guest = self.app.test_client()
        with self.app.app_context():
            db.session.add_all([
                Deck(owned_by=self.owner, description='Earth Science', is_public=True,
                     detailed_description='Rocks & minerals </script><script>bad()</script>'),
                Quiz(owned_by=self.owner, title='Geology', is_public=True),
                CuratedCollection(owned_by=self.owner, title='Earth', is_public=True),
                Deck(owned_by=self.owner, description='Private notes'),
                Quiz(owned_by=self.owner, title='Hidden', is_public=True, is_suspended=True),
                CuratedCollection(owned_by=self.owner, title='Secret'),
            ])
            db.session.commit()

    def locations(self, url):
        response = self.client.get(url)
        self.assertEqual(response.mimetype, 'application/xml')
        return [node.text for node in ElementTree.fromstring(response.data).findall('.//{*}loc')]

    def test_public_metadata_uses_permanent_address_and_escaped_copy(self):
        response = self.guest.get('/decks/earth-science?utm_source=test', base_url='https://example.test')
        html = response.get_data(as_text=True)
        self.assertIn('<title>Earth Science Flashcards | Cards</title>', html)
        self.assertIn('rel="canonical" href="https://cardslearning.app/decks/earth-science"', html)
        self.assertNotIn('X-Robots-Tag', response.headers)
        self.assertNotIn('<script>bad()', html)
        match = re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html)
        data = json.loads(match[1])
        self.assertEqual(data['@type'], 'LearningResource')
        self.assertIn('Rocks & minerals', data['description'])
        self.assertIn('property="og:image"', html)
        self.assertIn('name="twitter:card"', html)
        self.assertIn('Flashcards, Practice Quizzes', self.guest.get('/').get_data(as_text=True))

    def test_sitemap_only_lists_live_public_pages(self):
        self.assertIn(b'Sitemap: https://cardslearning.app/sitemap.xml', self.guest.get('/robots.txt').data)
        locations = self.locations('/sitemap.xml')
        for path in ('/search', '/view', '/match', '/reorder', '/quiz', '/login', '/register'):
            self.assertIn('https://cardslearning.app' + path, locations)
        for suffix in ['/decks/earth-science', '/quizzes/geology', '/collections/earth']:
            self.assertIn('https://cardslearning.app' + suffix, locations)
        for url in locations:
            response = self.guest.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertIn(f'rel="canonical" href="{url}"'.encode(), response.data, url)
            self.assertNotIn('X-Robots-Tag', response.headers)
            self.assertNotIn(b'noindex', response.data)
        with self.app.app_context():
            db.session.get(User, self.owner).is_active = False
            db.session.commit()
        self.assertNotIn('https://cardslearning.app/decks/earth-science', self.locations('/sitemap.xml'))

    def test_registration_switch_controls_discovery(self):
        self.app.config['PUBLIC_REGISTRATION_ENABLED'] = False
        self.assertNotIn('https://cardslearning.app/register', self.locations('/sitemap.xml'))
        closed = self.guest.get('/register')
        self.assertEqual(closed.status_code, 403)
        self.assertIn(b'noindex', closed.data)
        self.app.config['PUBLIC_REGISTRATION_ENABLED'] = True
        with self.guest.session_transaction() as state:
            state['signup_age_group'] = 'adult'
        self.assertIn(b'noindex', self.guest.get('/register').data)

    def test_public_science_deck_is_discoverable_without_javascript(self):
        # Simulate a visitor following links from Search without a login.
        with self.app.app_context():
            deck = Deck(owned_by=self.owner, description='Science Class', is_public=True,
                        tags='Biology, Photosynthesis')
            db.session.add(deck)
            db.session.commit()
            add_card(deck.deck_id, 'Which pigment absorbs light?', ['Chlorophyll'])
        self.assertIn(b'href="/library/decks"', self.guest.get('/search').data)
        self.assertIn(b'href="/decks/science-class"', self.guest.get('/library/decks').data)
        url = 'https://cardslearning.app/decks/science-class'
        self.assertIn(url, self.locations('/sitemap.xml'))
        html = self.guest.get(url).data
        self.assertIn(b'<title>Science Class Flashcards | Cards</title>', html)
        self.assertIn(b'Which pigment absorbs light?', html)
        self.assertIn(b'Chlorophyll', html)
        self.assertIn(b'"keywords": ["Biology", "Photosynthesis"]', html)
        with self.app.app_context():
            Deck.query.filter_by(slug='science-class').one().is_public = False
            db.session.commit()
        self.assertNotIn(url, self.locations('/sitemap.xml'))
        self.assertEqual(self.guest.get(url).status_code, 404)

    def test_no_preview_for_sessions_search_private_or_token_pages(self):
        for path in ('/account', '/decks/earth-science/study', '/collections/secret',
                     '/login?next=/account', '/decks/earth-science/match', '/decks/earth-science/quiz',
                     '/view?share_token=private', '/quiz?quiz_share_token=private',
                     '/search?q=private', '/decks/earth-science?share_token=sensitive',
                     '/quizzes/geology/take', '/quizzes/hidden'):
            response = self.client.get(path)
            self.assertIn('noindex', response.headers['X-Robots-Tag'], path)
            self.assertNotIn(b'rel="canonical"', response.data, path)
            self.assertNotIn(b'og:description', response.data, path)

    def test_library_pagination_and_sitemap_splitting(self):
        with self.app.app_context():
            db.session.add_all([Deck(owned_by=self.owner, description=f'Science {i}', is_public=True)
                                for i in range(24)])
            db.session.commit()
        page = self.guest.get('/library/decks?page=2')
        self.assertIn(b'href="/decks/earth-science"', page.data)
        self.assertIn(b'rel="canonical" href="https://cardslearning.app/library/decks?page=2"', page.data)
        self.assertEqual(self.guest.get('/library/decks?page=3').status_code, 404)
        with patch('cards.seo.SITEMAP_SIZE', 10):
            files = self.locations('/sitemap.xml')
            self.assertIn('https://cardslearning.app/sitemap-decks-3.xml', files)
            urls = [url for file in files for url in self.locations(file)]
            self.assertEqual(len(urls), len(set(urls)))
            self.assertEqual(sum('/decks/' in url for url in urls), 25)
