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
    # Keep the user predicate in every branch. Separate aggregates avoid
    # multiplying counts when a learner has history in several games.
    mastery = CardMasteryProgress
    match = MatchPairProgress
    progress = db.select(
        db.literal('mastery').label('mode'), func.sum(mastery.reviewed_count),
        func.sum(mastery.understood_count),
    ).where(mastery.user_id == user_id)
    pairs = db.select(
        db.literal('pairs'), func.sum(match.correct_count + match.incorrect_count),
        func.sum(match.correct_count),
    ).where(match.user_id == user_id)
    quizzes = db.select(
        QuizResult.source_type, func.sum(QuizResult.question_count), func.sum(QuizResult.score),
    ).where(QuizResult.user_id == user_id).group_by(QuizResult.source_type)
    practice = db.select(
        PracticeTotal.mode, PracticeTotal.attempts, PracticeTotal.correct,
    ).where(PracticeTotal.user_id == user_id)
    scores = {
        mode: (attempts or 0, correct or 0)
        for mode, attempts, correct in db.session.execute(progress.union_all(pairs, quizzes, practice))
    }
    rows = []
    for key, label in {**FLASH_MODES, 'reorder': 'Reorder rounds', 'review': 'Due reviews', 'exam': 'Exam practice'}.items():
        attempts, correct = scores.get(key, (0, 0))
        rows.append((label, attempts, None if key in ('flip', 'reverse') else correct))
    rows.extend([
        ('Mastery (all ratings)', *scores['mastery']),
        ('Match pairs', *scores['pairs']),
        ('Deck quiz questions', *scores.get('deck', (0, 0))),
        ('Custom quiz questions', *scores.get('custom', (0, 0))),
    ])
    return rows
