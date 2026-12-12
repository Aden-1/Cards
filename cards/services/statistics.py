"""Private practice counters and scores from existing game history."""
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..extensions import db
from ..models import CardMasteryProgress, MatchPairProgress, PracticeTotal, QuizResult

FLASH_MODES = {
    'speed': 'Speed round answers',
    'flip': 'Flashcard reveals',
    'reverse': 'Reverse reveals',
    'typed': 'Typed answers',
    'choice': 'Multiple choice',
    'truefalse': 'True or false',
}


def count_practice(user_id, mode, correct):
    # Increment in the caller's transaction so simultaneous attempts cannot overwrite one another.
    insert = sqlite_insert if db.engine.dialect.name == 'sqlite' else postgres_insert
    statement = insert(PracticeTotal).values(user_id=user_id, mode=mode, attempts=1, correct=int(correct))
    db.session.execute(statement.on_conflict_do_update(
        index_elements=['user_id', 'mode'],
        set_={'attempts': PracticeTotal.attempts + 1, 'correct': PracticeTotal.correct + int(correct)},
    ))


def game_statistics(user_id):
    # Use existing history for these modes so past practice is included.
    mastery = CardMasteryProgress
    reviews, understood = db.session.query(
        func.sum(mastery.reviewed_count), func.sum(mastery.understood_count),
    ).filter(mastery.user_id == user_id).one()
    match = MatchPairProgress
    hits, misses = db.session.query(
        func.sum(match.correct_count), func.sum(match.incorrect_count),
    ).filter(match.user_id == user_id).one()
    quizzes = db.session.query(
        QuizResult.source_type, func.sum(QuizResult.question_count), func.sum(QuizResult.score),
    ).filter(QuizResult.user_id == user_id).group_by(QuizResult.source_type)
    scores = {source: (questions, score) for source, questions, score in quizzes}
    totals = {row.mode: row for row in PracticeTotal.query.filter_by(user_id=user_id)}
    rows = []
    for key, label in {**FLASH_MODES, 'reorder': 'Reorder rounds', 'review': 'Due reviews', 'exam': 'Exam practice'}.items():
        row = totals.get(key)
        correct = row.correct if row else 0
        rows.append((label, row.attempts if row else 0, None if key in ('flip', 'reverse') else correct))
    rows.extend([
        ('Mastery (all ratings)', reviews or 0, understood or 0),
        ('Match pairs', (hits or 0) + (misses or 0), hits or 0),
        ('Deck quiz questions', *scores.get('deck', (0, 0))),
        ('Custom quiz questions', *scores.get('custom', (0, 0))),
    ])
    return rows
