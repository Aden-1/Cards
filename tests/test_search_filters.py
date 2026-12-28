"""Regression coverage for public search filtering, sorting and collections."""

from models import (
    Card,
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckRating,
    Quiz,
    QuizQuestion,
    QuizRating,
    User,
    db,
)
from services import search_public_content
from tests.support import CardsTestCase


class SearchFilterTests(CardsTestCase):
    def _user(self, username, active=True):
        user = User(
            username=username,
            password_hash='not-used',
            is_active=active,
        )
        db.session.add(user)
        db.session.flush()
        return user

    def _deck(self, owner, title, *, public=True, suspended=False, sortable=False,
              tags=None, cards=0, ratings=()):
        deck = Deck(
            owned_by=owner.user_id,
            description=title,
            is_public=public,
            is_suspended=suspended,
            sortable=sortable,
            tags=tags,
        )
        db.session.add(deck)
        db.session.flush()
        for position in range(1, cards + 1):
            db.session.add(Card(
                deck_id=deck.deck_id,
                question=f'{title} question {position}',
                position=position,
            ))
        for voter, rating in ratings:
            db.session.add(DeckRating(
                user_id=voter.user_id, deck_id=deck.deck_id, rating=rating,
            ))
        return deck

    def _quiz(self, owner, title, *, public=True, suspended=False, tags=None,
              questions=0, ratings=()):
        quiz = Quiz(
            owned_by=owner.user_id,
            title=title,
            is_public=public,
            is_suspended=suspended,
            tags=tags,
        )
        db.session.add(quiz)
        db.session.flush()
        for index in range(1, questions + 1):
            db.session.add(QuizQuestion(
                quiz_id=quiz.quiz_id,
                question=f'{title} question {index}',
                type='static',
                answer_mode='choice',
            ))
        for voter, rating in ratings:
            db.session.add(QuizRating(
                user_id=voter.user_id, quiz_id=quiz.quiz_id, rating=rating,
            ))
        return quiz

    def _collection(self, owner, title, decks=(), *, public=True, tags=None):
        collection = CuratedCollection(
            owned_by=owner.user_id,
            title=title,
            description=f'{title} description',
            is_public=public,
            tags=tags,
        )
        db.session.add(collection)
        db.session.flush()
        for position, deck in enumerate(decks, start=1):
            db.session.add(CuratedCollectionDeck(
                collection_id=collection.collection_id,
                deck_id=deck.deck_id,
                position=position,
            ))
        return collection

    def _db_add_collection_ratings(self, entries):
        for voter, collection, rating in entries:
            db.session.add(CollectionRating(
                user_id=voter.user_id,
                collection_id=collection.collection_id,
                rating=rating,
            ))

    def test_sort_filters_before_shared_pagination_with_stable_ties(self):
        with self.app.app_context():
            owner = self._user('sort-owner')
            decks = [
                self._deck(owner, f'Page sort deck {index}', cards=cards)
                for index, cards in enumerate((5, 4, 4, 3, 2, 1))
            ]
            db.session.commit()
            expected_ids = [
                deck.deck_id for deck, count in sorted(
                    zip(decks, (5, 4, 4, 3, 2, 1)),
                    key=lambda pair: (-pair[1], pair[0].deck_id),
                )
            ]

            collected = []
            for page, expected_slice in enumerate((2, 2, 2), start=1):
                result = search_public_content(
                    'Page sort', limit=2, page=page, kind='decks',
                    sort='size_desc',
                )
                self.assertEqual(result['quizzes'], [])
                self.assertEqual(result['collections'], [])
                ids = [item['deck_id'] for item in result['decks']]
                self.assertEqual(ids, expected_ids[(page - 1) * 2:page * 2])
                self.assertEqual(result['pagination']['page'], page)
                self.assertEqual(result['pagination']['per_page'], 2)
                self.assertEqual(result['pagination']['total'], 6)
                self.assertEqual(result['pagination']['has_prev'], page > 1)
                self.assertEqual(result['pagination']['has_next'], page < 3)
                self.assertEqual(
                    result['pagination']['prev_page'], page - 1 if page > 1 else None,
                )
                self.assertEqual(
                    result['pagination']['next_page'], page + 1 if page < 3 else None,
                )
                collected.extend(ids)
            self.assertEqual(collected, expected_ids)

    def test_visibility_and_collection_rating_aggregates(self):
        with self.app.app_context():
            owner = self._user('visible-owner')
            inactive_owner = self._user('visible-inactive', active=False)
            voters = [self._user(f'visible-voter-{index}') for index in range(3)]

            rated_five = self._deck(
                owner, 'Visible rating deck five', cards=1, tags='visibleterm',
                ratings=[(voters[0], 5)],
            )
            rated_three = self._deck(
                owner, 'Visible rating deck three', cards=2, tags='visibleterm',
                ratings=[(voters[0], 3), (voters[1], 3)],
            )
            unrated = self._deck(
                owner, 'Visible unrated deck', cards=3, tags='visibleterm',
            )
            private_deck = self._deck(
                owner, 'visibleterm private deck', public=False,
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            suspended_deck = self._deck(
                owner, 'visibleterm suspended deck', suspended=True,
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            inactive_deck = self._deck(
                inactive_owner, 'visibleterm inactive deck',
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            public_quiz = self._quiz(
                owner, 'Visible rating quiz', tags='visibleterm',
                ratings=[(voters[0], 4), (voters[1], 2)],
            )
            self._quiz(
                owner, 'visibleterm suspended quiz', suspended=True,
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            self._quiz(
                owner, 'visibleterm private quiz', public=False,
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            self._quiz(
                inactive_owner, 'visibleterm inactive quiz',
                tags='visibleterm', ratings=[(voters[0], 5)],
            )
            public_collection = self._collection(
                owner, 'Visible curated collection',
                decks=(rated_five, rated_three, unrated, private_deck,
                       suspended_deck, inactive_deck),
                tags='visibleterm',
            )
            private_collection = self._collection(
                owner, 'visibleterm private collection',
                decks=(rated_five,), public=False, tags='visibleterm',
            )
            inactive_collection = self._collection(
                inactive_owner, 'visibleterm inactive collection',
                decks=(rated_five,), tags='visibleterm',
            )
            self._db_add_collection_ratings([
                (voters[0], public_collection, 5),
                (voters[1], public_collection, 4),
                (voters[0], private_collection, 1),
                (voters[1], inactive_collection, 1),
            ])
            db.session.commit()

            result = search_public_content('visibleterm')

            self.assertEqual(result['totals'], {'decks': 3, 'quizzes': 1, 'collections': 1})
            self.assertEqual(
                {item['deck_id'] for item in result['decks']},
                {rated_five.deck_id, rated_three.deck_id, unrated.deck_id},
            )
            previews = {item['deck_id']: item for item in result['decks']}
            self.assertEqual(
                (previews[rated_five.deck_id]['average_rating'],
                 previews[rated_five.deck_id]['rating_count']),
                (5.0, 1),
            )
            self.assertEqual(
                (previews[rated_three.deck_id]['average_rating'],
                 previews[rated_three.deck_id]['rating_count']),
                (3.0, 2),
            )
            self.assertEqual(
                (previews[unrated.deck_id]['average_rating'],
                 previews[unrated.deck_id]['rating_count']),
                (0.0, 0),
            )

            self.assertEqual(
                [item['quiz_id'] for item in result['quizzes']], [public_quiz.quiz_id],
            )
            quiz = result['quizzes'][0]
            self.assertEqual((quiz['average_rating'], quiz['rating_count']), (3.0, 2))

            self.assertEqual(
                [item['collection_id'] for item in result['collections']],
                [public_collection.collection_id],
            )
            collection = result['collections'][0]
            self.assertEqual(
                set(collection),
                {'collection_id', 'slug', 'title', 'description', 'tags',
                 'deck_count', 'average_rating', 'rating_count'},
            )
            self.assertEqual(collection['deck_count'], 3)
            # Use only independent CollectionRating rows: (5 + 4) / 2.
            self.assertEqual(collection['average_rating'], 4.5)
            self.assertEqual(collection['rating_count'], 2)
            self.assertNotIn('Visible private', collection['title'])
            self.assertNotIn('Visible inactive', collection['title'])

    def test_exact_trimmed_case_insensitive_tags_and_tag_only_search(self):
        with self.app.app_context():
            owner = self._user('tag-owner')
            inactive_owner = self._user('tag-inactive', active=False)
            exact_deck = self._deck(
                owner, 'tagterm exact deck', tags='Science, Math',
            )
            partial_deck = self._deck(
                owner, 'tagterm partial deck', tags='Science Fiction, Math',
            )
            other_word_deck = self._deck(
                owner, 'tagterm other deck', tags='Mathematics',
            )
            self._deck(owner, 'tagterm private deck', public=False, tags='Science')
            self._deck(inactive_owner, 'tagterm inactive deck', tags='Science')
            exact_quiz = self._quiz(
                owner, 'tagterm exact quiz', tags=' math , SCIENCE ',
            )
            self._quiz(owner, 'tagterm suspended quiz', suspended=True, tags='Science')
            exact_collection = self._collection(
                owner, 'tagterm exact collection',
                decks=(exact_deck,), tags='Science, Math',
            )
            db.session.commit()

            tag_only = search_public_content('', tag='  sCiEnCe ')
            self.assertEqual(
                [item['deck_id'] for item in tag_only['decks']], [exact_deck.deck_id],
            )
            self.assertEqual(
                [item['quiz_id'] for item in tag_only['quizzes']], [exact_quiz.quiz_id],
            )
            self.assertEqual(
                [item['collection_id'] for item in tag_only['collections']],
                [exact_collection.collection_id],
            )
            self.assertEqual(tag_only['query_tokens'], [])
            self.assertFalse(tag_only['pagination']['has_next'])

            combined = search_public_content('tagterm', tag='math')
            self.assertEqual(
                {item['deck_id'] for item in combined['decks']},
                {exact_deck.deck_id, partial_deck.deck_id},
            )
            self.assertNotIn(
                other_word_deck.deck_id,
                {item['deck_id'] for item in combined['decks']},
            )
            self.assertEqual(
                [item['quiz_id'] for item in combined['quizzes']], [exact_quiz.quiz_id],
            )
            self.assertEqual(
                [item['collection_id'] for item in combined['collections']],
                [exact_collection.collection_id],
            )

    def test_tag_filter_preserves_internal_spaces_trims_tokens_and_escapes_wildcards(self):
        with self.app.app_context():
            owner = self._user('tag-exact-owner')
            spaced_deck = self._deck(
                owner, 'tag exact spaced',
                tags='  Data Science \t,\n 100% , a_b , path\\name ',
            )
            compact_deck = self._deck(
                owner, 'tag exact compact',
                tags='datascience, 100 percent, ab, x',
            )
            db.session.commit()

            spaced = search_public_content('', kind='decks', tag='data science')
            self.assertEqual(
                [item['deck_id'] for item in spaced['decks']], [spaced_deck.deck_id],
            )
            compact = search_public_content('', kind='decks', tag='datascience')
            self.assertEqual(
                [item['deck_id'] for item in compact['decks']], [compact_deck.deck_id],
            )
            for literal in ('100%', 'a_b', 'path\\name'):
                result = search_public_content('', kind='decks', tag=literal)
                self.assertEqual(
                    [item['deck_id'] for item in result['decks']],
                    [spaced_deck.deck_id],
                    literal,
                )
            for literal in ('%', '_'):
                result = search_public_content('', kind='decks', tag=literal)
                self.assertEqual(result['decks'], [], literal)

            with self.assertRaises(ValueError):
                search_public_content('', tag='Data Science, Math')

    def test_kind_and_order_filters_restrict_returned_types(self):
        with self.app.app_context():
            owner = self._user('filter-owner')
            ordered_deck = self._deck(owner, 'Filter token ordered deck', sortable=True)
            unordered_deck = self._deck(owner, 'Filter token unordered deck')
            quiz = self._quiz(owner, 'Filter token quiz')
            collection = self._collection(
                owner, 'Filter token collection', decks=(ordered_deck,),
            )
            db.session.commit()

            decks_only = search_public_content('Filter token', kind='decks')
            self.assertEqual(
                {item['deck_id'] for item in decks_only['decks']},
                {ordered_deck.deck_id, unordered_deck.deck_id},
            )
            self.assertEqual(decks_only['quizzes'], [])
            self.assertEqual(decks_only['collections'], [])

            quizzes_only = search_public_content('Filter token', kind='quizzes')
            self.assertEqual(quizzes_only['decks'], [])
            self.assertEqual([item['quiz_id'] for item in quizzes_only['quizzes']], [quiz.quiz_id])
            self.assertEqual(quizzes_only['collections'], [])

            collections_only = search_public_content('Filter token', kind='collections')
            self.assertEqual(collections_only['decks'], [])
            self.assertEqual(collections_only['quizzes'], [])
            self.assertEqual(
                [item['collection_id'] for item in collections_only['collections']],
                [collection.collection_id],
            )

            ordered = search_public_content('Filter token', order='ordered')
            self.assertEqual(
                [item['deck_id'] for item in ordered['decks']], [ordered_deck.deck_id],
            )
            self.assertEqual(ordered['quizzes'], [])
            self.assertEqual(ordered['collections'], [])

            unordered = search_public_content('Filter token', order='unordered')
            self.assertEqual(
                [item['deck_id'] for item in unordered['decks']], [unordered_deck.deck_id],
            )
            self.assertEqual(unordered['quizzes'], [])
            self.assertEqual(unordered['collections'], [])

    def test_rating_sort_keeps_unrated_last_across_pages_and_quiz_ratings(self):
        with self.app.app_context():
            owner = self._user('rating-owner')
            voter = self._user('rating-voter')
            high = self._deck(
                owner, 'Rating token high', ratings=[(voter, 5)],
            )
            low = self._deck(
                owner, 'Rating token low', ratings=[(voter, 2)],
            )
            unrated = self._deck(owner, 'Rating token unrated')
            rated_quiz = self._quiz(
                owner, 'Rating token rated quiz', ratings=[(voter, 4)],
            )
            unrated_quiz = self._quiz(owner, 'Rating token unrated quiz')
            db.session.commit()

            first = search_public_content(
                'Rating token', kind='decks', sort='rating_asc', limit=1, page=1,
            )
            second = search_public_content(
                'Rating token', kind='decks', sort='rating_asc', limit=1, page=2,
            )
            third = search_public_content(
                'Rating token', kind='decks', sort='rating_asc', limit=1, page=3,
            )
            self.assertEqual([item['deck_id'] for item in first['decks']], [low.deck_id])
            self.assertEqual([item['deck_id'] for item in second['decks']], [high.deck_id])
            self.assertEqual([item['deck_id'] for item in third['decks']], [unrated.deck_id])
            self.assertTrue(first['pagination']['has_next'])
            self.assertTrue(second['pagination']['has_next'])
            self.assertFalse(third['pagination']['has_next'])

            quizzes = search_public_content('Rating token', kind='quizzes')
            by_id = {item['quiz_id']: item for item in quizzes['quizzes']}
            self.assertEqual(
                (by_id[rated_quiz.quiz_id]['average_rating'],
                 by_id[rated_quiz.quiz_id]['rating_count']),
                (4.0, 1),
            )
            self.assertEqual(
                (by_id[unrated_quiz.quiz_id]['average_rating'],
                 by_id[unrated_quiz.quiz_id]['rating_count']),
                (0.0, 0),
            )

    def test_collection_ratings_sort_and_filter_independently(self):
        with self.app.app_context():
            owner = self._user('collection-rating-owner')
            inactive_owner = self._user('collection-rating-inactive', active=False)
            voters = [self._user(f'collection-rating-voter-{i}') for i in range(3)]
            # Deck stars must never feed a collection's rating summary.
            deck = self._deck(
                owner, 'Collection rating deck', tags='shared',
                ratings=[(voters[0], 5), (voters[1], 5)],
            )
            low = self._collection(
                owner, 'Collection rating low', decks=(deck,), tags='shared',
            )
            high = self._collection(
                owner, 'Collection rating high', decks=(deck,), tags='shared',
            )
            unrated = self._collection(
                owner, 'Collection rating unrated', decks=(deck,), tags='other',
            )
            hidden_private = self._collection(
                owner, 'Collection rating private', decks=(deck,),
                public=False, tags='shared',
            )
            hidden_inactive = self._collection(
                inactive_owner, 'Collection rating inactive', decks=(deck,),
                tags='shared',
            )
            self._db_add_collection_ratings([
                (voters[0], low, 2),
                (voters[0], high, 4),
                (voters[1], high, 5),
                (voters[0], hidden_private, 1),
                (voters[1], hidden_inactive, 1),
            ])
            db.session.commit()

            sorted_result = search_public_content(
                '', kind='collections', sort='rating_desc',
            )
            self.assertEqual(
                [item['collection_id'] for item in sorted_result['collections']],
                [high.collection_id, low.collection_id, unrated.collection_id],
            )
            by_id = {
                item['collection_id']: item for item in sorted_result['collections']
            }
            self.assertEqual(
                (by_id[high.collection_id]['average_rating'],
                 by_id[high.collection_id]['rating_count']),
                (4.5, 2),
            )
            self.assertEqual(
                (by_id[low.collection_id]['average_rating'],
                 by_id[low.collection_id]['rating_count']),
                (2.0, 1),
            )
            self.assertEqual(
                (by_id[unrated.collection_id]['average_rating'],
                 by_id[unrated.collection_id]['rating_count']),
                (0.0, 0),
            )
            for item in sorted_result['collections']:
                self.assertEqual(item['deck_count'], 1)

            # Filter-only tag search stays exact and hides private collections.
            filtered = search_public_content(
                '', kind='collections', tag=' shared ',
            )
            self.assertEqual(
                [item['collection_id'] for item in filtered['collections']],
                [low.collection_id, high.collection_id],
            )
            self.assertNotIn(hidden_private.collection_id, by_id)
            self.assertNotIn(hidden_inactive.collection_id, by_id)

    def test_filter_only_search_without_query_or_tag(self):
        with self.app.app_context():
            owner = self._user('filter-only-owner')
            ordered = self._deck(owner, 'Filter only ordered', sortable=True, cards=1)
            unordered = self._deck(owner, 'Filter only unordered', cards=2)
            quiz = self._quiz(owner, 'Filter only quiz', questions=1)
            collection = self._collection(
                owner, 'Filter only collection', decks=(ordered,),
            )
            db.session.commit()

            by_kind = search_public_content('', kind='decks')
            self.assertEqual(
                [item['deck_id'] for item in by_kind['decks']],
                [ordered.deck_id, unordered.deck_id],
            )
            self.assertEqual(by_kind['quizzes'], [])
            self.assertEqual(by_kind['collections'], [])

            ordered_only = search_public_content('', order='ordered')
            self.assertEqual(
                [item['deck_id'] for item in ordered_only['decks']],
                [ordered.deck_id],
            )
            self.assertEqual(ordered_only['quizzes'], [])
            self.assertEqual(ordered_only['collections'], [])

            collections_only = search_public_content(
                '', kind='collections', sort='size_desc',
            )
            self.assertEqual(
                [item['collection_id'] for item in collections_only['collections']],
                [collection.collection_id],
            )
            quizzes_only = search_public_content('', kind='quizzes')
            self.assertEqual(
                [item['quiz_id'] for item in quizzes_only['quizzes']], [quiz.quiz_id],
            )

            conflicting = search_public_content('', kind='quizzes', order='unordered')
            self.assertEqual(
                (conflicting['decks'], conflicting['quizzes'], conflicting['collections']),
                ([], [], []),
            )

            # With no query or filter at all, keep returning an empty search.
            empty = search_public_content('')
            self.assertEqual(
                (empty['decks'], empty['quizzes'], empty['collections']),
                ([], [], []),
            )


if __name__ == '__main__':
    import unittest

    unittest.main()
