"""UI coverage for public search filters, cards, and their URLs."""

import html
import re
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from tests.support import CardsTestCase


def search_results(**overrides):
    pagination = overrides.pop('pagination', {
        'page': 1, 'per_page': 9, 'has_prev': False, 'has_next': False,
        'prev_page': None, 'next_page': None,
    })
    results = {
        'decks': [],
        'quizzes': [],
        'collections': [],
        'has_exact_match': True,
        'query_tokens': ['plant'],
        'expanded_tokens': [],
        'pagination': pagination,
        'section_pagination': {
            section: dict(pagination)
            for section in ('decks', 'quizzes', 'collections')
        },
    }
    results.update(overrides)
    return results


class SearchControlsTests(CardsTestCase):
    def test_filters_css_and_ajax_are_visible_without_a_search(self):
        page = self.client.get('/search').get_data(as_text=True)
        self.assertIn('search.css?v=', page)
        self.assertIn(
            '<form class="search-bar fade-in mb-4" action="/search" method="get" '
            'role="search" aria-label="Search the public library" data-ajax="page">',
            page,
        )
        self.assertIn('id="publicSearchInput"', page)
        self.assertIn('aria-label="Search the public library"', page)
        self.assertIn('role="group" aria-label="Filter search results"', page)
        self.assertIn('<h1 class="page-title">Search the public library</h1>', page)
        self.assertNotIn('Public decks and quizzes in one place', page)
        self.assertIn('decks, quizzes, collections, and tags', page)
        self.assertIn('search-filter-action-short">Apply</span>', page)
        self.assertIn('search-filter-action-short">Reset</span>', page)
        self.assertIn('syncSearchOrder', page)
        # Filter changes sync linked controls only; submit happens via Apply/Search/Enter.
        self.assertNotIn('requestSubmit(', page)
        # Phone-friendly size labels stay concise and explain what size counts.
        self.assertIn('>Largest size</option>', page)
        self.assertIn('>Smallest size</option>', page)
        self.assertNotIn('>Most cards, questions, or decks</option>', page)
        self.assertIn('title="Size counts cards, questions, or decks"', page)
        for control in ('kind', 'order', 'sort', 'tag'):
            self.assertIn(f'name="{control}"', page)
        for control_id in ('searchKind', 'searchOrder', 'searchSort', 'searchTag'):
            self.assertIn(f'for="{control_id}"', page)
            self.assertIn(f'id="{control_id}"', page)
        self.assertIn('Deck order', page)
        self.assertIn('Sort by', page)
        self.assertIn('Reset filters', page)
        for value in ('all', 'decks', 'quizzes', 'collections'):
            self.assertIn(f'value="{value}"', page)
        for value in ('relevance', 'rating_desc', 'rating_asc', 'size_desc', 'size_asc'):
            self.assertIn(f'value="{value}"', page)
        self.assertIn('Most stars', page)
        self.assertIn('Fewest stars', page)
        self.assertIn('href="/library/decks"', page)

        css = self.client.get('/static/search.css').get_data(as_text=True)
        self.assertIn('.search-page .search-filters', css)
        self.assertIn('border-radius: 999px', css)
        self.assertIn('@media (max-width: 640px)', css)
        # Phones get a 2x2 filter grid and side-by-side actions, not stacked rows.
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr));', css)
        self.assertIn('.search-page .search-filter-actions {', css)
        self.assertIn('min-height: 44px;', css)

    def test_filter_controls_work_without_q_and_limit_results_by_kind(self):
        mocked = search_results(quizzes=[{
            'quiz_id': 2, 'slug': 'plant-quiz', 'owned_by': 1, 'is_owned': False,
            'title': 'Plant Quiz', 'description': 'Quiz description.',
            'tags': 'Science, Biology', 'is_public': True, 'question_count': 5,
            'rating_count': 3, 'average_rating': 4.2,
            'score': 1.0, 'match_reasons': [],
        }])
        with patch('services.search_public_content', return_value=mocked) as search:
            response = self.client.get('/search?kind=quizzes&sort=rating_desc')
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            '', limit=9, user_id=None,
            kind='quizzes', order='all', sort='rating_desc', tag='',
            deck_page=1, quiz_page=1, collection_page=1,
        )
        page = response.get_data(as_text=True)
        self.assertIn('Showing filtered public library results.', page)
        self.assertIn('<option value="quizzes" selected>', page)
        self.assertIn('<option value="rating_desc" selected>', page)
        # Deck-only order is disabled and cleared for quiz searches.
        order_select = re.search(
            r'<select[^>]*id="searchOrder"[^>]*>', page,
        ).group(0)
        self.assertIn('disabled', order_select)
        self.assertIn('<option value="all" selected>Any deck order</option>', page)
        self.assertIn('Plant Quiz', page)
        self.assertNotIn('<h2 class="h3 mb-1">Decks</h2>', page)
        self.assertNotIn('<h2 class="h3 mb-1">Collections</h2>', page)

    def test_deck_order_stays_enabled_for_deck_search_and_disabled_for_collections(self):
        with patch('services.search_public_content', return_value=search_results()) as search:
            response = self.client.get(
                '/search?kind=decks&order=unordered&sort=rating_desc'
            )
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            '', limit=9, user_id=None,
            kind='decks', order='unordered', sort='rating_desc', tag='',
            deck_page=1, quiz_page=1, collection_page=1,
        )
        page = response.get_data(as_text=True)
        order_select = re.search(
            r'<select[^>]*id="searchOrder"[^>]*>', page,
        ).group(0)
        self.assertNotIn('disabled', order_select)
        self.assertIn('<option value="unordered" selected>', page)

        # Collection searches do not offer the conflicting deck-only order filter.
        with patch('services.search_public_content', return_value=search_results()):
            collections_page = self.client.get(
                '/search?kind=collections&order=ordered'
            ).get_data(as_text=True)
        collections_select = re.search(
            r'<select[^>]*id="searchOrder"[^>]*>', collections_page,
        ).group(0)
        self.assertIn('disabled', collections_select)
        self.assertIn(
            '<option value="all" selected>Any deck order</option>',
            collections_page,
        )
        self.assertNotIn(
            '<option value="ordered" selected>', collections_page,
        )

    def test_legacy_page_size_does_not_override_nine_per_section(self):
        mocked = search_results(pagination={
            'page': 1, 'per_page': 9, 'has_prev': False, 'has_next': True,
            'prev_page': None, 'next_page': 2,
        })
        with patch('services.search_public_content', return_value=mocked) as search:
            response = self.client.get('/search?q=plant&page_size=25')
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            'plant', limit=9, user_id=None,
            kind='all', order='all', sort='relevance', tag='',
            deck_page=1, quiz_page=1, collection_page=1,
        )
        page = response.get_data(as_text=True)
        self.assertNotIn('<input type="hidden" name="page_size"', page)
        self.assertNotIn('page_size=25', page)
        self.assertIn('page_size=9', page)

    def test_tag_alone_without_q_starts_search_and_forwards_filters(self):
        mocked = search_results()
        with patch('services.search_public_content', return_value=mocked) as search:
            response = self.client.get('/search?tag=%20Science%20')
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            '', limit=9, user_id=None,
            kind='all', order='all', sort='relevance', tag='Science',
            deck_page=1, quiz_page=1, collection_page=1,
        )
        page = response.get_data(as_text=True)
        self.assertIn('Showing results tagged <strong>Science</strong>', page)
        self.assertIn('Reset filters', page)
        self.assertNotIn('Explore by topic', page)

    def test_comma_tag_redirects_with_flash_and_preserves_other_search_params(self):
        with patch('services.search_public_content', return_value=search_results()) as search:
            response = self.client.get(
                '/search?q=plant&tag=Science,Biology&kind=decks&order=ordered'
                '&sort=rating_desc&page=2&page_size=25&notice=forged&level=success'
            )
        self.assertEqual(response.status_code, 302)
        search.assert_not_called()
        location = urlsplit(response.headers['Location'])
        self.assertEqual(location.path, '/search')
        params = parse_qs(location.query)
        self.assertNotIn('tag', params)
        self.assertEqual(params['q'], ['plant'])
        self.assertEqual(params['kind'], ['decks'])
        self.assertEqual(params['order'], ['ordered'])
        self.assertEqual(params['sort'], ['rating_desc'])
        self.assertEqual(params['page'], ['2'])
        self.assertEqual(params['page_size'], ['25'])
        self.assertEqual(params['level'], ['error'])
        self.assertIn('single tag', params['notice'][0])
        self.assertIn('Commas are not allowed', params['notice'][0])
        self.assertNotIn('forged', response.headers['Location'])

        with patch('services.search_public_content', return_value=search_results()) as search:
            followed = self.client.get(response.headers['Location'])
        self.assertEqual(followed.status_code, 200)
        search.assert_called_once_with(
            'plant', limit=9, user_id=None,
            kind='decks', order='ordered', sort='rating_desc', tag='',
            deck_page=2, quiz_page=2, collection_page=2,
        )

    def test_pagination_urls_preserve_query_and_filter_params(self):
        mocked = search_results(pagination={
            'page': 2, 'per_page': 9, 'has_prev': True, 'has_next': True,
            'prev_page': 1, 'next_page': 3,
        })
        with patch('services.search_public_content', return_value=mocked) as search:
            response = self.client.get(
                '/search?q=plant&kind=decks&order=ordered&sort=rating_desc'
                '&tag=Science&deck_page=2&quiz_page=2&collection_page=2'
            )
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with(
            'plant', limit=9, user_id=None,
            kind='decks', order='ordered', sort='rating_desc', tag='Science',
            deck_page=2, quiz_page=2, collection_page=2,
        )
        page = response.get_data(as_text=True)
        next_link = html.unescape(re.search(r'<a[^>]*rel="next"[^>]*>', page).group(0))
        for part in (
            'q=plant', 'kind=decks', 'order=ordered', 'sort=rating_desc',
            'tag=Science', 'deck_page=3', 'quiz_page=2', 'collection_page=2',
        ):
            self.assertIn(part, next_link)
        self.assertNotIn('page=3', next_link.replace('deck_page=3', ''))
        prev_link = html.unescape(re.search(r'<a[^>]*rel="prev"[^>]*>', page).group(0))
        self.assertIn('deck_page=1', prev_link)

    def test_deck_quiz_and_collection_cards_show_public_details_and_links(self):
        mocked = search_results(
            decks=[{
                'deck_id': 1, 'slug': 'plant-deck', 'owned_by': 1, 'is_owned': False,
                'description': 'Plant Deck', 'detailed_description': 'Leaf study deck.',
                'tags': 'biology', 'sortable': True, 'is_public': True,
                'card_count': 12, 'rating_count': 2, 'average_rating': 4.5,
                'is_favorite': False, 'score': 1.0, 'match_reasons': [],
            }],
            quizzes=[{
                'quiz_id': 2, 'slug': 'plant-quiz', 'owned_by': 1, 'is_owned': False,
                'title': 'Plant Quiz', 'description': 'Quiz description.',
                'tags': 'Science, Biology', 'is_public': True, 'question_count': 5,
                'rating_count': 3, 'average_rating': 4.2,
                'score': 1.0, 'match_reasons': [],
            }],
            collections=[{
                'collection_id': 3, 'slug': 'science-kit', 'title': 'Science Kit',
                'description': 'A curated collection.', 'tags': 'Science',
                'deck_count': 3, 'average_rating': 4.5, 'rating_count': 2,
            }],
        )
        with patch('services.search_public_content', return_value=mocked):
            response = self.client.get('/search?q=plant')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        # The public deck preview macro keeps rendering the deck card.
        self.assertIn('Plant Deck', page)
        self.assertIn('href="/decks/plant-deck"', page)
        # Quiz cards share the public preview layout with tags, ratings, and size.
        self.assertIn('Plant Quiz', page)
        self.assertIn('public-deck-preview-card', page)
        self.assertIn('public-deck-preview-tags', page)
        self.assertIn('>Tags:</span>', page)
        # The shared preview macro encodes the star as an HTML entity.
        self.assertIn('★', html.unescape(page))
        self.assertIn('4.2 / 5', page)
        self.assertIn('aria-label="Quiz rating"', page)
        self.assertIn('<strong>5</strong> questions', page)
        self.assertIn('Log in to bookmark this quiz', page)
        # Collection results link directly and show their own independent star rating.
        self.assertIn('Science Kit', page)
        self.assertIn('href="/collections/science-kit"', page)
        self.assertIn('<strong>3</strong> decks', page)
        self.assertIn(
            'class="public-deck-preview-rating" aria-label="Collection rating"',
            page,
        )
        self.assertIn('4.5 / 5', page)
        self.assertIn('(2)', page)
        self.assertNotIn('>Rating</span>', page)
        self.assertNotIn('>Collection rating (1–5 stars)<', page)
        self.assertNotIn('Average public deck rating', page)
        self.assertIn('href="/search?tag=Science"', page)
        self.assertIn('href="/search?tag=Biology"', page)
        self.assertNotIn('href="/search?q=Science"', page)
        self.assertNotIn('href="/search?q=Biology"', page)


if __name__ == '__main__':
    import unittest
    unittest.main()
