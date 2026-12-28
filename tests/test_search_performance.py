"""Regression coverage for public search ranking, sort-key, and fallback SQL."""

from unittest.mock import patch

from sqlalchemy import event

from cards.services.core import (
    _collection_search_branch,
    _deck_search_branch,
    _quiz_search_branch,
)
from models import (
    Card,
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckFavorite,
    DeckRating,
    Quiz,
    QuizQuestion,
    QuizRating,
    User,
    db,
)
from services import search_public_content
from tests.support import CardsTestCase


class SearchPerformanceTests(CardsTestCase):
    def _user(self, username, active=True):
        user = User(
            username=username,
            password_hash='not-used',
            is_active=active,
        )
        db.session.add(user)
        db.session.flush()
        return user

    def _deck(self, owner, title, *, cards=0, ratings=(), public=True):
        deck = Deck(
            owned_by=owner.user_id,
            description=title,
            is_public=public,
        )
        db.session.add(deck)
        db.session.flush()
        for position in range(1, cards + 1):
            db.session.add(Card(
                deck_id=deck.deck_id,
                question=f'{title} card {position}',
                position=position,
            ))
        for voter, rating in ratings:
            db.session.add(DeckRating(
                user_id=voter.user_id,
                deck_id=deck.deck_id,
                rating=rating,
            ))
        return deck

    def _quiz(self, owner, title, *, questions=0, ratings=()):
        quiz = Quiz(
            owned_by=owner.user_id,
            title=title,
            is_public=True,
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
                user_id=voter.user_id,
                quiz_id=quiz.quiz_id,
                rating=rating,
            ))
        return quiz

    def _collection(self, owner, title, *, decks=(), ratings=()):
        collection = CuratedCollection(
            owned_by=owner.user_id,
            title=title,
            description=f'{title} description',
            is_public=True,
        )
        db.session.add(collection)
        db.session.flush()
        for position, deck in enumerate(decks, start=1):
            db.session.add(CuratedCollectionDeck(
                collection_id=collection.collection_id,
                deck_id=deck.deck_id,
                position=position,
            ))
        for voter, rating in ratings:
            db.session.add(CollectionRating(
                user_id=voter.user_id,
                collection_id=collection.collection_id,
                rating=rating,
            ))
        return collection

    def test_relevance_branches_rank_only_narrow_visible_matches(self):
        with self.app.app_context():
            owner = self._user('sql-relevance-owner')
            voter = self._user('sql-relevance-voter')
            uid = owner.user_id
            deck = self._deck(
                owner, 'Relevance SQL term deck', cards=1,
                ratings=[(voter, 5)],
            )
            db.session.add(DeckFavorite(user_id=uid, deck_id=deck.deck_id))
            self._quiz(
                owner, 'Relevance SQL term quiz', questions=1,
                ratings=[(voter, 4)],
            )
            self._collection(
                owner, 'Relevance SQL term collection', decks=(deck,),
                ratings=[(voter, 3)],
            )
            db.session.commit()
            dialect = db.engine.dialect
            branches = (
                _deck_search_branch('Relevance SQL term', uid, 'all', '', None),
                _quiz_search_branch('Relevance SQL term', 'all', '', None, uid),
                _collection_search_branch(
                    'Relevance SQL term', ['relevance', 'sql', 'term'], '',
                ),
            )
            branch_statements = [
                str(branch.compile(dialect=dialect)).lower()
                for branch in branches
            ]
            statements = []

            def record(_conn, _cursor, statement, *_args):
                statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                results = search_public_content(
                    'Relevance SQL term', user_id=uid,
                )
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

            self.assertEqual(len(statements), 1, statements)
            statement = statements[0].upper()
            self.assertIn('ROW_NUMBER() OVER', statement)
            self.assertIn('COUNT(*) OVER', statement)
            self.assertNotIn('GROUP BY', statement)
            self.assertEqual(
                len(results['decks']), 1,
            )
            self.assertEqual(results['decks'][0]['card_count'], 1)
            self.assertEqual(results['decks'][0]['rating_count'], 1)
            self.assertEqual(results['decks'][0]['average_rating'], 5.0)
            self.assertTrue(results['decks'][0]['is_favorite'])
            self.assertEqual(results['quizzes'][0]['question_count'], 1)
            self.assertEqual(results['quizzes'][0]['average_rating'], 4.0)
            self.assertEqual(results['collections'][0]['deck_count'], 1)
            self.assertEqual(results['collections'][0]['average_rating'], 3.0)

        for sql in branch_statements:
            self.assertNotIn('group by', sql)
            self.assertNotIn('card', sql)
            self.assertNotIn('question', sql)
            self.assertNotIn('rating', sql)
            self.assertNotIn('favorite', sql)

    def test_size_and_rating_sorts_group_sort_keys_before_paging(self):
        with self.app.app_context():
            owner = self._user('sql-sort-owner')
            voter = self._user('sql-sort-voter')
            uid = owner.user_id
            deck_one = self._deck(
                owner, 'SQL Sort Deck one', cards=1, ratings=[(voter, 5)],
            )
            deck_three = self._deck(
                owner, 'SQL Sort Deck three', cards=3,
                ratings=[(voter, 3)],
            )
            deck_two = self._deck(owner, 'SQL Sort Deck two', cards=2)
            hidden_deck = self._deck(
                owner, 'SQL Sort hidden deck', cards=4, public=False,
            )
            self._quiz(
                owner, 'SQL Sort Quiz two', questions=2, ratings=[(voter, 4)],
            )
            self._quiz(
                owner, 'SQL Sort Quiz one', questions=1, ratings=[(voter, 2)],
            )
            self._collection(
                owner, 'SQL Sort Collection one',
                decks=(deck_three, deck_two, hidden_deck),
                ratings=[(voter, 4)],
            )
            self._collection(
                owner, 'SQL Sort Collection two',
                decks=(deck_one,),
            )
            db.session.commit()
            dialect = db.engine.dialect
            for sort in ('size_desc', 'size_asc', 'rating_desc', 'rating_asc'):
                for branch in (
                    _deck_search_branch('SQL Sort', uid, 'all', '', None, sort),
                    _quiz_search_branch('SQL Sort', 'all', '', None, uid, sort),
                    _collection_search_branch(
                        'SQL Sort', ['sql', 'sort'], '', sort,
                    ),
                ):
                    sql = str(branch.compile(dialect=dialect)).upper()
                    self.assertIn('GROUP BY', sql)
                    self.assertNotIn('FAVORITE', sql)
            statements = []

            def record(_conn, _cursor, statement, *_args):
                statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                by_size = search_public_content('SQL Sort', sort='size_desc')
                by_rating = search_public_content('SQL Sort', sort='rating_desc')
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

            self.assertEqual(len(statements), 2, statements)
            for statement in statements:
                upper = statement.upper()
                self.assertIn('ROW_NUMBER() OVER', upper)
                self.assertIn('COUNT(*) OVER', upper)
                self.assertIn('GROUP BY', upper)
            self.assertEqual(
                [item['description'] for item in by_size['decks']],
                ['SQL Sort Deck three', 'SQL Sort Deck two', 'SQL Sort Deck one'],
            )
            self.assertEqual(
                [item['title'] for item in by_size['quizzes']],
                ['SQL Sort Quiz two', 'SQL Sort Quiz one'],
            )
            self.assertEqual(
                [item['title'] for item in by_size['collections']],
                ['SQL Sort Collection one', 'SQL Sort Collection two'],
            )
            self.assertEqual(by_size['totals'], {
                'decks': 3, 'quizzes': 2, 'collections': 2,
            })
            size_decks = {
                item['description']: item for item in by_size['decks']
            }
            self.assertEqual(size_decks['SQL Sort Deck three']['card_count'], 3)
            self.assertEqual(size_decks['SQL Sort Deck three']['rating_count'], 1)
            self.assertEqual(size_decks['SQL Sort Deck three']['average_rating'], 3.0)
            self.assertEqual(
                by_size['collections'][0]['deck_count'], 2,
            )
            self.assertEqual(
                [item['description'] for item in by_rating['decks']],
                ['SQL Sort Deck one', 'SQL Sort Deck three', 'SQL Sort Deck two'],
            )
            self.assertEqual(
                [item['title'] for item in by_rating['collections']],
                ['SQL Sort Collection one', 'SQL Sort Collection two'],
            )
            self.assertEqual(by_rating['decks'][2]['rating_count'], 0)
            self.assertEqual(by_rating['decks'][2]['average_rating'], 0.0)
            self.assertEqual(by_rating['collections'][1]['rating_count'], 0)

    def test_kind_filtered_search_does_not_query_unselected_kinds(self):
        with self.app.app_context():
            owner = self._user('sql-kind-owner')
            self._deck(owner, 'Kind Filter Perf deck')
            db.session.commit()
            statements = []

            def record(_conn, _cursor, statement, *_args):
                statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                results = search_public_content('Kind Filter Perf', kind='decks')
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

            self.assertEqual(len(statements), 1, statements)
            sql = statements[0].lower()
            self.assertIn('row_number() over', sql)
            self.assertIn('count(*) over', sql)
            self.assertNotIn('quiz', sql)
            self.assertNotIn('curated_collection', sql)
            self.assertNotIn('collection_rating', sql)
            self.assertEqual(len(results['decks']), 1)
            self.assertEqual(results['quizzes'], [])
            self.assertEqual(results['collections'], [])

    def test_fallback_search_ranks_and_totals_in_one_statement(self):
        with self.app.app_context():
            owner = self._user('sql-fallback-owner')
            uid = owner.user_id
            self._deck(owner, 'Fallback SQL Perf')
            self._deck(owner, 'Fallback SQL Perf private', public=False)
            db.session.commit()
            statements = []

            def record(_conn, _cursor, statement, *_args):
                if statement.lstrip().upper().startswith(('SELECT', 'WITH')):
                    statements.append(statement)

            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                with patch(
                    'cards.services.core._search_ranking_cte',
                    side_effect=RuntimeError('fts unavailable'),
                ):
                    results = search_public_content('Fallback SQL Perf')
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)

            self.assertEqual(len(statements), 1, statements)
            statement = statements[0].upper()
            self.assertIn('ROW_NUMBER() OVER', statement)
            self.assertIn('COUNT(*) OVER', statement)
            self.assertEqual(results['totals'], {
                'decks': 1, 'quizzes': 0, 'collections': 0,
            })
            self.assertEqual(
                [item['description'] for item in results['decks']],
                ['Fallback SQL Perf'],
            )
            self.assertEqual(results['decks'][0]['owned_by'], uid)
