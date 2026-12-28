import base64
import csv
import hashlib
import hmac
import io
import json
import random
import re
import secrets
import smtplib
import ssl
import sys
from threading import Lock
from types import SimpleNamespace
import time
import unicodedata
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import click
from flask import current_app
from flask.cli import with_appcontext
from itsdangerous import BadSignature, BadTimeSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import and_, case, distinct, func, insert, or_, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.security import check_password_hash, generate_password_hash
from cryptography.fernet import Fernet, InvalidToken

from ..performance import current_sample
from ..database import public_rows
from ..urls import reserve_slug
from ..identity import canonical_email, canonical_username, display_username, recovery_email_digest
from ..csv_safety import spreadsheet_safe_cell
from .authorization import audit_event, current_deck_read_filter, current_readable_deck
from ..models import (
    Card,
    CardAnswer,
    CardMasteryProgress,
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckCollaborator,
    DeckFavorite,
    DeckRating,
    DeckShareLink,
    DeckTag,
    MatchPairProgress,
    Quiz,
    QuizAttempt,
    QuizCollaborator,
    QuizFavorite,
    QuizRating,
    QuizOption,
    QuizQuestion,
    QuizResult,
    QuizShareLink,
    User,
    db,
)
from ..search_index import install_search_schema

# Service modules contain request-independent domain operations. They use
# current_app only for configuration and logging, so multiple factories can
# coexist in one process without sharing mutable application state.
DEFAULT_PAGE_SIZE = 10
SEARCH_SECTION_PAGE_SIZE = 9
MAX_PAGE_SIZE = 50
MAX_SEARCH_PAGE = 100000
DUE_REVIEW_DECK_PAGE_SIZE = 20


def _legacy_override(name, implementation):
    """Honor old module-level monkeypatches without importing the WSGI app."""
    compatibility_module = sys.modules.get('app')
    override = getattr(compatibility_module, '__dict__', {}).get(name)
    return override if override is not None and override is not implementation else implementation

MAX_DECK_DESCRIPTION_LENGTH = 255
MAX_DECK_DETAILED_DESCRIPTION_LENGTH = 5000
MAX_DECK_TAGS_LENGTH = 255
MAX_QUIZ_TITLE_LENGTH = 255
MAX_QUIZ_DESCRIPTION_LENGTH = 5000
MAX_QUIZ_TAGS_LENGTH = 255
MAX_CARD_QUESTION_LENGTH = 5000
MAX_CARD_ANSWER_LENGTH = 2000
MAX_IMPORT_CARD_COUNT = 500
MAX_IMPORT_ANSWERS_PER_CARD = 10
MAX_QUIZ_OPTIONS_PER_QUESTION = 5
MAX_QUIZ_POOL_LENGTH = 80
MAX_QUIZ_EXPLANATION_LENGTH = 5000
# Timed quizzes accept whole minutes between 1 and 120 minutes.
QUIZ_TIME_LIMIT_MIN_SECONDS = 60
QUIZ_TIME_LIMIT_MAX_SECONDS = 7200
QUIZ_TIME_LIMIT_STEP_SECONDS = 60
# Keep timed attempts briefly after their deadline so the final save or timeout score can commit.
QUIZ_ATTEMPT_DEADLINE_GRACE_SECONDS = 300
MAX_IMPORT_RAW_TEXT_BYTES = 2 * 1024 * 1024
MAX_COLLECTION_DECKS = 100
MAX_BULK_CARD_ACTION = 100
ORDER_MUTATION_RETRIES = 3


def is_valid_quiz_time_limit(seconds):
    """Return whether a timed quiz length is an allowed whole-minute value."""
    return (
        isinstance(seconds, int)
        and QUIZ_TIME_LIMIT_MIN_SECONDS <= seconds <= QUIZ_TIME_LIMIT_MAX_SECONDS
        and seconds % QUIZ_TIME_LIMIT_STEP_SECONDS == 0
    )


def _commit_domain_error(message):
    """Commit one service transaction and turn races into safe domain errors."""
    try:
        db.session.commit()
    except (IntegrityError, OperationalError) as exc:
        db.session.rollback()
        raise ValueError(message) from exc


def _locked_deck(deck_id):
    """Lock the deck on PostgreSQL. SQLite ignores SELECT FOR UPDATE."""
    return Deck.query.filter(Deck.deck_id == deck_id).with_for_update().first()


def _renumber_deck_cards(deck_id):
    """Restore dense 1-based positions without violating the unique index."""
    cards = Card.query.filter_by(deck_id=deck_id).order_by(Card.position, Card.card_id).all()
    if not cards:
        return
    temporary_base = max([card.position for card in cards] + [len(cards)]) + len(cards) + 1
    for offset, card in enumerate(cards):
        card.position = temporary_base + offset
    db.session.flush()
    for position, card in enumerate(cards, start=1):
        card.position = position
    db.session.flush()


def _swap_positions(first_card, second_card):
    first_position = first_card.position
    second_position = second_card.position
    deck_max_position = db.session.query(func.max(Card.position)).filter(
        Card.deck_id == first_card.deck_id
    ).scalar() or 0
    temporary_position = deck_max_position + 1
    first_card.position = temporary_position
    db.session.flush()
    second_card.position = first_position
    db.session.flush()
    first_card.position = second_position
    db.session.flush()


# Text validation helpers.
def normalize_password_reset_email(email):
    return canonical_email(email) or ''


def password_reset_target_digest(email):
    """Return a non-reversible, deployment-keyed recovery lookup value."""
    return recovery_email_digest(email) or ''


def _clean_text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _validate_text_length(label, value, max_length, required=False):
    value = _clean_text(value)
    if required and not value:
        raise ValueError(f'{label} is required.')
    if value and len(value) > max_length:
        raise ValueError(f'{label} must be {max_length} characters or fewer.')
    return value


def _validate_deck_metadata(description, detailed_description=None, tags=None):
    return (
        _validate_text_length('Deck name', description, MAX_DECK_DESCRIPTION_LENGTH, required=True),
        _validate_text_length('Detailed description', detailed_description, MAX_DECK_DETAILED_DESCRIPTION_LENGTH),
        _validate_text_length('Tags', tags, MAX_DECK_TAGS_LENGTH),
    )


def _validate_quiz_metadata(title, description=None, tags=None):
    return (
        _validate_text_length('Quiz title', title, MAX_QUIZ_TITLE_LENGTH, required=True),
        _validate_text_length('Quiz description', description, MAX_QUIZ_DESCRIPTION_LENGTH),
        _validate_text_length('Quiz tags', tags, MAX_QUIZ_TAGS_LENGTH),
    )


def _validate_collection_metadata(title, description=None, tags=None):
    return (
        _validate_text_length('Collection title', title, 120, required=True),
        _validate_text_length('Collection description', description, 500),
        _validate_text_length('Tags', tags, MAX_DECK_TAGS_LENGTH),
    )


def create_curated_collection(user_id, title, description=None, is_public=False, tags=None):
    title, description, tags = _validate_collection_metadata(title, description, tags)
    collection = CuratedCollection(
        owned_by=user_id,
        title=title, tags=tags or None,
        description=description or None,
        is_public=bool(is_public),
    )
    db.session.add(collection)
    db.session.commit()
    return collection


def edit_curated_collection(collection_id, user_id, title, description=None, is_public=False, tags=None):
    collection = CuratedCollection.query.filter_by(
        collection_id=collection_id, owned_by=user_id,
    ).first()
    if not collection:
        return None
    title, description, tags = _validate_collection_metadata(title, description, tags)
    collection.title = title
    collection.tags = tags or None
    collection.description = description or None
    collection.is_public = bool(is_public)
    db.session.commit()
    return collection


def delete_curated_collection(collection_id, user_id):
    collection = CuratedCollection.query.filter_by(
        collection_id=collection_id, owned_by=user_id,
    ).first()
    if not collection:
        return False
    db.session.delete(collection)
    db.session.commit()
    return True


def add_deck_to_collection(collection_id, deck_id, user_id):
    collection = CuratedCollection.query.filter_by(
        collection_id=collection_id, owned_by=user_id,
    ).first()
    deck = db.session.get(Deck, deck_id)
    if not collection:
        raise ValueError('Collection not found.')
    if not deck or (deck.owned_by != user_id and not deck.is_public):
        raise ValueError('Choose an accessible deck.')
    existing = db.session.get(CuratedCollectionDeck, (collection_id, deck_id))
    if existing:
        return existing
    entry_count = CuratedCollectionDeck.query.filter_by(
        collection_id=collection_id,
    ).count()
    if entry_count >= MAX_COLLECTION_DECKS:
        raise ValueError(f'Collections may contain at most {MAX_COLLECTION_DECKS} decks.')
    entry = CuratedCollectionDeck(
        collection_id=collection_id, deck_id=deck_id, position=entry_count + 1,
    )
    db.session.add(entry)
    db.session.commit()
    return entry


def _renumber_collection_entries(collection_id):
    entries = CuratedCollectionDeck.query.filter_by(
        collection_id=collection_id,
    ).order_by(
        CuratedCollectionDeck.position.asc(), CuratedCollectionDeck.deck_id.asc(),
    ).all()
    for position, entry in enumerate(entries, 1):
        entry.position = position
    return entries


def remove_deck_from_collection(collection_id, deck_id, user_id):
    collection = CuratedCollection.query.filter_by(
        collection_id=collection_id, owned_by=user_id,
    ).first()
    if not collection:
        return False
    entry = db.session.get(CuratedCollectionDeck, (collection_id, deck_id))
    if not entry:
        return False
    db.session.delete(entry)
    db.session.flush()
    _renumber_collection_entries(collection_id)
    db.session.commit()
    return True


def move_collection_deck(collection_id, deck_id, user_id, direction):
    if direction not in ('up', 'down'):
        raise ValueError('Direction must be up or down.')
    collection = CuratedCollection.query.filter_by(
        collection_id=collection_id, owned_by=user_id,
    ).first()
    if not collection:
        raise ValueError('Collection not found.')
    entries = _renumber_collection_entries(collection_id)
    current_index = next(
        (index for index, entry in enumerate(entries) if entry.deck_id == deck_id),
        None,
    )
    if current_index is None:
        raise ValueError('Deck is not in this collection.')
    target_index = current_index - 1 if direction == 'up' else current_index + 1
    if not 0 <= target_index < len(entries):
        db.session.commit()
        return False
    current = entries[current_index]
    target = entries[target_index]
    current.position, target.position = target.position, current.position
    db.session.commit()
    return True


def _validate_card_payload(question, answers):
    question = _validate_text_length('Question', question, MAX_CARD_QUESTION_LENGTH, required=True)
    normalized_answers = _normalize_answers(answers)
    if not normalized_answers:
        raise ValueError('At least one answer is required.')
    if len(normalized_answers) > MAX_IMPORT_ANSWERS_PER_CARD:
        raise ValueError(f'Cards may have at most {MAX_IMPORT_ANSWERS_PER_CARD} answers.')

    cleaned_answers = []
    for answer_text in normalized_answers:
        cleaned_answers.append(
            _validate_text_length('Answer', answer_text, MAX_CARD_ANSWER_LENGTH, required=True)
        )
    return question, cleaned_answers


# Serialization and import helpers.
def _normalize_answers(answers):
    if answers is None:
        return []
    if isinstance(answers, str):
        answers = [part.strip() for part in answers.split(',')]
    elif not isinstance(answers, (list, tuple)):
        raise ValueError('Answers must be supplied as text.')

    normalized = []
    for answer in answers:
        if not isinstance(answer, str):
            raise ValueError('Each answer must be text.')
        answer = answer.strip()
        if answer:
            normalized.append(answer)
    return normalized


def _serialize_card(card, detailed=False):
    answer_objects = [{'answer_id': answer.answer_id, 'answer': answer.answer} for answer in card.answers]
    payload = {
        'card_id': card.card_id,
        'question': card.question,
        'answers': [answer['answer'] for answer in answer_objects],
        'position': card.position,
    }
    if detailed:
        payload['answer_objects'] = answer_objects
    return payload


def _serialize_deck(deck, detailed_cards=False, shuffle_cards=False, shuffle_answers=False):
    cards = list(deck.cards)
    cards.sort(key=lambda card: card.position)
    if shuffle_cards:
        random.shuffle(cards)

    serialized_cards = []
    flattened_answers = []
    for card in cards:
        serialized_card = _serialize_card(card, detailed=detailed_cards or shuffle_answers)
        if shuffle_answers:
            serialized_card['answer_objects'] = [
                {'answer_id': answer.answer_id, 'answer': answer.answer}
                for answer in card.answers
            ]
        serialized_cards.append(serialized_card)
        for answer in card.answers:
            flattened_answers.append({
                'answer_id': answer.answer_id,
                'answer': answer.answer,
                'card_id': card.card_id,
                'question': card.question,
            })

    if shuffle_answers:
        random.shuffle(flattened_answers)

    return {
        'deck_id': deck.deck_id,
        'description': deck.description,
        'detailed_description': deck.detailed_description,
        'tags': deck.tags,
        'sortable': deck.sortable,
        'is_public': deck.is_public,
        'is_featured': deck.is_featured,
        'is_suspended': deck.is_suspended,
        'card_count': len(cards),
        'answer_count': len(flattened_answers),
        'cards': serialized_cards,
        'answers': flattened_answers,
    }


def _detected_import_delimiter(raw_text):
    in_quotes = False
    comma_count = 0
    tab_count = 0
    index = 0
    while index < len(raw_text):
        character = raw_text[index]
        if character == '"':
            if in_quotes and index + 1 < len(raw_text) and raw_text[index + 1] == '"':
                index += 2
                continue
            in_quotes = not in_quotes
        elif not in_quotes:
            if character == ',':
                comma_count += 1
            elif character == '\t':
                tab_count += 1
            elif character in ('\r', '\n') and (comma_count or tab_count):
                break
        index += 1
    if tab_count:
        return '\t'
    return ','


def _parse_import_rows(rows, question_column=0, answer_column=None, answer_joiner=','):
    """Validate logical CSV rows without losing embedded line breaks."""
    invalid_rows = []
    valid_line_count = 0
    card_map = {}
    card_order = []
    valid_rows = []

    for number, columns in enumerate(rows, 1):
        if not columns or not any(column.strip() for column in columns):
            continue
        if question_column >= len(columns):
            invalid_rows.append(number)
            continue
        question = (columns[question_column] or '').strip()
        if answer_column is None:
            answer = answer_joiner.join(columns[question_column + 1:]).strip()
        elif answer_column >= len(columns):
            invalid_rows.append(number)
            continue
        else:
            answer = (columns[answer_column] or '').strip()
        if not question or not answer:
            invalid_rows.append(number)
            continue
        cleaned_question = _validate_text_length('Question', question, MAX_CARD_QUESTION_LENGTH, required=True)
        cleaned_answer = _validate_text_length('Answer', answer, MAX_CARD_ANSWER_LENGTH, required=True)
        if cleaned_question not in card_map:
            if len(card_map) >= MAX_IMPORT_CARD_COUNT:
                raise ValueError(f'Imported decks may contain at most {MAX_IMPORT_CARD_COUNT} cards.')
            card_map[cleaned_question] = []
            card_order.append(cleaned_question)
        if cleaned_answer not in card_map[cleaned_question]:
            if len(card_map[cleaned_question]) >= MAX_IMPORT_ANSWERS_PER_CARD:
                raise ValueError(f'Cards may have at most {MAX_IMPORT_ANSWERS_PER_CARD} answers.')
            card_map[cleaned_question].append(cleaned_answer)
        valid_rows.append((question, answer))
        valid_line_count += 1

    cards = [{'question': question, 'answers': card_map[question]} for question in card_order if card_map[question]]
    if not cards:
        raise ValueError('No valid cards found after parsing.')

    return {
        'cards': cards,
        'invalid_lines': len(invalid_rows),
        'invalid_rows': invalid_rows[:20],
        'line_count': valid_line_count + len(invalid_rows),
    }, valid_rows


def parse_imported_deck_text(raw_text):
    """Parse pasted deck text in common external formats (CSV or tab-delimited)."""
    if raw_text is None:
        raw_text = ''
    if not isinstance(raw_text, str):
        raw_text = str(raw_text)
    if len(raw_text) > MAX_IMPORT_RAW_TEXT_BYTES:
        raise ValueError(f'Imported deck text must be {MAX_IMPORT_RAW_TEXT_BYTES} bytes or fewer.')
    if len(raw_text.encode('utf-8')) > MAX_IMPORT_RAW_TEXT_BYTES:
        raise ValueError(f'Imported deck text must be {MAX_IMPORT_RAW_TEXT_BYTES} bytes or fewer.')
    if not raw_text.strip('\ufeff \r\n\t'):
        raise ValueError('Paste deck content to import.')

    delimiter = _detected_import_delimiter(raw_text)
    rows = csv.reader(
        io.StringIO(raw_text.lstrip('\ufeff\r\n')),
        delimiter=delimiter,
        quotechar='"',
        skipinitialspace=True,
    )
    parsed, _ = _parse_import_rows(rows, answer_joiner=delimiter)
    return parsed


def parse_import_file(raw_bytes, question_column=0, answer_column=1, skip_header=False, separator='auto'):
    """Parse CSV or Anki-style TSV upload into the established deck format."""
    if not raw_bytes or len(raw_bytes) > MAX_IMPORT_RAW_TEXT_BYTES:
        raise ValueError(f'Import files must be 1-{MAX_IMPORT_RAW_TEXT_BYTES} bytes.')
    try:
        source = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Import files must be UTF-8 encoded.') from exc
    try:
        question_column, answer_column = int(question_column), int(answer_column)
    except (TypeError, ValueError) as exc:
        raise ValueError('Choose valid question and answer columns.') from exc
    # Anki text exports may begin with metadata instead of a flashcard.
    while source.startswith(('#separator:', '#html:', '#columns:', '#tags column:', '#deck column:',
                             '#notetype column:', '#guid column:')):
        source = source.partition('\n')[2]
    # Allow explicit separators for text that includes commas in definitions.
    if '\x00' in source:
        raise ValueError('Choose a UTF-8 CSV or plain text file.')
    separators = {'comma': ',', 'tab': '\t', 'semicolon': ';', 'pipe': '|'}
    if separator == 'auto':
        delimiter = _detected_import_delimiter(source)
        if delimiter == ',' and ',' not in source.partition('\n')[0]:
            delimiter = next((char for char in (';', '|') if char in source.partition('\n')[0]), ',')
    elif separator in separators:
        delimiter = separators[separator]
    else:
        raise ValueError('Choose a supported column separator.')
    try:
        rows = list(csv.reader(io.StringIO(source, newline=''), delimiter=delimiter, skipinitialspace=True, strict=True))
    except csv.Error as exc:
        raise ValueError('Check for unmatched quotes or a field that is too long.') from exc
    if skip_header:
        rows = rows[1:]
    if question_column == answer_column:
        raise ValueError('Choose different columns for questions and answers.')
    if not rows or question_column < 0 or answer_column < 0:
        raise ValueError('The import file has no usable rows.')
    parsed, valid_rows = _parse_import_rows(
        rows, question_column=question_column, answer_column=answer_column,
    )
    output = io.StringIO()
    writer = csv.writer(output, lineterminator='\n')
    # Show exactly the unique question/answer pairs that would be saved.
    pairs = list(dict.fromkeys(valid_rows))
    parsed['duplicate_count'] = len(valid_rows) - len(pairs)
    parsed['separator'] = next(name.title() for name, char in separators.items() if char == delimiter)
    parsed['invalid_rows'] = [number + int(skip_header) for number in parsed['invalid_rows']]
    parsed['extra_columns'] = any(len(row) > 2 for row in rows)
    writer.writerows(pairs)
    parsed['preview_rows'] = rows[:10]
    return parsed, output.getvalue()


def export_deck_as_text(deck, delimiter=','):
    """Export a deck as CSV or Anki-compatible TSV text."""
    if delimiter not in (',', '\t'):
        raise ValueError('Deck exports support comma or tab delimiters.')
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator='\n')
    cards = sorted(list(deck.cards), key=lambda card: card.position)
    for card in cards:
        for answer in card.answers:
            writer.writerow([
                spreadsheet_safe_cell(card.question or ''),
                spreadsheet_safe_cell(answer.answer or ''),
            ])
    return buffer.getvalue().strip('\n')


# Custom quiz helpers.
def _attach_quiz_question_counts(quiz_rows):
    quizzes = []
    for row in quiz_rows:
        quiz = row[0]
        quiz.question_count = int(row[1] or 0)
        quiz.rating_count = int(row[2] or 0) if len(row) > 2 else 0
        quiz.average_rating = round(float(row[3] or 0), 1) if len(row) > 3 else 0.0
        quizzes.append(quiz)
    return quizzes


def _bounded_page(page=1, per_page=DEFAULT_PAGE_SIZE):
    """Normalize page input for all collection queries, including API callers."""
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = max(1, min(int(per_page), MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        per_page = DEFAULT_PAGE_SIZE
    return page, per_page


def _page_rows(query, attach_counts, page=1, per_page=DEFAULT_PAGE_SIZE):
    """Fetch at most one page plus a look-ahead row, with stable metadata."""
    page, per_page = _bounded_page(page, per_page)
    rows = query.limit(per_page + 1).offset((page - 1) * per_page).all()
    has_next = len(rows) > per_page
    if has_next:
        rows = rows[:per_page]
    return {
        'items': attach_counts(rows),
        'page': page,
        'per_page': per_page,
        'has_prev': page > 1,
        'has_next': has_next,
        'prev_page': page - 1 if page > 1 else None,
        'next_page': page + 1 if has_next else None,
    }


def _quiz_query_with_question_counts():
    # Keep rating totals in the same statement as question counts.
    ratings = db.select(func.count(QuizRating.user_id)).where(
        QuizRating.quiz_id == Quiz.quiz_id,
    ).correlate(Quiz).scalar_subquery()
    average = db.select(func.avg(QuizRating.rating)).where(
        QuizRating.quiz_id == Quiz.quiz_id,
    ).correlate(Quiz).scalar_subquery()
    return (
        db.session.query(Quiz)
        .outerjoin(QuizQuestion, QuizQuestion.quiz_id == Quiz.quiz_id)
        .group_by(Quiz.quiz_id)
        .add_columns(
            db.func.count(QuizQuestion.question_id).label('question_count'),
            ratings.label('rating_count'),
            average.label('average_rating'),
        )
    )


def _quiz_query_with_content():
    return Quiz.query.options(
        # Fetch options with their questions in the second query.
        selectinload(Quiz.questions).joinedload(QuizQuestion.options)
    )


def community_columns(ratings, favorites, key, item_id, user_id):
    """Build rating totals and the current learner's choices for one preview."""
    # Scalar lookups keep ratings independent of the number of answers.
    rating_id = getattr(ratings, key)
    count = db.select(func.count()).where(rating_id == item_id).scalar_subquery()
    average = db.select(func.avg(ratings.rating)).where(rating_id == item_id).scalar_subquery()
    mine = db.literal(None)
    saved = db.literal(False)
    if user_id is not None:
        # The composite primary keys allow one rating and bookmark per learner.
        mine = db.select(ratings.rating).where(
            rating_id == item_id, ratings.user_id == user_id,
        ).scalar_subquery()
        saved = db.select(favorites.user_id).where(
            getattr(favorites, key) == item_id, favorites.user_id == user_id,
        ).exists()
    return count, average, mine, saved


def _preview_row(query, columns, user_id):
    # Keep personalized lookups on the caller's authenticated session.
    statement = query.add_columns(*columns)
    rows = public_rows(statement) if user_id is None else db.session.execute(statement).all()
    return (rows[0][0], rows[0][1:]) if rows else (None, None)


def public_quiz_preview(slug, user_id):
    """Check publication before loading content, without a separate ID lookup."""
    # Recheck publication when fetching questions. The public preview uses
    # only the displayed text and type, never the grading keys or explanations.
    visible = Quiz.is_public.is_(True) & Quiz.is_suspended.is_(False)
    questions = Quiz.questions.and_(QuizQuestion.quiz_id.in_(db.select(Quiz.quiz_id).where(visible)))
    query = db.select(Quiz).options(
        selectinload(questions).load_only(QuizQuestion.question, QuizQuestion.type)
        .joinedload(QuizQuestion.options).load_only(QuizOption.text),
        joinedload(Quiz.owner).load_only(User.username, User.is_active),
    ).where(Quiz.slug == slug, visible)
    columns = community_columns(QuizRating, QuizFavorite, 'quiz_id', Quiz.quiz_id, user_id)
    return _preview_row(query, columns, user_id)


def get_quiz_with_content(quiz_id):
    return _quiz_query_with_content().filter(Quiz.quiz_id == quiz_id).first()


def get_accessible_custom_quizzes(user_id=None):
    # Kept for non-page callers; it is still capped to avoid accidental wide reads.
    return get_accessible_custom_quizzes_page(user_id)['items']


def get_user_custom_quizzes(user_id):
    return get_user_custom_quizzes_page(user_id)['items']


def get_accessible_custom_quizzes_page(user_id=None, page=1, per_page=DEFAULT_PAGE_SIZE):
    # The personal picker is narrower than direct-link access. A stale
    # bookmark must not expose a quiz after its owner makes it private.
    saved = db.select(QuizFavorite.quiz_id).where(QuizFavorite.user_id == user_id)
    query = _quiz_query_with_question_counts().filter(
        Quiz.is_suspended.is_(False),
        (Quiz.owned_by == user_id) | (Quiz.is_public.is_(True) & Quiz.quiz_id.in_(saved)),
    )
    return _page_rows(query.order_by(Quiz.quiz_id.asc()), _attach_quiz_question_counts, page, per_page)


def get_user_custom_quizzes_page(user_id, page=1, per_page=DEFAULT_PAGE_SIZE):
    query = _quiz_query_with_question_counts().outerjoin(
        QuizCollaborator,
        and_(
            QuizCollaborator.quiz_id == Quiz.quiz_id,
            QuizCollaborator.user_id == user_id,
        ),
    ).filter(
        (Quiz.owned_by == user_id) | (QuizCollaborator.user_id == user_id)
    ).distinct().order_by(Quiz.quiz_id.asc())
    return _page_rows(query, _attach_quiz_question_counts, page, per_page)

def create_custom_quiz(user_id, title, is_public=False, description=None, tags=None):
    title, description, tags = _validate_quiz_metadata(title, description, tags)
    quiz = Quiz(
        owned_by=user_id,
        title=title,
        is_public=is_public,
        description=description,
        tags=tags,
    )
    db.session.add(quiz)
    _commit_domain_error('That quiz could not be saved. Please try again.')
    return quiz

def edit_custom_quiz(quiz_id, title, is_public=False, description=None, tags=None):
    quiz = db.session.get(Quiz, quiz_id)
    if quiz:
        title, description, tags = _validate_quiz_metadata(title, description, tags)
        quiz.title = title
        quiz.is_public = is_public
        quiz.description = description
        quiz.tags = tags
        _commit_domain_error('That quiz could not be saved. Please try again.')
        return quiz
    return None

def delete_custom_quiz(quiz_id):
    quiz = db.session.get(Quiz, quiz_id)
    if quiz:
        db.session.delete(quiz)
        db.session.commit()
        return True
    return False


def _max_quiz_questions():
    try:
        return max(1, int(current_app.config.get('MAX_QUIZ_QUESTIONS', 50)))
    except (AttributeError, TypeError, ValueError):
        return 50


def _insert_deck_graph(user_id, description, detailed_description, tags, sortable, is_public, cards, is_featured=False):
    """Insert one validated deck graph with a constant number of SQL batches."""
    if len(cards) > MAX_IMPORT_CARD_COUNT:
        raise ValueError(f'Decks may contain at most {MAX_IMPORT_CARD_COUNT} cards.')
    positions = [card['position'] for card in cards]
    if any(not isinstance(position, int) or position < 1 for position in positions):
        raise ValueError('Card positions must be positive integers.')
    if len(set(positions)) != len(positions):
        raise ValueError('Card positions must be unique within a deck.')

    deck_id = db.session.execute(
        insert(Deck).values(
            # Bulk copies bypass ORM insert events. Reserve their links here.
            slug=reserve_slug(db.session.connection(), 'flashcards', description),
            owned_by=user_id,
            description=description,
            detailed_description=detailed_description,
            tags=tags,
            sortable=sortable,
            is_public=is_public,
            is_featured=bool(is_public and is_featured),
        ).returning(Deck.deck_id)
    ).scalar_one()

    tag_rows = [
        {'deck_id': deck_id, 'tag_normalized': normalized, 'tag_display': display}
        for normalized, display in _normalized_tag_rows(tags)
    ]
    if tag_rows:
        db.session.execute(insert(DeckTag), tag_rows)

    card_rows = [
        {'deck_id': deck_id, 'question': card['question'], 'position': card['position']}
        for card in cards
    ]
    if card_rows:
        db.session.execute(insert(Card), card_rows)
        position_to_id = dict(
            db.session.query(Card.position, Card.card_id)
            .filter(Card.deck_id == deck_id)
            .order_by(Card.position)
            .all()
        )
        if len(position_to_id) != len(cards):
            raise RuntimeError('Inserted card graph could not be correlated.')
        answer_rows = [
            {'card_id': position_to_id[card['position']], 'answer': answer}
            for card in cards
            for answer in card['answers']
        ]
        if answer_rows:
            db.session.execute(insert(CardAnswer), answer_rows)
    return deck_id


def _insert_quiz_graph(user_id, title, description, tags, questions, *, is_public=False):
    """Keep copies private by default and validate new public questions for scoring."""
    if len(questions) > _max_quiz_questions():
        raise ValueError(f'Quizzes may contain at most {_max_quiz_questions()} questions.')
    normalized_questions = []
    for question in questions:
        question_text = _validate_text_length(
            'Question', question.get('question'), MAX_CARD_QUESTION_LENGTH, required=True
        )
        question_type, options = _validate_quiz_question_options(
            question.get('type'), question.get('options'), require_scorable=is_public
        )
        answer_mode, pool, explanation = _quiz_question_details(
            question.get('answer_mode', 'choice'), question.get('pool'), question.get('explanation')
        )
        normalized_questions.append({
            'question': question_text,
            'type': question_type,
            'options': options,
            'answer_mode': answer_mode,
            'pool': pool,
            'explanation': explanation,
        })
    quiz_id = db.session.execute(
        insert(Quiz).values(
            # Bulk copies bypass ORM insert events. Reserve their links here.
            slug=reserve_slug(db.session.connection(), 'quiz', title),
            owned_by=user_id,
            title=title,
            description=description,
            tags=tags,
            is_public=is_public,
        ).returning(Quiz.quiz_id)
    ).scalar_one()

    question_rows = [
        {
            'quiz_id': quiz_id, 'question': question['question'], 'type': question['type'],
            'answer_mode': question['answer_mode'], 'pool': question['pool'],
            'explanation': question['explanation'],
        }
        for question in normalized_questions
    ]
    question_ids = []
    if question_rows:
        question_ids = list(db.session.execute(
            insert(QuizQuestion).returning(
                QuizQuestion.question_id,
                sort_by_parameter_order=True,
            ),
            question_rows,
        ).scalars())
    option_rows = [
        {'question_id': question_id, 'text': option['text'], 'is_correct': option['is_correct']}
        for question_id, question in zip(question_ids, normalized_questions, strict=True)
        for option in question['options']
    ]
    if option_rows:
        db.session.execute(insert(QuizOption), option_rows)
    return quiz_id


def _load_copyable_quiz(source_quiz_id):
    source_quiz = Quiz.query.filter(
        Quiz.quiz_id == source_quiz_id,
        Quiz.is_public == True,
        Quiz.is_suspended.is_(False),
    ).first()
    if not source_quiz:
        return None
    question_count = db.session.query(func.count(QuizQuestion.question_id)).filter(
        QuizQuestion.quiz_id == source_quiz_id,
    ).scalar()
    if int(question_count or 0) > _max_quiz_questions():
        raise ValueError(f'Public quizzes may contain at most {_max_quiz_questions()} questions.')
    option_counts = (
        db.session.query(QuizQuestion.question_id, func.count(QuizOption.option_id))
        .outerjoin(QuizOption, QuizOption.question_id == QuizQuestion.question_id)
        .filter(QuizQuestion.quiz_id == source_quiz_id)
        .group_by(QuizQuestion.question_id)
        .all()
    )
    if any(int(count or 0) > MAX_QUIZ_OPTIONS_PER_QUESTION for _, count in option_counts):
        raise ValueError(f'Quiz questions may have at most {MAX_QUIZ_OPTIONS_PER_QUESTION} options.')
    return get_quiz_with_content(source_quiz_id)


def _load_copyable_deck(source_deck_id):
    source_deck = Deck.query.filter(
        Deck.deck_id == source_deck_id,
        Deck.is_public == True,
        Deck.is_suspended.is_(False),
    ).first()
    if not source_deck:
        return None
    card_count = db.session.query(func.count(Card.card_id)).filter(
        Card.deck_id == source_deck_id,
    ).scalar()
    if int(card_count or 0) > MAX_IMPORT_CARD_COUNT:
        raise ValueError(f'Public decks may contain at most {MAX_IMPORT_CARD_COUNT} cards.')
    answer_counts = (
        db.session.query(Card.card_id, func.count(CardAnswer.answer_id))
        .outerjoin(CardAnswer, CardAnswer.card_id == Card.card_id)
        .filter(Card.deck_id == source_deck_id)
        .group_by(Card.card_id)
        .all()
    )
    if any(int(count or 0) > MAX_IMPORT_ANSWERS_PER_CARD for _, count in answer_counts):
        raise ValueError(f'Cards may have at most {MAX_IMPORT_ANSWERS_PER_CARD} answers.')
    return get_deck_with_content(source_deck_id)


def copy_public_quiz_to_user(source_quiz_id, user_id, share_token=None):
    try:
        source_quiz = _load_copyable_quiz(source_quiz_id)
        if not source_quiz and share_token:
            share = db.session.get(QuizShareLink, share_token)
            if share and share.quiz_id == source_quiz_id and share.permission == 'copy' and not share.quiz.is_suspended:
                source_quiz = get_quiz_with_content(source_quiz_id)
        if not source_quiz:
            return None

        copy_title = f"{source_quiz.title} (Copy)"
        _validate_quiz_metadata(copy_title, source_quiz.description, source_quiz.tags)
        copied_questions = []
        for source_question in sorted(source_quiz.questions, key=lambda row: row.question_id):
            _validate_text_length('Question', source_question.question, MAX_CARD_QUESTION_LENGTH, required=True)
            if source_question.type not in ('dynamic', 'static'):
                raise ValueError('Public quiz contains an unsupported question type.')
            copied_options = []
            for source_option in sorted(source_question.options, key=lambda row: row.option_id):
                _validate_text_length('Option', source_option.text, MAX_CARD_ANSWER_LENGTH, required=True)
                copied_options.append({'text': source_option.text, 'is_correct': source_option.is_correct})
            copied_questions.append({
                'question': source_question.question,
                'type': source_question.type,
                'options': copied_options,
                'answer_mode': source_question.answer_mode,
                'pool': source_question.pool,
                'explanation': source_question.explanation,
            })

        copied_quiz_id = _insert_quiz_graph(
            user_id, copy_title, source_quiz.description, source_quiz.tags, copied_questions
        )
        _commit_domain_error('That quiz copy could not be saved. Please try again.')
        return db.session.get(Quiz, copied_quiz_id)
    except Exception:
        db.session.rollback()
        raise


def copy_public_deck_to_user(source_deck_id, user_id, share_token=None):
    try:
        source_deck = _load_copyable_deck(source_deck_id)
        if not source_deck and share_token:
            share = db.session.get(DeckShareLink, share_token)
            if share and share.deck_id == source_deck_id and share.permission == 'copy' and not share.deck.is_suspended:
                source_deck = get_deck_with_content(source_deck_id)
        if not source_deck:
            return None

        copy_description = f"{source_deck.description} (Copy)"
        _validate_deck_metadata(copy_description, source_deck.detailed_description, source_deck.tags)
        copied_cards = []
        for position, source_card in enumerate(
            sorted(source_deck.cards, key=lambda row: (row.position, row.card_id)),
            start=1,
        ):
            _validate_text_length('Question', source_card.question, MAX_CARD_QUESTION_LENGTH, required=True)
            copied_answers = []
            for source_answer in sorted(source_card.answers, key=lambda row: row.answer_id):
                _validate_text_length('Answer', source_answer.answer, MAX_CARD_ANSWER_LENGTH, required=True)
                copied_answers.append(source_answer.answer)
            copied_cards.append({
                'question': source_card.question,
                'position': position,
                'answers': copied_answers,
            })

        copied_deck_id = _insert_deck_graph(
            user_id, copy_description, source_deck.detailed_description,
            source_deck.tags, source_deck.sortable, False, copied_cards,
        )
        _commit_domain_error('That deck copy could not be saved. Please try again.')
        return db.session.get(Deck, copied_deck_id)
    except Exception:
        db.session.rollback()
        raise


def copy_public_collection_to_user(source_collection_id, user_id):
    """Copy a public collection privately, keeping only currently readable deck references."""
    try:
        source_collection = (
            CuratedCollection.query
            .join(User, User.user_id == CuratedCollection.owned_by)
            .filter(
                CuratedCollection.collection_id == source_collection_id,
                CuratedCollection.is_public.is_(True),
                User.is_active.is_(True),
            )
            .first()
        )
        if not source_collection:
            return None
        title, description, tags = _validate_collection_metadata(
            source_collection.title, source_collection.description, source_collection.tags,
        )
        # Include every currently public, non-suspended deck with an active owner,
        # regardless of the source collection's page size.
        entry_rows = (
            db.session.query(CuratedCollectionDeck.deck_id)
            .join(Deck, Deck.deck_id == CuratedCollectionDeck.deck_id)
            .join(User, User.user_id == Deck.owned_by)
            .filter(
                CuratedCollectionDeck.collection_id == source_collection_id,
                Deck.is_public.is_(True),
                Deck.is_suspended.is_(False),
                User.is_active.is_(True),
            )
            .order_by(CuratedCollectionDeck.position.asc(), CuratedCollectionDeck.deck_id.asc())
            .all()
        )
        deck_ids = list(dict.fromkeys(deck_id for (deck_id,) in entry_rows))
        if len(deck_ids) > MAX_COLLECTION_DECKS:
            raise ValueError(f'Collections may contain at most {MAX_COLLECTION_DECKS} decks.')
        copied_collection = CuratedCollection(
            owned_by=user_id,
            title=title,
            description=description or None,
            tags=tags or None,
            is_public=False,
            entries=[
                CuratedCollectionDeck(deck_id=deck_id, position=position)
                for position, deck_id in enumerate(deck_ids, start=1)
            ],
        )
        db.session.add(copied_collection)
        _commit_domain_error('That collection copy could not be saved. Please try again.')
        return copied_collection
    except Exception:
        db.session.rollback()
        raise

def _validate_quiz_question_options(q_type, options_data, *, require_scorable=True):
    """Normalize options while preserving scoring invariants for new or edited questions."""
    if q_type not in ('dynamic', 'static'):
        raise ValueError('Quiz question type must be dynamic or static.')
    if not isinstance(options_data, list):
        raise ValueError('Quiz question options must be a list.')
    if len(options_data) > MAX_QUIZ_OPTIONS_PER_QUESTION:
        raise ValueError(f'Quiz questions may have at most {MAX_QUIZ_OPTIONS_PER_QUESTION} options.')

    cleaned_options = []
    seen_option_text = set()
    for option in options_data:
        if not isinstance(option, dict):
            raise ValueError('Each quiz option must be an object.')
        option_text = _validate_text_length(
            'Option', option.get('text'), MAX_CARD_ANSWER_LENGTH, required=True
        )
        if option_text in seen_option_text:
            raise ValueError('Quiz question options must have unique text.')
        seen_option_text.add(option_text)
        cleaned_options.append({
            'text': option_text,
            'is_correct': bool(option.get('is_correct', False)),
        })

    correct_count = sum(option['is_correct'] for option in cleaned_options)
    if require_scorable:
        if not 1 <= correct_count <= 2:
            raise ValueError('Quiz questions must have 1-2 correct answers.')
        if q_type == 'static' and len(cleaned_options) < 2:
            raise ValueError('Static questions must have at least 2 options.')
    return q_type, cleaned_options


def _normalize_typed_answer(value):
    """Compare typed answers without penalizing harmless casing or punctuation."""
    normalized = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return ' '.join(
        ''.join(' ' if unicodedata.category(char).startswith(('P', 'Z')) else char for char in normalized).split()
    )


def _quiz_question_details(answer_mode, pool, explanation):
    if answer_mode not in ('choice', 'typed'):
        raise ValueError('Quiz answer mode must be choice or typed.')
    pool = _validate_text_length('Question pool', pool, MAX_QUIZ_POOL_LENGTH, required=False)
    explanation = _validate_text_length(
        'Explanation', explanation, MAX_QUIZ_EXPLANATION_LENGTH, required=False
    )
    return answer_mode, pool or None, explanation or None


def add_quiz_question(quiz_id, question_text, q_type, options_data, *, answer_mode='choice', pool=None, explanation=None):
    question_text = _validate_text_length('Question', question_text, MAX_CARD_QUESTION_LENGTH, required=True)
    q_type, cleaned_options = _validate_quiz_question_options(q_type, options_data)
    answer_mode, pool, explanation = _quiz_question_details(answer_mode, pool, explanation)

    q = QuizQuestion(
        quiz_id=quiz_id, question=question_text, type=q_type,
        answer_mode=answer_mode, pool=pool, explanation=explanation,
    )
    db.session.add(q)
    db.session.flush()
    
    for opt in cleaned_options:
        qo = QuizOption(question_id=q.question_id, text=opt['text'], is_correct=opt['is_correct'])
        db.session.add(qo)
    _commit_domain_error('That question could not be saved. Please try again.')
    return q


def edit_quiz_question(question_id, question_text, q_type, options_data, *, answer_mode='choice', pool=None, explanation=None):
    q = db.session.get(QuizQuestion, question_id)
    if not q:
        return None
    question_text = _validate_text_length('Question', question_text, MAX_CARD_QUESTION_LENGTH, required=True)
    q_type, cleaned_options = _validate_quiz_question_options(q_type, options_data)
    answer_mode, pool, explanation = _quiz_question_details(answer_mode, pool, explanation)

    q.question = question_text
    q.type = q_type
    q.answer_mode = answer_mode
    q.pool = pool
    q.explanation = explanation
    for existing_option in list(q.options):
        db.session.delete(existing_option)
    for opt in cleaned_options:
        db.session.add(QuizOption(question_id=q.question_id, text=opt['text'], is_correct=opt['is_correct']))
    _commit_domain_error('That question could not be saved. Please try again.')
    return q


# Delete a quiz question and child options.
def delete_quiz_question(question_id):
    q = db.session.get(QuizQuestion, question_id)
    if q:
        db.session.delete(q)
        db.session.commit()
        return True
    return False


# User helpers.
def create_user(username, password, email=None, role='standard'):
    username = display_username(username)
    email = normalize_password_reset_email(email) or None
    user = User(
        username=username,
        canonical_username=canonical_username(username),
        email=email,
        canonical_email=email,
        recovery_email_digest=password_reset_target_digest(email) if email else None,
        role=role,
    )
    user.set_password(password)
    db.session.add(user)
    _commit_domain_error('That account could not be saved. The username or email may already be in use.')
    return user


def set_user_role(user, role):
    if role not in ('standard', 'moderator', 'admin'):
        raise ValueError('Role must be standard, moderator, or admin.')
    user.role = role
    db.session.commit()
    return user


@click.command('provision-admin')
@click.option('--username', required=True, help='Username for the new administrator.')
@click.option('--email', default=None, help='Optional email address for the administrator.')
@click.password_option(confirmation_prompt=True)
def provision_admin(username, email, password):
    """Create the initial administrator outside the public registration flow."""
    try:
        username = display_username(username)
        email = normalize_password_reset_email(email) if email else None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if not re.fullmatch(r'[\w.-]{3,40}', username, re.UNICODE):
        raise click.ClickException('Username must be 3-40 letters, numbers, dots, dashes, or underscores.')
    if len(password) < 12 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        raise click.ClickException('Password must be at least 12 characters and contain a letter and a number.')
    if get_user(username) or (email and get_user_by_email(email)):
        raise click.ClickException('An account already exists with that username or email.')

    try:
        user = create_user(username=username, password=password, email=email, role='admin')
    except (IntegrityError, ValueError) as exc:
        db.session.rollback()
        raise click.ClickException('An account already exists with that username or email.') from exc
    audit_event('administrator_provisioned', None, 'success', target_type='user', target_id=user.user_id, role='admin')
    click.echo(f'Created administrator account: {user.username}')


@click.command('set-user-role')
@click.option('--username', default=None, help='Username of the existing account.')
@click.option('--email', default=None, help='Email of the existing account.')
@click.option('--role', required=True, type=click.Choice(['standard', 'moderator', 'admin'], case_sensitive=False))
def set_user_role_command(username, email, role):
    """Change an existing user's role through a controlled CLI workflow."""
    try:
        username = display_username(username) if username else None
        email = normalize_password_reset_email(email) if email else None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if not username and not email:
        raise click.ClickException('Provide --username or --email.')

    user = get_user(username) if username else get_user_by_email(email)
    if not user:
        raise click.ClickException('User not found.')

    role = role.lower()
    set_user_role(user, role)
    audit_event('role_changed', None, 'success', target_type='user', target_id=user.user_id, role=role, source='cli')
    click.echo(f'Updated {user.username} to role {role}.')


@click.command('rebuild-public-search-index')
def rebuild_public_search_index_command():
    """Rebuild the public full-text search index."""
    try:
        _rebuild_content_fts_index()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    current_app.logger.info('public_search_index_rebuilt backend=%s', _search_backend_name())
    click.echo(f"Rebuilt public search index for {_search_backend_name()}.")


@click.command('check-public-search-index')
@click.option('--limit', 'sample_limit', type=click.IntRange(1, 500), default=100, show_default=True)
def check_public_search_index_command(sample_limit):
    """Report bounded public search-index drift without repairing it."""
    report = check_public_search_index(sample_limit)
    current_app.logger.info(
        'public_search_index_checked backend=%s missing=%s orphan=%s stale=%s',
        report['backend'], report['missing_count'], report['orphan_count'], report['stale_count'],
    )
    click.echo(json.dumps(report, sort_keys=True))


@click.command('cleanup-quiz-attempts')
def cleanup_quiz_attempts_command():
    """Delete expired server-side quiz attempts."""
    deleted_rows = delete_expired_quiz_attempts()
    click.echo(f'Deleted {deleted_rows} expired quiz attempt(s).')

def get_user(username):
    try:
        canonical = canonical_username(username)
    except ValueError:
        return None
    return User.query.filter_by(canonical_username=canonical).first()


def get_user_by_id(user_id):
    return db.session.get(User, user_id)


def get_user_by_email(email):
    if not email:
        return None
    try:
        canonical = canonical_email(email, allow_none=False)
    except ValueError:
        return None
    return User.query.filter_by(canonical_email=canonical).first()


def update_user_account(user_id, username, email=None, password=None):
    user = db.session.get(User, user_id)
    if not user:
        return None
    user.username = display_username(username)
    user.canonical_username = canonical_username(user.username)
    email = normalize_password_reset_email(email) or None
    email_changed = user.canonical_email != email
    user.email = email
    user.canonical_email = email
    user.recovery_email_digest = password_reset_target_digest(email) if email else None
    if email_changed:
        user.email_verified_at = None
        user.email_verification_version += 1
        if user.two_factor_method == 'email':
            user.two_factor_method = 'none'
            user.two_factor_email_code_hash = None
            user.two_factor_email_code_expires_at = None
            user.two_factor_recovery_code_hashes = None
    if password:
        user.set_password(password)
        user.auth_version += 1
    _commit_domain_error('That account could not be saved. The username or email may already be in use.')
    return user


def _account_token_serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='cards-account-lifecycle')


def generate_password_reset_token(user):
    serializer = _account_token_serializer()
    return serializer.dumps({
        'user_id': user.user_id,
        'email': user.canonical_email,
        'auth_version': user.auth_version,
        'purpose': 'password_reset',
    })


def _load_password_reset_token_payload(token, max_age_seconds=None):
    serializer = _account_token_serializer()
    if max_age_seconds is None:
        max_age_seconds = current_app.config['PASSWORD_RESET_TOKEN_MAX_AGE_SECONDS']
    try:
        payload = serializer.loads(token, max_age=max_age_seconds)
    except (BadSignature, BadTimeSignature, SignatureExpired):
        return None

    if payload.get('purpose') != 'password_reset':
        return None
    user_id = payload.get('user_id')
    email = payload.get('email')
    auth_version = payload.get('auth_version')
    if not user_id or not email or type(auth_version) is not int or auth_version < 0:
        return None
    return payload


def get_user_by_password_reset_token(token, max_age_seconds=None):
    payload = _load_password_reset_token_payload(token, max_age_seconds=max_age_seconds)
    if not payload:
        return None
    user = db.session.get(User, payload['user_id'])
    if (
        not user
        or not user.is_active
        or user.canonical_email != payload['email']
        or user.auth_version != payload['auth_version']
    ):
        return None
    return user


def reset_user_password_with_token(token, password, max_age_seconds=None):
    """Atomically consume a reset token and revoke the user's existing sessions."""
    payload = _load_password_reset_token_payload(token, max_age_seconds=max_age_seconds)
    if not payload:
        return None

    updated_rows = User.query.filter(
        User.user_id == payload['user_id'],
        User.canonical_email == payload['email'],
        User.is_active.is_(True),
        User.auth_version == payload['auth_version'],
    ).update(
        {
            User.password_hash: generate_password_hash(password),
            User.auth_version: User.auth_version + 1,
        },
        synchronize_session=False,
    )
    if updated_rows != 1:
        db.session.rollback()
        return None

    db.session.commit()
    return payload['user_id']


def build_password_reset_url(token):
    configured_base = current_app.config.get('PASSWORD_RESET_URL_BASE')
    if configured_base:
        return f"{configured_base.rstrip('/')}#token={token}"
    return None


def enqueue_password_reset_email(target_digest, request_id):
    """Queue reset delivery without serializing a reset token or email address."""
    override = _legacy_override('enqueue_password_reset_email', enqueue_password_reset_email)
    if override is not enqueue_password_reset_email:
        return override(target_digest, request_id)

    from ..workers.jobs import enqueue_password_reset_email as enqueue_job
    return enqueue_job(target_digest, request_id)


def enqueue_account_email(user_id, delivery_type, request_id):
    from ..workers.jobs import enqueue_account_email as enqueue_job
    return enqueue_job(user_id, delivery_type, request_id)


def _send_email(recipient, subject, body):
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = current_app.config['MAIL_DEFAULT_SENDER']
    message['To'] = recipient
    message.set_content(body)

    smtp_host = current_app.config['MAIL_SERVER']
    smtp_port = current_app.config['MAIL_PORT']
    smtp_username = current_app.config.get('MAIL_USERNAME')
    smtp_password = current_app.config.get('MAIL_PASSWORD')
    use_ssl = current_app.config.get('MAIL_USE_SSL')
    use_tls = current_app.config.get('MAIL_USE_TLS')

    # Verify the provider's certificate and hostname before sending credentials
    # or private account links, whether TLS starts immediately or after STARTTLS.
    timeout = current_app.config['PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS']
    if use_ssl:
        connection = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=timeout, context=ssl.create_default_context())
    else:
        if current_app.config['IS_PRODUCTION'] and not use_tls:
            raise RuntimeError('Production email requires STARTTLS or SMTP over TLS.')
        connection = smtplib.SMTP(smtp_host, smtp_port, timeout=timeout)
    with connection as smtp:
        if not use_ssl and use_tls:
            smtp.starttls(context=ssl.create_default_context())
        if smtp_username:
            smtp.login(smtp_username, smtp_password or '')
        smtp.send_message(message)


def send_password_reset_email(user, reset_url):
    _send_email(
        user.email,
        'Reset your Cards password',
        (
            f"Hello {user.username},\n\n"
            "We received a request to reset your Cards password.\n"
            f"Use this link within {current_app.config['PASSWORD_RESET_TOKEN_MAX_AGE_SECONDS'] // 60} minutes:\n\n"
            f"{reset_url}\n\n"
            "If you did not request this, you can ignore this email."
        ),
    )


def generate_email_verification_token(user):
    return _account_token_serializer().dumps({
        'user_id': user.user_id,
        'email': user.canonical_email,
        'verification_version': user.email_verification_version,
        'purpose': 'email_verification',
    })


def verify_email_with_token(token):
    try:
        payload = _account_token_serializer().loads(
            token, max_age=current_app.config['EMAIL_VERIFICATION_TOKEN_MAX_AGE_SECONDS'],
        )
    except (BadSignature, BadTimeSignature, SignatureExpired):
        return None
    if payload.get('purpose') != 'email_verification':
        return None
    user = db.session.get(User, payload.get('user_id'))
    if (
        not user or not user.is_active or not user.canonical_email
        or user.canonical_email != payload.get('email')
        or user.email_verification_version != payload.get('verification_version')
    ):
        return None
    user.email_verified_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.session.commit()
    return user


def build_email_verification_url(token):
    configured_base = current_app.config.get('EMAIL_VERIFICATION_URL_BASE')
    return f"{configured_base.rstrip('/')}#token={token}" if configured_base else None


def send_email_verification_email(user, verification_url):
    _send_email(
        user.email,
        'Verify your Cards email address',
        (
            f"Hello {user.username},\n\n"
            "Verify this email address for your Cards account:\n\n"
            f"{verification_url}\n\n"
            "If you did not create or update this account, you can ignore this email."
        ),
    )


def _two_factor_cipher():
    material = current_app.config.get('TWO_FACTOR_ENCRYPTION_KEY') or current_app.config['SECRET_KEY']
    key = base64.urlsafe_b64encode(hashlib.sha256(material.encode('utf-8')).digest())
    return Fernet(key)


def _encrypt_two_factor_secret(secret):
    return _two_factor_cipher().encrypt(secret.encode('ascii')).decode('ascii')


def _decrypt_two_factor_secret(secret):
    try:
        return _two_factor_cipher().decrypt(secret.encode('ascii')).decode('ascii')
    except (InvalidToken, UnicodeDecodeError):
        return None


def generate_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')


def _totp_code(secret, at_time=None):
    padded_secret = secret + '=' * (-len(secret) % 8)
    counter = int((at_time if at_time is not None else time.time()) // 30)
    digest = hmac.new(base64.b32decode(padded_secret, casefold=True), counter.to_bytes(8, 'big'), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (int.from_bytes(digest[offset:offset + 4], 'big') & 0x7FFFFFFF) % 1_000_000
    return f'{value:06d}'


def _matching_totp_step(secret, code):
    """Allow one step of clock drift and return the matching counter."""
    code = str(code or '').strip()
    if not secret or not re.fullmatch(r'[0-9]{6}', code):
        return None
    current_step = int(time.time() // 30)
    for step in (current_step, current_step - 1, current_step + 1):
        if hmac.compare_digest(_totp_code(secret, step * 30), code):
            return step
    return None


def consume_totp_code(user, code):
    secret = _decrypt_two_factor_secret(user.two_factor_totp_secret or '')
    step = _matching_totp_step(secret, code)
    if step is None:
        return False

    # Check and advance in one write so simultaneous challenges cannot both win.
    updated = User.query.filter(
        User.user_id == user.user_id,
        User.auth_version == user.auth_version,
        User.two_factor_method == 'totp',
        or_(User.two_factor_totp_last_step.is_(None), User.two_factor_totp_last_step < step),
    ).update({User.two_factor_totp_last_step: step}, synchronize_session=False)
    db.session.commit()
    return updated == 1


_RECOVERY_CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
_RECOVERY_CODE_COUNT = 8


def _normalized_recovery_code(code):
    normalized = re.sub(r'[\s-]', '', str(code or '').upper())
    if not re.fullmatch(r'[A-Z2-9]{12}', normalized):
        return None
    return normalized


def _recovery_code_digest(code):
    return hmac.new(
        current_app.config['SECRET_KEY'].encode('utf-8'),
        f'cards-two-factor-recovery:{code}'.encode('ascii'),
        hashlib.sha256,
    ).hexdigest()


def _replace_two_factor_recovery_codes(user):
    codes = [
        '-'.join(
            ''.join(secrets.choice(_RECOVERY_CODE_ALPHABET) for _ in range(4))
            for _ in range(3)
        )
        for _ in range(_RECOVERY_CODE_COUNT)
    ]
    user.two_factor_recovery_code_hashes = json.dumps([
        _recovery_code_digest(_normalized_recovery_code(code)) for code in codes
    ])
    return codes


def regenerate_two_factor_recovery_codes(user, password):
    """Replace all recovery codes after confirming the account password."""
    if user.two_factor_method not in ('email', 'totp') or not user.check_password(password):
        return None
    codes = _replace_two_factor_recovery_codes(user)
    user.auth_version += 1
    db.session.commit()
    return codes


def consume_two_factor_recovery_code(user, code):
    """Atomically consume one recovery code, preventing concurrent reuse."""
    normalized = _normalized_recovery_code(code)
    if not normalized:
        return False
    locked_user = User.query.filter_by(user_id=user.user_id).with_for_update().one_or_none()
    if not locked_user:
        return False
    original_hashes = locked_user.two_factor_recovery_code_hashes
    try:
        stored_hashes = json.loads(original_hashes or '[]')
    except (TypeError, json.JSONDecodeError):
        stored_hashes = []
    if not isinstance(stored_hashes, list):
        stored_hashes = []
    supplied_digest = _recovery_code_digest(normalized)
    for index, stored_hash in enumerate(stored_hashes[:_RECOVERY_CODE_COUNT]):
        if isinstance(stored_hash, str) and hmac.compare_digest(stored_hash, supplied_digest):
            del stored_hashes[index]
            replacement = json.dumps(stored_hashes) if stored_hashes else None
            updated = User.query.filter(
                User.user_id == locked_user.user_id,
                User.two_factor_recovery_code_hashes == original_hashes,
            ).update(
                {User.two_factor_recovery_code_hashes: replacement},
                synchronize_session=False,
            )
            if updated == 1:
                db.session.commit()
                return True
            db.session.rollback()
            return False
    db.session.rollback()
    return False


def begin_totp_setup(user, password):
    if not user.check_password(password):
        return None
    secret = generate_totp_secret()
    user.two_factor_totp_pending_secret = _encrypt_two_factor_secret(secret)
    db.session.commit()
    issuer = quote('Cards', safe='')
    label = quote(f'Cards:{user.username}', safe='')
    return secret, f'otpauth://totp/{label}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30'


def confirm_totp_setup(user, code):
    secret = _decrypt_two_factor_secret(user.two_factor_totp_pending_secret or '')
    step = _matching_totp_step(secret, code)
    if step is None:
        return False
    # Enrollment uses up this code too.
    user.two_factor_totp_last_step = step
    user.two_factor_totp_secret = user.two_factor_totp_pending_secret
    user.two_factor_totp_pending_secret = None
    user.two_factor_method = 'totp'
    recovery_codes = _replace_two_factor_recovery_codes(user)
    user.auth_version += 1
    db.session.commit()
    return recovery_codes


def enable_email_two_factor(user, password):
    if not user.check_password(password) or not user.email or not user.email_verified_at:
        return False
    user.two_factor_method = 'email'
    user.two_factor_totp_secret = None
    user.two_factor_totp_pending_secret = None
    recovery_codes = _replace_two_factor_recovery_codes(user)
    user.auth_version += 1
    db.session.commit()
    return recovery_codes


def disable_two_factor(user, password):
    if not user.check_password(password):
        return False
    user.two_factor_method = 'none'
    user.two_factor_totp_secret = None
    user.two_factor_totp_pending_secret = None
    user.two_factor_email_code_hash = None
    user.two_factor_email_code_expires_at = None
    user.two_factor_recovery_code_hashes = None
    user.auth_version += 1
    db.session.commit()
    return True


def issue_email_two_factor_code(user):
    if not user.email or user.two_factor_method != 'email':
        return None
    code = f'{secrets.randbelow(1_000_000):06d}'
    user.two_factor_email_code_hash = generate_password_hash(code)
    user.two_factor_email_code_expires_at = (
        datetime.now(timezone.utc).replace(tzinfo=None)
        + timedelta(seconds=current_app.config['TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS'])
    )
    db.session.commit()
    return code


def verify_email_two_factor_code(user, code):
    expires_at = user.two_factor_email_code_expires_at
    if (
        not user.two_factor_email_code_hash or not expires_at
        or expires_at < datetime.now(timezone.utc).replace(tzinfo=None)
        or not check_password_hash(user.two_factor_email_code_hash, str(code or '').strip())
    ):
        return False
    # Only consume the exact challenge we verified. Another sign-in may have
    # already used it or requested a replacement while we checked the hash.
    updated = User.query.filter(
        User.user_id == user.user_id,
        User.auth_version == user.auth_version,
        User.two_factor_method == 'email',
        User.two_factor_email_code_hash == user.two_factor_email_code_hash,
        User.two_factor_email_code_expires_at > datetime.now(timezone.utc).replace(tzinfo=None),
    ).update({
        User.two_factor_email_code_hash: None,
        User.two_factor_email_code_expires_at: None,
    }, synchronize_session=False)
    db.session.commit()
    return updated == 1


def send_email_two_factor_code(user, code):
    _send_email(
        user.email,
        'Your Cards sign-in code',
        (
            f"Hello {user.username},\n\nYour Cards sign-in code is: {code}\n\n"
            f"It expires in {current_app.config['TWO_FACTOR_EMAIL_CODE_MAX_AGE_SECONDS'] // 60} minutes. "
            "If you did not try to sign in, change your password."
        ),
    )


def delete_user_account(user_id):
    user = db.session.get(User, user_id)
    if not user:
        return False

    db.session.delete(user)
    db.session.commit()
    return True


# Deck helpers.
def create_deck(user_id, description, sortable=False, is_public=False, is_featured=False, detailed_description=None, tags=None):
    description, detailed_description, tags = _validate_deck_metadata(description, detailed_description, tags)
    deck = Deck(
        owned_by=user_id,
        description=description,
        sortable=sortable,
        is_public=is_public,
        is_featured=bool(is_public and is_featured),
        detailed_description=detailed_description,
        tags=tags
    )
    db.session.add(deck)
    db.session.flush()
    _replace_deck_tags(deck, tags)
    _commit_domain_error('That deck could not be saved. Please try again.')
    return deck


def import_deck(user_id, description, raw_text, sortable=False, is_public=False, is_featured=False, detailed_description=None, tags=None):
    description, detailed_description, tags = _validate_deck_metadata(description, detailed_description, tags)
    parsed = parse_imported_deck_text(raw_text)
    cards = parsed['cards']
    try:
        deck_id = _insert_deck_graph(
            user_id,
            description,
            detailed_description,
            tags,
            sortable,
            is_public,
            [
                {
                    'question': card_data['question'],
                    'position': position,
                    'answers': card_data['answers'],
                }
                for position, card_data in enumerate(cards, start=1)
            ],
            is_featured=is_featured,
        )
        _commit_domain_error('That deck import could not be saved. Please try again.')
        return {
            'deck': db.session.get(Deck, deck_id),
            'card_count': len(cards),
            'invalid_lines': parsed['invalid_lines'],
            'line_count': parsed['line_count'],
        }
    except Exception:
        db.session.rollback()
        raise

def _deck_query_with_content():
    return Deck.query.options(
        # Join the answers only to cards, keeping the deck text out of each row.
        selectinload(Deck.cards).joinedload(Card.answers)
    )


def public_deck_preview(slug, user_id):
    """Check publication before loading content, without a separate ID lookup."""
    # The preview and SEO metadata need only the public creator fields.
    query = _public_deck_query(slug).options(
        joinedload(Deck.owner).load_only(User.username, User.is_active),
    )
    columns = community_columns(DeckRating, DeckFavorite, 'deck_id', Deck.deck_id, user_id)
    return _preview_row(query, columns, user_id)


def get_deck_with_content(deck_id):
    return _deck_query_with_content().filter(Deck.deck_id == deck_id).first()


def get_user_decks(user_id):
    return get_user_decks_page(user_id)['items']


def _attach_deck_card_counts(deck_rows):
    decks = []
    for row in deck_rows:
        deck = row[0]
        deck.card_count = int(row[1] or 0)
        deck.rating_count = int(row[2] or 0) if len(row) > 2 else 0
        deck.average_rating = round(float(row[3] or 0), 1) if len(row) > 3 else 0.0
        decks.append(deck)
    return decks


def _deck_query_with_card_counts():
    # Scalar subqueries keep ratings independent from the joined card rows.
    ratings = db.select(func.count(DeckRating.user_id)).where(
        DeckRating.deck_id == Deck.deck_id,
    ).correlate(Deck).scalar_subquery()
    average = db.select(func.avg(DeckRating.rating)).where(
        DeckRating.deck_id == Deck.deck_id,
    ).correlate(Deck).scalar_subquery()
    return (
        db.session.query(Deck)
        .outerjoin(Card, Card.deck_id == Deck.deck_id)
        .group_by(Deck.deck_id)
        .add_columns(
            db.func.count(Card.card_id).label('card_count'),
            ratings.label('rating_count'),
            average.label('average_rating'),
        )
    )


def get_accessible_decks(user_id=None):
    query = _deck_query_with_card_counts()
    if user_id is None:
        query = query.filter(Deck.is_public == True)
    else:
        query = query.outerjoin(DeckCollaborator, DeckCollaborator.deck_id == Deck.deck_id).filter(
            (Deck.owned_by == user_id) | (DeckCollaborator.user_id == user_id) | (Deck.is_public == True)
        ).distinct()
    return _page_rows(query.order_by(Deck.deck_id.asc()), _attach_deck_card_counts)['items']


def get_user_decks_page(user_id, page=1, per_page=DEFAULT_PAGE_SIZE, sortable_only=False):
    query = _deck_query_with_card_counts().outerjoin(
        DeckCollaborator, DeckCollaborator.deck_id == Deck.deck_id
    ).filter(
        (Deck.owned_by == user_id) | (DeckCollaborator.user_id == user_id)
    ).distinct()
    if sortable_only:
        query = query.filter(Deck.sortable == True)
    return _page_rows(query.order_by(Deck.deck_id.asc()), _attach_deck_card_counts, page, per_page)


def get_dashboard_data(user_id, deck_limit=6):
    """Return the signed-in learner's current progress and recommended next deck."""
    try:
        deck_limit = max(1, min(int(deck_limit), MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        deck_limit = 6

    progress_join = and_(
        CardMasteryProgress.card_id == Card.card_id,
        CardMasteryProgress.user_id == user_id,
    )
    # Keep the all-deck pass narrow: totals and ordering only need counts.
    summary_rows = db.session.query(
        Deck.deck_id,
        Deck.description,
        func.count(Card.card_id).label('card_count'),
        func.coalesce(func.sum(case((CardMasteryProgress.status == 'mastered', 1), else_=0)), 0).label('mastered_count'),
        func.coalesce(func.sum(case((CardMasteryProgress.status == 'learning', 1), else_=0)), 0).label('learning_count'),
        func.coalesce(func.sum(case((CardMasteryProgress.status == 'unknown', 1), else_=0)), 0).label('unknown_count'),
        func.coalesce(func.sum(case((
            and_(Card.card_id.is_not(None), CardMasteryProgress.progress_id.is_(None)), 1,
        ), else_=0)), 0).label('new_count'),
        func.coalesce(
            func.sum(
                case(
                    (
                        or_(
                            CardMasteryProgress.status == 'unknown',
                            CardMasteryProgress.dont_know_count > CardMasteryProgress.understood_count,
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ).label('weak_count'),
        func.coalesce(func.sum(CardMasteryProgress.reviewed_count), 0).label('review_count'),
        func.max(CardMasteryProgress.updated_at).label('last_reviewed_at'),
    ).outerjoin(
        Card, Card.deck_id == Deck.deck_id
    ).outerjoin(
        CardMasteryProgress, progress_join
    ).filter(
        Deck.owned_by == user_id
    ).group_by(
        Deck.deck_id, Deck.description,
    ).order_by(Deck.deck_id.asc()).all()

    summaries = []
    for row in summary_rows:
        card_count = int(row.card_count or 0)
        mastered_count = int(row.mastered_count or 0)
        learning_count = int(row.learning_count or 0)
        unknown_count = int(row.unknown_count or 0)
        new_count = int(row.new_count or 0)
        weak_count = int(row.weak_count or 0)
        remaining_count = max(0, card_count - mastered_count)
        if not card_count:
            health = 'empty'
            health_label = 'No cards yet'
        elif mastered_count == card_count:
            health = 'mastered'
            health_label = 'Mastered'
        elif weak_count:
            health = 'needs_attention'
            health_label = 'Needs attention'
        elif learning_count:
            health = 'learning'
            health_label = 'Learning'
        else:
            health = 'new'
            health_label = 'Ready to start'
        summaries.append({
            'deck_id': row.deck_id,
            'description': row.description,
            'card_count': card_count,
            'mastered_count': mastered_count,
            'learning_count': learning_count,
            'unknown_count': unknown_count,
            'new_count': new_count,
            'weak_count': weak_count,
            'remaining_count': remaining_count,
            'review_count': int(row.review_count or 0),
            'last_reviewed_at': row.last_reviewed_at,
            'mastery_percent': round((mastered_count / card_count) * 100) if card_count else 0,
            'health': health,
            'health_label': health_label,
        })

    health_priority = {
        'needs_attention': 0,
        'learning': 1,
        'new': 2,
        'mastered': 3,
        'empty': 4,
    }
    ordered_summaries = sorted(
        summaries,
        key=lambda deck: (
            health_priority[deck['health']],
            -deck['weak_count'],
            -deck['remaining_count'],
            deck['description'].casefold(),
        ),
    )
    selected_summaries = ordered_summaries[:deck_limit]
    selected_ids = [deck['deck_id'] for deck in selected_summaries]

    today_start = datetime.now(timezone.utc).replace(
        tzinfo=None, hour=0, minute=0, second=0, microsecond=0
    )
    # User-level activity totals travel with the selected preview query.
    touched = db.select(func.count()).where(
        CardMasteryProgress.user_id == user_id,
        CardMasteryProgress.updated_at >= today_start,
    ).scalar_subquery()
    match_correct = db.select(
        func.coalesce(func.sum(MatchPairProgress.correct_count), 0),
    ).where(
        MatchPairProgress.user_id == user_id,
    ).scalar_subquery()
    match_incorrect = db.select(
        func.coalesce(func.sum(MatchPairProgress.incorrect_count), 0),
    ).where(
        MatchPairProgress.user_id == user_id,
    ).scalar_subquery()
    preview_rows = []
    if selected_ids:
        # Heavy metadata and rating aggregates are loaded only for selected decks.
        preview_rows = db.session.query(
            Deck.deck_id,
            Deck.slug,
            Deck.detailed_description,
            Deck.tags,
            Deck.is_public,
            Deck.sortable,
            func.count(DeckRating.user_id).label('rating_count'),
            func.avg(DeckRating.rating).label('average_rating'),
            touched.label('cards_touched_today'),
            match_correct.label('match_correct'),
            match_incorrect.label('match_incorrect'),
        ).outerjoin(
            DeckRating, DeckRating.deck_id == Deck.deck_id
        ).filter(
            Deck.deck_id.in_(selected_ids),
            Deck.owned_by == user_id,
        ).group_by(
            Deck.deck_id, Deck.slug, Deck.detailed_description,
            Deck.tags, Deck.is_public, Deck.sortable,
        ).limit(deck_limit).all()
    previews = {row.deck_id: row for row in preview_rows}

    if preview_rows:
        activity = preview_rows[0]
        cards_touched_today = int(activity.cards_touched_today or 0)
        match_correct_count = int(activity.match_correct or 0)
        match_incorrect_count = int(activity.match_incorrect or 0)
    else:
        # Empty owned decks still need account-level activity totals.
        activity = db.session.query(
            touched,
            func.coalesce(func.sum(MatchPairProgress.correct_count), 0),
            func.coalesce(func.sum(MatchPairProgress.incorrect_count), 0),
        ).filter(
            MatchPairProgress.user_id == user_id
        ).one()
        cards_touched_today = int(activity[0] or 0)
        match_correct_count = int(activity[1] or 0)
        match_incorrect_count = int(activity[2] or 0)
    match_attempts = match_correct_count + match_incorrect_count

    selected_decks = []
    for summary in selected_summaries:
        preview = previews.get(summary['deck_id'])
        if preview is None:
            continue
        selected_decks.append({
            'slug': preview.slug,
            'deck_id': summary['deck_id'],
            'description': summary['description'],
            'detailed_description': preview.detailed_description,
            'tags': preview.tags,
            'is_public': bool(preview.is_public),
            'sortable': bool(preview.sortable),
            'rating_count': int(preview.rating_count or 0),
            'average_rating': round(float(preview.average_rating or 0), 1),
            'card_count': summary['card_count'],
            'mastered_count': summary['mastered_count'],
            'learning_count': summary['learning_count'],
            'unknown_count': summary['unknown_count'],
            'new_count': summary['new_count'],
            'weak_count': summary['weak_count'],
            'remaining_count': summary['remaining_count'],
            'review_count': summary['review_count'],
            'last_reviewed_at': summary['last_reviewed_at'],
            'mastery_percent': summary['mastery_percent'],
            'health': summary['health'],
            'health_label': summary['health_label'],
        })

    recommendation = next(
        (deck for deck in selected_decks if deck['card_count'] and deck['remaining_count']),
        None,
    )
    if recommendation:
        recommendation = dict(recommendation)
        recommendation['action_label'] = (
            'Review weak cards' if recommendation['weak_count'] else 'Continue mastery'
        )
        recommendation['message'] = (
            f"{recommendation['weak_count']} card{'s' if recommendation['weak_count'] != 1 else ''} need extra attention."
            if recommendation['weak_count']
            else f"{recommendation['remaining_count']} card{'s' if recommendation['remaining_count'] != 1 else ''} remain to master."
        )

    total_cards = sum(deck['card_count'] for deck in summaries)
    mastered_cards = sum(deck['mastered_count'] for deck in summaries)

    return {
        'recommendation': recommendation,
        'decks': selected_decks,
        'stats': {
            'deck_count': len(summaries),
            'card_count': total_cards,
            'mastered_cards': mastered_cards,
            'mastery_percent': round((mastered_cards / total_cards) * 100) if total_cards else 0,
            'cards_touched_today': cards_touched_today,
            'total_reviews': sum(deck['review_count'] for deck in summaries),
            'match_attempts': match_attempts,
            'match_accuracy': round((match_correct_count / match_attempts) * 100) if match_attempts else None,
        },
    }


def _normalized_tag_rows(tags):
    seen = set()
    for raw_tag in (tags or '').split(','):
        display = raw_tag.strip()
        normalized = display.casefold()
        if display and normalized not in seen:
            seen.add(normalized)
            yield normalized, display


def _replace_deck_tags(deck, tags):
    """Keep normalized tag rows in the same transaction as deck metadata."""
    DeckTag.query.filter_by(deck_id=deck.deck_id).delete(synchronize_session=False)
    for normalized, display in _normalized_tag_rows(tags):
        db.session.add(DeckTag(deck_id=deck.deck_id, tag_normalized=normalized, tag_display=display))


# Use the same 15-minute UTC time slot for all workers and all three featured sections.
FEATURED_INTERVAL = 900


def _homepage_selection(featured_limit, tag_limit, slot):
    """Cache only the fifteen-minute rotation and tag rankings, never rendered content."""
    ttl = current_app.config['HOMEPAGE_CACHE_SECONDS']
    key = (featured_limit, tag_limit, slot)
    if ttl <= 0:
        return _load_homepage_selection(featured_limit, tag_limit, slot)

    # A burst of visitors after expiry should only refresh the rankings once.
    # Only IDs and normalized tag keys are shared. Each request rechecks visibility.
    lock = current_app.extensions.setdefault('homepage_refresh_lock', Lock())
    with lock:
        cached = current_app.extensions.get('cards_homepage')
        hit = cached is not None and cached['key'] == key and time.monotonic() < cached['expires']
        sample = current_sample()
        if sample is not None:
            sample.cache_hit = hit
        if hit:
            return cached
        selection = _load_homepage_selection(featured_limit, tag_limit, slot)
        selection.update(key=key, expires=time.monotonic() + ttl)
        current_app.extensions['cards_homepage'] = selection
        return selection


def _rotating_ids(kind, key, eligible, limit, slot):
    """Pick a bounded group of IDs, wrapping at the end of the public list."""
    ranked = eligible.with_only_columns(
        key.label('item_id'), func.row_number().over(order_by=key).label('position'),
        func.count().over().label('total'),
    ).subquery()
    # Replace the whole group where possible. With three or fewer items,
    # change the order instead of showing the same item twice.
    step = case((ranked.c.total <= limit, 1), else_=limit)
    start = (slot * step) % ranked.c.total
    priority = (ranked.c.position - 1 + ranked.c.total - start) % ranked.c.total
    picks = db.select(ranked.c.item_id, priority.label('priority')).order_by(priority).limit(limit).subquery()
    return db.select(
        db.literal(kind).label('kind'), picks.c.item_id, db.cast(db.null(), db.String).label('tag'),
        picks.c.priority,
    )


def _visible_collection_decks():
    # Never count a private or suspended deck in a public collection preview.
    return db.select(CuratedCollectionDeck.deck_id).join(
        Deck, Deck.deck_id == CuratedCollectionDeck.deck_id,
    ).join(User, User.user_id == Deck.owned_by).where(
        CuratedCollectionDeck.collection_id == CuratedCollection.collection_id,
        Deck.is_public, ~Deck.is_suspended, User.is_active,
    ).correlate(CuratedCollection)


def _load_homepage_selection(featured_limit, tag_limit, slot):
    """Refresh all three rotations and tag rankings in one statement."""
    decks = db.select(Deck.deck_id).join(User, User.user_id == Deck.owned_by).where(
        Deck.is_public, Deck.is_featured, ~Deck.is_suspended, User.is_active,
    )
    quizzes = db.select(Quiz.quiz_id).join(User, User.user_id == Quiz.owned_by).where(
        Quiz.is_public, ~Quiz.is_suspended, User.is_active, Quiz.questions.any(),
    )
    collections = db.select(CuratedCollection.collection_id).join(
        User, User.user_id == CuratedCollection.owned_by,
    ).where(CuratedCollection.is_public, User.is_active, _visible_collection_decks().exists())

    count = func.count(DeckTag.deck_id)
    tags = db.select(
        DeckTag.tag_normalized, count.label('total'),
    ).join_from(DeckTag, Deck).join(User, User.user_id == Deck.owned_by).where(
        Deck.is_public, ~Deck.is_suspended, User.is_active,
    ).group_by(DeckTag.tag_normalized).order_by(count.desc(), DeckTag.tag_normalized).limit(tag_limit).subquery()

    rows = public_rows(_rotating_ids('decks', Deck.deck_id, decks, featured_limit, slot).union_all(
        _rotating_ids('quizzes', Quiz.quiz_id, quizzes, featured_limit, slot),
        _rotating_ids('collections', CuratedCollection.collection_id, collections, featured_limit, slot),
        db.select(db.literal('tags'), db.null(), tags.c.tag_normalized, -tags.c.total),
    ).order_by('priority', 'tag'))
    selection = {'decks': [], 'quizzes': [], 'collections': [], 'tags': {}}
    for row in rows:
        if row.kind == 'tags':
            selection['tags'][row.tag] = -row.priority
        else:
            selection[row.kind].append(row.item_id)
    return selection


def _homepage_previews(selection, user_id):
    """Return current public metadata and this visitor's bookmark state in one trip."""
    active = db.select(User.user_id).where(User.is_active)
    # All branches use the same columns so UNION ALL can return one small result.
    card_count, ratings, average, favorite = _preview_columns(user_id)
    # Include reorder eligibility in the existing query, without fetching each deck.
    decks = db.select(
        db.literal('deck').label('kind'), Deck.deck_id.label('item_id'), Deck.slug,
        Deck.description.label('title'), Deck.detailed_description.label('summary'),
        card_count.label('size'), ratings.label('ratings'), average.label('average'),
        favorite.label('saved'), Deck.sortable.label('sortable'), Deck.tags.label('tags'),
    ).outerjoin(DeckRating, DeckRating.deck_id == Deck.deck_id).where(
        Deck.deck_id.in_(selection['decks']), Deck.is_public, Deck.is_featured, ~Deck.is_suspended,
        Deck.owned_by.in_(active),
    ).group_by(Deck.deck_id)

    saved = db.literal(False)
    if user_id is not None:
        saved = db.select(QuizFavorite.quiz_id).where(
            QuizFavorite.user_id == user_id, QuizFavorite.quiz_id == Quiz.quiz_id,
        ).exists()
    questions = db.select(func.count()).where(QuizQuestion.quiz_id == Quiz.quiz_id).scalar_subquery()
    quizzes = db.select(
        db.literal('quiz'), Quiz.quiz_id, Quiz.slug, Quiz.title, func.substr(Quiz.description, 1, 180),
        questions, func.count(QuizRating.user_id), func.avg(QuizRating.rating), saved,
        db.literal(False), Quiz.tags,
    ).outerjoin(QuizRating, QuizRating.quiz_id == Quiz.quiz_id).where(
        Quiz.quiz_id.in_(selection['quizzes']), Quiz.is_public, ~Quiz.is_suspended, Quiz.owned_by.in_(active),
    ).group_by(Quiz.quiz_id)

    deck_count = _visible_collection_decks().with_only_columns(func.count()).scalar_subquery()
    # Collections use their own 1-5 star ratings, independent of deck ratings.
    collection_ratings = db.select(func.count(CollectionRating.user_id)).where(
        CollectionRating.collection_id == CuratedCollection.collection_id,
    ).correlate(CuratedCollection).scalar_subquery()
    collection_average = db.select(func.avg(CollectionRating.rating)).where(
        CollectionRating.collection_id == CuratedCollection.collection_id,
    ).correlate(CuratedCollection).scalar_subquery()
    collections = db.select(
        db.literal('collection'), CuratedCollection.collection_id, CuratedCollection.slug,
        CuratedCollection.title, func.substr(CuratedCollection.description, 1, 180),
        deck_count, collection_ratings, collection_average, db.literal(False),
        db.literal(False), CuratedCollection.tags,
    ).where(
        CuratedCollection.collection_id.in_(selection['collections']),
        CuratedCollection.is_public, CuratedCollection.owned_by.in_(active),
    )
    # Resolve tag spelling through a currently visible deck, even for a cached tag.
    tags = db.select(
        db.literal('tag'), db.null(), DeckTag.tag_normalized, func.min(DeckTag.tag_display),
        db.null(), db.null(), db.null(), db.null(), db.null(), db.literal(False),
        db.cast(db.null(), db.String),
    ).join_from(DeckTag, Deck).where(
        DeckTag.tag_normalized.in_(selection['tags'].keys()), Deck.is_public, ~Deck.is_suspended,
        Deck.owned_by.in_(active),
    ).group_by(DeckTag.tag_normalized)
    return public_rows(decks.union_all(quizzes, collections, tags))


def get_homepage_public_data(featured_limit=3, tag_limit=5, user_id=None):
    try:
        featured_limit = max(0, min(int(featured_limit), MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        featured_limit = 3
    try:
        tag_limit = max(0, min(int(tag_limit), MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        tag_limit = 5
    # All web processes switch together, even if the cache has time left.
    slot = int(time.time()) // FEATURED_INTERVAL
    selection = _homepage_selection(featured_limit, tag_limit, slot)
    decks, previews, quizzes, collections, labels = {}, {}, {}, {}, {}
    # Skip even the live read if the public library is entirely empty.
    has_content = any(selection[key] for key in ('decks', 'quizzes', 'collections', 'tags'))
    rows = _homepage_previews(selection, user_id) if has_content else []
    for row in rows:
        if row.kind == 'tag':
            labels[row.slug] = row.title
        elif row.kind == 'deck':
            previews[row.item_id] = _preview_values(row.size, row.ratings, row.average, row.saved)
            decks[row.item_id] = {
                'deck_id': row.item_id, 'slug': row.slug, 'description': row.title,
                'detailed_description': row.summary, 'card_count': previews[row.item_id]['card_count'],
                'is_featured': True, 'sortable': row.sortable, 'tags': row.tags or '',
            }
        elif row.size:
            # An empty quiz or collection can disappear between cache refreshes.
            item = dict(
                id=row.item_id, slug=row.slug, title=row.title, description=row.summary,
                count=row.size, tags=row.tags or '',
                rating_count=int(row.ratings or 0),
                average_rating=round(float(row.average or 0), 1),
            )
            if row.kind == 'quiz':
                item['is_favorite'] = bool(row.saved)
                quizzes[row.item_id] = item
            else:
                collections[row.item_id] = item

    # Keep rotation order. Replace missing selections on the next visit.
    def ordered(key, items):
        if len(items) != len(selection[key]):
            current_app.extensions.pop('cards_homepage', None)
        return [items[i] for i in selection[key] if i in items]

    tags = {key: {'tag': value, 'count': selection['tags'][key]} for key, value in labels.items()}
    return {
        'featured_decks': ordered('decks', decks),
        'featured_quizzes': ordered('quizzes', quizzes),
        'featured_collections': ordered('collections', collections),
        'featured_tags': ordered('tags', tags),
        'deck_preview_state': previews,
        'featured_until': (slot + 1) * FEATURED_INTERVAL,
    }


def get_deck(deck_id):
    return get_deck_with_content(deck_id)


def delete_deck(deck_id):
    deck = db.session.get(Deck, deck_id)
    if deck:
        db.session.delete(deck)
        db.session.commit()
        return True
    return False

def edit_deck(deck_id, description, sortable=False, is_public=False, is_featured=False, detailed_description=None, tags=None):
    deck = db.session.get(Deck, deck_id)
    if deck:
        description, detailed_description, tags = _validate_deck_metadata(description, detailed_description, tags)
        deck.description = description
        deck.sortable = sortable
        deck.is_public = is_public
        deck.is_featured = bool(is_public and is_featured)
        deck.detailed_description = detailed_description
        deck.tags = tags
        _replace_deck_tags(deck, tags)
        db.session.commit()
        return deck
    return None

# Search helpers.
def search_public_decks(query_text):
    if not query_text:
        return []

    # Plain-text fallback search.
    search_term = f"%{query_text}%"
    decks = Deck.query.filter(
        Deck.is_public == True,
        db.or_(
            Deck.description.ilike(search_term),
            Deck.detailed_description.ilike(search_term),
            Deck.tags.ilike(search_term)
        )
    ).order_by(Deck.deck_id.asc()).limit(MAX_PAGE_SIZE).all()
    return decks


def search_public_quizzes(query_text):
    if not query_text:
        return []

    search_term = f"%{query_text}%"
    quizzes = _attach_quiz_question_counts(
        _quiz_query_with_question_counts().filter(
            Quiz.is_public == True,
            db.or_(
                Quiz.title.ilike(search_term),
                Quiz.description.ilike(search_term),
                Quiz.tags.ilike(search_term)
            )
        ).order_by(Quiz.quiz_id.asc()).limit(MAX_PAGE_SIZE).all()
    )
    return quizzes


def _normalize_search_text(text):
    text = (text or '').lower()
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _tokenize_search_text(text):
    normalized = _normalize_search_text(text)
    if not normalized:
        return []
    return [token for token in normalized.split() if token]


def _build_fts_query(query_text):
    tokens = _tokenize_search_text(query_text)
    if not tokens:
        return '', []

    # Use OR plus prefix matching for broader recall.
    parts = []
    for token in tokens:
        safe_token = token.replace('"', '""')
        parts.append(f'"{safe_token}"')
        if len(safe_token) >= 3:
            parts.append(f'"{safe_token}"*')
    return ' OR '.join(parts), tokens


def _search_backend_name():
    # Reflect the SQLAlchemy engine dialect (e.g., sqlite, postgresql).
    return db.engine.dialect.name


def _is_sqlite_backend():
    # SQLite keeps the existing FTS5 implementation.
    return _search_backend_name() == 'sqlite'


def _is_postgres_backend():
    # Postgres uses tsvector-based full-text search.
    return _search_backend_name().startswith('postgresql')


def _ensure_content_fts_index():
    # Schema changes are migration-owned.  This is called only by the
    # explicit rebuild command, never by a search request or mutation.
    install_search_schema(db.session.connection())


def _rebuild_content_fts_index():
    _ensure_content_fts_index()
    if _is_sqlite_backend():
        db.session.execute(text("DELETE FROM public_content_fts"))
        db.session.execute(text("""
            INSERT INTO public_content_fts(item_type, item_id, title, description, tags)
            SELECT 'deck', CAST(deck_id AS TEXT), COALESCE(description, ''),
                   COALESCE(detailed_description, ''), COALESCE(tags, '')
            FROM deck WHERE is_public = 1
        """))
        db.session.execute(text("""
            INSERT INTO public_content_fts(item_type, item_id, title, description, tags)
            SELECT 'quiz', CAST(quiz_id AS TEXT), COALESCE(title, ''),
                   COALESCE(description, ''), COALESCE(tags, '')
            FROM quiz WHERE is_public = 1
        """))
    else:
        db.session.execute(text("DELETE FROM public_content_search"))
        db.session.execute(text("""
            INSERT INTO public_content_search
                (item_type, item_id, title, description, tags, search_vector)
            SELECT 'deck', deck_id, COALESCE(description, ''),
                   COALESCE(detailed_description, ''), COALESCE(tags, ''),
                   setweight(to_tsvector('english', COALESCE(description, '')), 'A') ||
                   setweight(to_tsvector('english', COALESCE(tags, '')), 'B') ||
                   setweight(to_tsvector('english', COALESCE(detailed_description, '')), 'C')
            FROM deck WHERE is_public
        """))
        db.session.execute(text("""
            INSERT INTO public_content_search
                (item_type, item_id, title, description, tags, search_vector)
            SELECT 'quiz', quiz_id, COALESCE(title, ''),
                   COALESCE(description, ''), COALESCE(tags, ''),
                   setweight(to_tsvector('english', COALESCE(title, '')), 'A') ||
                   setweight(to_tsvector('english', COALESCE(tags, '')), 'B') ||
                   setweight(to_tsvector('english', COALESCE(description, '')), 'C')
            FROM quiz WHERE is_public
        """))


def check_public_search_index(limit=100):
    """Return a bounded, read-only report of public search-index drift."""
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100

    dialect = _search_backend_name()
    if dialect == 'sqlite':
        table = 'public_content_fts'
        public_sql = 'is_public = 1'
        id_expression = 'CAST(i.item_id AS INTEGER)'
        deck_id_expression = 'CAST(d.deck_id AS TEXT)'
        quiz_id_expression = 'CAST(q.quiz_id AS TEXT)'
    elif dialect.startswith('postgresql'):
        table = 'public_content_search'
        public_sql = 'is_public'
        id_expression = 'i.item_id'
        deck_id_expression = 'd.deck_id'
        quiz_id_expression = 'q.quiz_id'
    else:
        raise RuntimeError(f'Unsupported search index database dialect: {dialect}')

    with db.engine.connect() as connection:
        try:
            expected_count = connection.execute(text(f"""
                SELECT
                    (SELECT COUNT(*) FROM deck WHERE {public_sql}) +
                    (SELECT COUNT(*) FROM quiz WHERE {public_sql})
            """)).scalar_one()
        except Exception:
            return {
                'backend': dialect,
                'content_schema_available': False,
                'index_available': False,
                'expected_count': 0,
                'actual_count': 0,
                'missing_count': 0,
                'orphan_count': 0,
                'stale_count': 0,
                'duplicate_count': 0,
                'sample_limit': limit,
                'missing': [],
                'orphan': [],
                'stale': [],
            }
        try:
            actual_count = connection.execute(
                text(f'SELECT COUNT(*) FROM {table}')
            ).scalar_one()
        except Exception:
            return {
                'backend': dialect,
                'content_schema_available': True,
                'index_available': False,
                'expected_count': int(expected_count),
                'actual_count': 0,
                'missing_count': int(expected_count),
                'orphan_count': 0,
                'stale_count': 0,
                'sample_limit': limit,
                'duplicate_count': 0,
                'missing': [],
                'orphan': [],
                'stale': [],
            }

        duplicate_count = connection.execute(text(f"""
            SELECT COUNT(*) - COUNT(DISTINCT item_type || ':' || item_id)
            FROM {table}
        """)).scalar_one()

        orphan_count = connection.execute(text(f"""
            SELECT COUNT(*) FROM {table} i
            WHERE (i.item_type = 'deck' AND NOT EXISTS (
                SELECT 1 FROM deck d
                WHERE d.{public_sql} AND {id_expression} = {deck_id_expression}
            ))
            OR (i.item_type = 'quiz' AND NOT EXISTS (
                SELECT 1 FROM quiz q
                WHERE q.{public_sql} AND {id_expression} = {quiz_id_expression}
            ))
            OR i.item_type NOT IN ('deck', 'quiz')
        """)).scalar_one()
        missing_count = connection.execute(text(f"""
            SELECT
                (SELECT COUNT(*) FROM deck d
                 WHERE d.{public_sql} AND NOT EXISTS (
                    SELECT 1 FROM {table} i
                    WHERE i.item_type = 'deck' AND i.item_id = {deck_id_expression}
                 )) +
                (SELECT COUNT(*) FROM quiz q
                 WHERE q.{public_sql} AND NOT EXISTS (
                    SELECT 1 FROM {table} i
                    WHERE i.item_type = 'quiz' AND i.item_id = {quiz_id_expression}
                 ))
        """)).scalar_one()
        stale_count = connection.execute(text(f"""
            SELECT
                (SELECT COUNT(*) FROM {table} i JOIN deck d
                 ON i.item_type = 'deck' AND i.item_id = {deck_id_expression}
                 WHERE d.{public_sql} AND (
                    i.title <> COALESCE(d.description, '') OR
                    i.description <> COALESCE(d.detailed_description, '') OR
                    i.tags <> COALESCE(d.tags, '')
                 )) +
                (SELECT COUNT(*) FROM {table} i JOIN quiz q
                 ON i.item_type = 'quiz' AND i.item_id = {quiz_id_expression}
                 WHERE q.{public_sql} AND (
                    i.title <> COALESCE(q.title, '') OR
                    i.description <> COALESCE(q.description, '') OR
                    i.tags <> COALESCE(q.tags, '')
                 ))
        """)).scalar_one()

        missing = [
            dict(row)
            for row in connection.execute(text(f"""
                SELECT 'deck' AS item_type, d.deck_id AS item_id
                FROM deck d
                WHERE d.{public_sql} AND NOT EXISTS (
                    SELECT 1 FROM {table} i
                    WHERE i.item_type = 'deck' AND i.item_id = {deck_id_expression}
                )
                UNION ALL
                SELECT 'quiz' AS item_type, q.quiz_id AS item_id
                FROM quiz q
                WHERE q.{public_sql} AND NOT EXISTS (
                    SELECT 1 FROM {table} i
                    WHERE i.item_type = 'quiz' AND i.item_id = {quiz_id_expression}
                )
                LIMIT :limit
            """), {'limit': limit}).mappings()
        ]
        orphan = [
            dict(row)
            for row in connection.execute(text(f"""
                SELECT i.item_type, i.item_id
                FROM {table} i
                WHERE (i.item_type = 'deck' AND NOT EXISTS (
                    SELECT 1 FROM deck d
                    WHERE d.{public_sql} AND {id_expression} = {deck_id_expression}
                ))
                OR (i.item_type = 'quiz' AND NOT EXISTS (
                    SELECT 1 FROM quiz q
                    WHERE q.{public_sql} AND {id_expression} = {quiz_id_expression}
                ))
                OR i.item_type NOT IN ('deck', 'quiz')
                LIMIT :limit
            """), {'limit': limit}).mappings()
        ]
        stale = [
            dict(row)
            for row in connection.execute(text(f"""
                SELECT i.item_type, i.item_id
                FROM {table} i JOIN deck d
                ON i.item_type = 'deck' AND i.item_id = {deck_id_expression}
                WHERE d.{public_sql} AND (
                    i.title <> COALESCE(d.description, '') OR
                    i.description <> COALESCE(d.detailed_description, '') OR
                    i.tags <> COALESCE(d.tags, '')
                )
                UNION ALL
                SELECT i.item_type, i.item_id
                FROM {table} i JOIN quiz q
                ON i.item_type = 'quiz' AND i.item_id = {quiz_id_expression}
                WHERE q.{public_sql} AND (
                    i.title <> COALESCE(q.title, '') OR
                    i.description <> COALESCE(q.description, '') OR
                    i.tags <> COALESCE(q.tags, '')
                )
                LIMIT :limit
            """), {'limit': limit}).mappings()
        ]

    return {
        'backend': dialect,
        'content_schema_available': True,
        'index_available': True,
        'expected_count': int(expected_count),
        'actual_count': int(actual_count),
        'missing_count': int(missing_count),
        'orphan_count': int(orphan_count),
        'stale_count': int(stale_count),
        'duplicate_count': int(duplicate_count),
        'sample_limit': limit,
        'missing': missing,
        'orphan': orphan,
        'stale': stale,
    }


def _normalize_search_filters(kind, order, sort, tag):
    kind = str(kind or 'all').strip().lower()
    if kind not in ('all', 'decks', 'quizzes', 'collections'):
        kind = 'all'
    order = str(order or 'all').strip().lower()
    if order not in ('all', 'ordered', 'unordered'):
        order = 'all'
    sort = str(sort or 'relevance').strip().lower()
    if sort not in ('relevance', 'rating_desc', 'rating_asc', 'size_desc', 'size_asc'):
        sort = 'relevance'
    tag = str(tag or '').strip()
    if ',' in tag:
        raise ValueError('Tag filter must be a single tag.')
    return kind, order, sort, tag


def _selected_search_kinds(kind, order):
    # A specific deck-order filter excludes quizzes and collections.
    if order in ('ordered', 'unordered'):
        return {'decks'} if kind in ('all', 'decks') else set()
    if kind == 'all':
        return {'decks', 'quizzes', 'collections'}
    return {
        'decks': {'decks'},
        'quizzes': {'quizzes'},
        'collections': {'collections'},
    }[kind]


def _tag_match_condition(column, tag):
    """Match one trimmed tag token against a comma-delimited tags column."""
    raw_tag = (tag or '').strip()
    if ',' in raw_tag:
        raise ValueError('Tag filter must be a single tag.')
    normalized_tag = re.sub(r'[\t\n\r]', ' ', raw_tag).lower()
    if not normalized_tag:
        return None
    normalized_column = func.lower(func.coalesce(column, ''))
    for whitespace in ('\t', '\n', '\r'):
        normalized_column = func.replace(normalized_column, whitespace, ' ')
    # Trim any length of spaces around commas using shared SQL functions.
    for width in (256, 128, 64, 32, 16, 8, 4, 2, 1):
        spaces = ' ' * width
        normalized_column = func.replace(normalized_column, ',' + spaces, ',')
        normalized_column = func.replace(normalized_column, spaces + ',', ',')
    normalized_column = func.ltrim(func.rtrim(normalized_column, ' '), ' ')
    escaped = normalized_tag.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    padded = db.literal(',') + normalized_column + db.literal(',')
    return padded.like(f'%,{escaped},%', escape='\\')


def _collection_text_condition(query_tokens):
    if not query_tokens:
        return None
    terms = [f'%{token}%' for token in query_tokens]
    columns = (CuratedCollection.title, CuratedCollection.description, CuratedCollection.tags)
    return or_(*[column.ilike(term) for term in terms for column in columns])


def _fallback_text_condition(query_text, columns):
    term = f'%{query_text}%'
    return or_(*[column.ilike(term) for column in columns])


def _search_ranking_cte(query_text, fts_query):
    # Only the ranking syntax differs. Higher scores sort first on both backends.
    if _is_sqlite_backend():
        ranking = text("""
            SELECT item_type, CAST(item_id AS INTEGER) AS item_id,
                   -bm25(public_content_fts, 1.0, 0.7, 0.9) AS score
            FROM public_content_fts WHERE public_content_fts MATCH :term
        """).bindparams(term=fts_query)
    else:
        ranking = text("""
            SELECT item_type, item_id,
                   ts_rank_cd(search_vector, websearch_to_tsquery('english', :term)) AS score
            FROM public_content_search
            WHERE search_vector @@ websearch_to_tsquery('english', :term)
        """).bindparams(term=query_text)
    return ranking.columns(
        item_type=db.String, item_id=db.Integer, score=db.Float,
    ).cte('hits')


def _search_size_aggregate(id_column, count_column):
    return db.select(
        id_column.label('item_id'),
        func.count(count_column).label('sort_size'),
    ).group_by(id_column).subquery()


def _search_rating_aggregate(id_column, rating_column):
    return db.select(
        id_column.label('item_id'),
        func.count(rating_column).label('sort_count'),
        func.avg(rating_column).label('sort_average'),
    ).group_by(id_column).subquery()


def _search_collection_size_aggregate():
    # Count only publicly visible decks that have an active owner.
    return db.select(
        CuratedCollectionDeck.collection_id.label('item_id'),
        func.count(distinct(CuratedCollectionDeck.deck_id)).label('sort_size'),
    ).select_from(CuratedCollectionDeck).join(
        Deck, Deck.deck_id == CuratedCollectionDeck.deck_id,
    ).join(
        User, User.user_id == Deck.owned_by,
    ).where(
        Deck.is_public.is_(True),
        Deck.is_suspended.is_(False),
        User.is_active.is_(True),
    ).group_by(CuratedCollectionDeck.collection_id).subquery()


def _deck_search_branch(query_text, user_id, order, tag, hits, sort='relevance'):
    score = (hits.c.score if hits is not None
             else db.cast(db.literal(0.0), db.Float))
    columns = [
        db.literal('deck').label('kind'),
        Deck.deck_id.label('item_id'),
        db.literal(0).label('kind_rank'),
        score.label('score'),
    ]
    if hits is not None:
        query = db.select(*columns).select_from(hits).join(
            Deck, Deck.deck_id == hits.c.item_id,
        ).where(hits.c.item_type == 'deck')
    else:
        query = db.select(*columns).select_from(Deck)
    query = query.join(User, User.user_id == Deck.owned_by).where(
        Deck.is_public.is_(True), Deck.is_suspended.is_(False), User.is_active.is_(True),
    )
    if hits is None and query_text:
        query = query.where(_fallback_text_condition(
            query_text, (Deck.description, Deck.detailed_description, Deck.tags),
        ))
    if order == 'ordered':
        query = query.where(Deck.sortable.is_(True))
    elif order == 'unordered':
        query = query.where(Deck.sortable.is_(False))
    tag_condition = _tag_match_condition(Deck.tags, tag)
    if tag_condition is not None:
        query = query.where(tag_condition)
    if sort in ('size_desc', 'size_asc'):
        sizes = _search_size_aggregate(Card.deck_id, Card.card_id)
        query = query.outerjoin(
            sizes, sizes.c.item_id == Deck.deck_id,
        ).add_columns(func.coalesce(sizes.c.sort_size, 0).label('sort_size'))
    elif sort in ('rating_desc', 'rating_asc'):
        ratings = _search_rating_aggregate(DeckRating.deck_id, DeckRating.rating)
        query = query.outerjoin(
            ratings, ratings.c.item_id == Deck.deck_id,
        ).add_columns(
            func.coalesce(ratings.c.sort_count, 0).label('sort_count'),
            ratings.c.sort_average.label('sort_average'),
        )
    return query


def _quiz_search_branch(query_text, order, tag, hits, user_id=None, sort='relevance'):
    score = (hits.c.score if hits is not None
             else db.cast(db.literal(0.0), db.Float))
    columns = [
        db.literal('quiz').label('kind'),
        Quiz.quiz_id.label('item_id'),
        db.literal(1).label('kind_rank'),
        score.label('score'),
    ]
    if hits is not None:
        query = db.select(*columns).select_from(hits).join(
            Quiz, Quiz.quiz_id == hits.c.item_id,
        ).where(hits.c.item_type == 'quiz')
    else:
        query = db.select(*columns).select_from(Quiz)
    query = query.join(User, User.user_id == Quiz.owned_by).where(
        Quiz.is_public.is_(True), Quiz.is_suspended.is_(False), User.is_active.is_(True),
    )
    if hits is None and query_text:
        query = query.where(_fallback_text_condition(
            query_text, (Quiz.title, Quiz.description, Quiz.tags),
        ))
    tag_condition = _tag_match_condition(Quiz.tags, tag)
    if tag_condition is not None:
        query = query.where(tag_condition)
    if sort in ('size_desc', 'size_asc'):
        sizes = _search_size_aggregate(QuizQuestion.quiz_id, QuizQuestion.question_id)
        query = query.outerjoin(
            sizes, sizes.c.item_id == Quiz.quiz_id,
        ).add_columns(func.coalesce(sizes.c.sort_size, 0).label('sort_size'))
    elif sort in ('rating_desc', 'rating_asc'):
        ratings = _search_rating_aggregate(QuizRating.quiz_id, QuizRating.rating)
        query = query.outerjoin(
            ratings, ratings.c.item_id == Quiz.quiz_id,
        ).add_columns(
            func.coalesce(ratings.c.sort_count, 0).label('sort_count'),
            ratings.c.sort_average.label('sort_average'),
        )
    return query


def _collection_search_branch(query_text, query_tokens, tag, sort='relevance'):
    columns = [
        db.literal('collection').label('kind'),
        CuratedCollection.collection_id.label('item_id'),
        db.literal(2).label('kind_rank'),
        db.cast(db.literal(0.0), db.Float).label('score'),
    ]
    query = db.select(*columns).select_from(CuratedCollection).join(
        User, User.user_id == CuratedCollection.owned_by,
    ).where(
        CuratedCollection.is_public.is_(True), User.is_active.is_(True),
    )
    if query_text and query_tokens:
        condition = _collection_text_condition(query_tokens)
        if condition is not None:
            query = query.where(condition)
    tag_condition = _tag_match_condition(CuratedCollection.tags, tag)
    if tag_condition is not None:
        query = query.where(tag_condition)
    if sort in ('size_desc', 'size_asc'):
        sizes = _search_collection_size_aggregate()
        query = query.outerjoin(
            sizes, sizes.c.item_id == CuratedCollection.collection_id,
        ).add_columns(func.coalesce(sizes.c.sort_size, 0).label('sort_size'))
    elif sort in ('rating_desc', 'rating_asc'):
        ratings = _search_rating_aggregate(
            CollectionRating.collection_id, CollectionRating.rating,
        )
        query = query.outerjoin(
            ratings, ratings.c.item_id == CuratedCollection.collection_id,
        ).add_columns(
            func.coalesce(ratings.c.sort_count, 0).label('sort_count'),
            ratings.c.sort_average.label('sort_average'),
        )
    return query


def _bounded_search_page(value, fallback=1):
    try:
        page = int(value)
    except (TypeError, ValueError):
        page = fallback
    return min(max(1, page), MAX_SEARCH_PAGE)


def _search_section_pages(page=1, deck_page=None, quiz_page=None, collection_page=None):
    fallback = _bounded_search_page(page)
    return {
        'decks': _bounded_search_page(deck_page if deck_page is not None else fallback),
        'quizzes': _bounded_search_page(quiz_page if quiz_page is not None else fallback),
        'collections': _bounded_search_page(
            collection_page if collection_page is not None else fallback,
        ),
    }


def _slice_search_rows(rows, limit, section_pages):
    grouped = {'decks': [], 'quizzes': [], 'collections': []}
    for row in rows:
        if row.kind == 'deck':
            grouped['decks'].append(row)
        elif row.kind == 'quiz':
            grouped['quizzes'].append(row)
        else:
            grouped['collections'].append(row)
    page_rows = {}
    has_next = {}
    totals = {}
    for section, values in grouped.items():
        values.sort(key=lambda row: getattr(row, 'section_row', 0))
        totals[section] = int(values[0].section_total or 0) if values else 0
        offset = (section_pages[section] - 1) * limit
        page_rows[section] = [
            row for row in values if row.section_row > offset
        ][:limit]
        has_next[section] = bool(totals[section] > offset + limit)
    return page_rows, has_next, totals


def _build_search_statement(query_text, fts_query, query_tokens, user_id, limit,
                            kind, order, sort, tag, section_pages, *, use_fts):
    kinds = _selected_search_kinds(kind, order)
    if not kinds:
        return None
    hits = None
    if use_fts and query_text and kinds & {'decks', 'quizzes'}:
        hits = _search_ranking_cte(query_text, fts_query)

    branches = []
    if 'decks' in kinds:
        branches.append(
            _deck_search_branch(query_text, user_id, order, tag, hits, sort)
        )
    if 'quizzes' in kinds:
        branches.append(
            _quiz_search_branch(query_text, order, tag, hits, user_id, sort)
        )
    if 'collections' in kinds:
        branches.append(
            _collection_search_branch(query_text, query_tokens, tag, sort)
        )

    combined = branches[0].union_all(*branches[1:]) if len(branches) > 1 else branches[0]
    rows = combined.subquery('search_rows')
    if sort == 'rating_desc':
        ordering = (
            case((rows.c.sort_count > 0, 0), else_=1).asc(),
            rows.c.sort_average.desc(), rows.c.kind_rank.asc(), rows.c.item_id.asc(),
        )
    elif sort == 'rating_asc':
        ordering = (
            case((rows.c.sort_count > 0, 0), else_=1).asc(),
            rows.c.sort_average.asc(), rows.c.kind_rank.asc(), rows.c.item_id.asc(),
        )
    elif sort == 'size_desc':
        ordering = (
            rows.c.sort_size.desc(), rows.c.kind_rank.asc(), rows.c.item_id.asc(),
        )
    elif sort == 'size_asc':
        ordering = (
            rows.c.sort_size.asc(), rows.c.kind_rank.asc(), rows.c.item_id.asc(),
        )
    else:
        # Preserve the original FTS score ordering and deck-before-quiz tiebreak.
        ordering = (
            rows.c.score.desc(), rows.c.kind_rank.asc(), rows.c.item_id.asc(),
        )
    # Rank and total only the narrow match rows before loading preview metadata.
    ranked = db.select(
        rows,
        func.row_number().over(
            partition_by=rows.c.kind,
            order_by=ordering,
        ).label('section_row'),
        func.count().over(partition_by=rows.c.kind).label('section_total'),
    ).subquery('search_numbered')
    page_conditions = []
    for section, row_kind in (
        ('decks', 'deck'), ('quizzes', 'quiz'), ('collections', 'collection'),
    ):
        if section not in kinds:
            continue
        page = _bounded_search_page(section_pages.get(section, 1))
        offset = (page - 1) * limit
        page_conditions.append(and_(
            ranked.c.kind == row_kind,
            or_(
                and_(
                    ranked.c.section_row > offset,
                    ranked.c.section_row <= offset + limit,
                ),
                # Keep the total available when an out-of-range page has no rows.
                ranked.c.section_row == 1,
            ),
        ))
    if not page_conditions:
        return None
    selected = db.select(ranked).where(or_(*page_conditions)).subquery(
        'search_selected',
    )
    return _search_result_statement(selected, user_id, kinds)


def _search_result_statement(selected, user_id, kinds):
    # Attach preview metadata only for the selected page rows, and only for
    # the result kinds that were actually requested.
    slug_columns = []
    owner_columns = []
    headline_columns = []
    summary_columns = []
    tags_columns = []
    size_pairs = []
    rating_count_pairs = []
    average_rating_pairs = []

    if 'decks' in kinds:
        deck_cards = db.select(func.count(Card.card_id)).where(
            Card.deck_id == Deck.deck_id,
        ).correlate(Deck).scalar_subquery()
        deck_rating_count = db.select(func.count(DeckRating.user_id)).where(
            DeckRating.deck_id == Deck.deck_id,
        ).correlate(Deck).scalar_subquery()
        deck_average_rating = db.select(func.avg(DeckRating.rating)).where(
            DeckRating.deck_id == Deck.deck_id,
        ).correlate(Deck).scalar_subquery()
        slug_columns.append(Deck.slug)
        owner_columns.append(Deck.owned_by)
        headline_columns.append(Deck.description)
        summary_columns.append(Deck.detailed_description)
        tags_columns.append(Deck.tags)
        size_pairs.append((selected.c.kind == 'deck', deck_cards))
        rating_count_pairs.append((selected.c.kind == 'deck', deck_rating_count))
        average_rating_pairs.append((selected.c.kind == 'deck', deck_average_rating))

    if 'quizzes' in kinds:
        quiz_questions = db.select(func.count(QuizQuestion.question_id)).where(
            QuizQuestion.quiz_id == Quiz.quiz_id,
        ).correlate(Quiz).scalar_subquery()
        quiz_rating_count = db.select(func.count(QuizRating.user_id)).where(
            QuizRating.quiz_id == Quiz.quiz_id,
        ).correlate(Quiz).scalar_subquery()
        quiz_average_rating = db.select(func.avg(QuizRating.rating)).where(
            QuizRating.quiz_id == Quiz.quiz_id,
        ).correlate(Quiz).scalar_subquery()
        slug_columns.append(Quiz.slug)
        owner_columns.append(Quiz.owned_by)
        headline_columns.append(Quiz.title)
        summary_columns.append(Quiz.description)
        tags_columns.append(Quiz.tags)
        size_pairs.append((selected.c.kind == 'quiz', quiz_questions))
        rating_count_pairs.append((selected.c.kind == 'quiz', quiz_rating_count))
        average_rating_pairs.append((selected.c.kind == 'quiz', quiz_average_rating))

    if 'collections' in kinds:
        collection_decks = db.select(
            func.count(distinct(CuratedCollectionDeck.deck_id)),
        ).select_from(CuratedCollectionDeck).join(
            Deck, Deck.deck_id == CuratedCollectionDeck.deck_id,
        ).join(
            User, User.user_id == Deck.owned_by,
        ).where(
            CuratedCollectionDeck.collection_id == CuratedCollection.collection_id,
            Deck.is_public.is_(True), Deck.is_suspended.is_(False), User.is_active.is_(True),
        ).correlate(CuratedCollection).scalar_subquery()
        collection_rating_count = db.select(func.count(CollectionRating.user_id)).where(
            CollectionRating.collection_id == CuratedCollection.collection_id,
        ).correlate(CuratedCollection).scalar_subquery()
        collection_average_rating = db.select(func.avg(CollectionRating.rating)).where(
            CollectionRating.collection_id == CuratedCollection.collection_id,
        ).correlate(CuratedCollection).scalar_subquery()
        slug_columns.append(CuratedCollection.slug)
        owner_columns.append(CuratedCollection.owned_by)
        headline_columns.append(CuratedCollection.title)
        summary_columns.append(CuratedCollection.description)
        tags_columns.append(CuratedCollection.tags)
        size_pairs.append((selected.c.kind == 'collection', collection_decks))
        rating_count_pairs.append(
            (selected.c.kind == 'collection', collection_rating_count),
        )
        average_rating_pairs.append(
            (selected.c.kind == 'collection', collection_average_rating),
        )

    def combined(columns, label):
        if len(columns) == 1:
            return columns[0].label(label)
        return func.coalesce(*columns).label(label)

    def kind_value(pairs):
        if len(pairs) == 1:
            return pairs[0][1]
        return case(*pairs)

    if user_id is not None:
        saved_conditions = []
        if 'decks' in kinds:
            deck_saved = db.select(DeckFavorite.deck_id).where(
                DeckFavorite.deck_id == Deck.deck_id,
                DeckFavorite.user_id == user_id,
            ).correlate(Deck).exists()
            saved_conditions.append(and_(selected.c.kind == 'deck', deck_saved))
        if 'quizzes' in kinds:
            quiz_saved = db.select(QuizFavorite.quiz_id).where(
                QuizFavorite.quiz_id == Quiz.quiz_id,
                QuizFavorite.user_id == user_id,
            ).correlate(Quiz).exists()
            saved_conditions.append(and_(selected.c.kind == 'quiz', quiz_saved))
        if not saved_conditions:
            saved = db.literal(False).label('saved')
        elif len(saved_conditions) == 1:
            saved = saved_conditions[0].label('saved')
        else:
            saved = or_(*saved_conditions).label('saved')
    else:
        saved = db.literal(False).label('saved')

    sortable = (
        Deck.sortable if 'decks' in kinds else db.cast(db.null(), db.Boolean)
    ).label('sortable')
    query = db.select(
        selected.c.kind,
        selected.c.item_id,
        selected.c.kind_rank,
        selected.c.score,
        selected.c.section_row,
        selected.c.section_total,
        combined(slug_columns, 'slug'),
        combined(owner_columns, 'owned_by'),
        combined(headline_columns, 'headline'),
        combined(summary_columns, 'summary'),
        combined(tags_columns, 'tags'),
        sortable,
        kind_value(size_pairs).label('size'),
        kind_value(rating_count_pairs).label('rating_count'),
        kind_value(average_rating_pairs).label('average_rating'),
        saved,
    ).select_from(selected)
    if 'decks' in kinds:
        query = query.outerjoin(
            Deck,
            and_(selected.c.kind == 'deck', Deck.deck_id == selected.c.item_id),
        )
    if 'quizzes' in kinds:
        query = query.outerjoin(
            Quiz,
            and_(selected.c.kind == 'quiz', Quiz.quiz_id == selected.c.item_id),
        )
    if 'collections' in kinds:
        query = query.outerjoin(
            CuratedCollection,
            and_(
                selected.c.kind == 'collection',
                CuratedCollection.collection_id == selected.c.item_id,
            ),
        )
    return query.order_by(
        selected.c.kind_rank.asc(),
        selected.c.section_row.asc(),
    )


def _fallback_search_public_content(query_text, limit=SEARCH_SECTION_PAGE_SIZE, offset=0,
                                    *, kind='all', order='all', sort='relevance', tag='',
                                    user_id=None, _rows_only=False, section_pages=None):
    kind, order, sort, tag = _normalize_search_filters(kind, order, sort, tag)
    _, limit = _bounded_page(1, limit)
    if section_pages is None:
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0
        section_pages = _search_section_pages((offset // limit) + 1)
    query_text = (query_text or '').strip()
    query_tokens = _tokenize_search_text(query_text) if query_text else []
    statement = _build_search_statement(
        query_text, '', query_tokens, user_id, limit,
        kind, order, sort, tag, section_pages, use_fts=False,
    )
    rows = public_rows(statement) if statement is not None else []
    if _rows_only:
        return rows
    page_rows, section_has_next, _ = _slice_search_rows(rows, limit, section_pages)

    # Keep the legacy direct-call contract for existing internal callers.
    decks, quizzes = [], []
    for row in page_rows['decks']:
        decks.append(SimpleNamespace(
            deck_id=row.item_id, slug=row.slug, owned_by=row.owned_by,
            description=row.headline, detailed_description=row.summary,
            tags=row.tags, sortable=bool(row.sortable), is_public=True,
            card_count=int(row.size or 0),
            rating_count=int(row.rating_count or 0),
            average_rating=round(float(row.average_rating or 0), 1),
        ))
    for row in page_rows['quizzes']:
        quizzes.append(SimpleNamespace(
            quiz_id=row.item_id, slug=row.slug, owned_by=row.owned_by,
            title=row.headline, description=row.summary, tags=row.tags,
            is_public=True, question_count=int(row.size or 0),
            rating_count=int(row.rating_count or 0),
            average_rating=round(float(row.average_rating or 0), 1),
            is_favorite=bool(row.saved),
        ))
    return decks, quizzes, any(section_has_next.values())


def _public_deck_favorite_ids(deck_ids, user_id):
    if user_id is None or not deck_ids:
        return set()
    return {
        deck_id for deck_id, in db.session.query(DeckFavorite.deck_id).filter(
            DeckFavorite.user_id == user_id,
            DeckFavorite.deck_id.in_(deck_ids),
        ).all()
    }


def _preview_columns(user_id):
    # Count cards separately so a deck with many ratings never builds a
    # cards-by-ratings product. Bookmark membership uses the composite key.
    card_count = db.select(func.count(Card.card_id)).where(Card.deck_id == Deck.deck_id).scalar_subquery()
    favorite = db.literal(False)
    if user_id is not None:
        favorite = db.select(DeckFavorite.deck_id).where(
            DeckFavorite.user_id == user_id, DeckFavorite.deck_id == Deck.deck_id,
        ).exists()
    return card_count, func.count(DeckRating.user_id), func.avg(DeckRating.rating), favorite


def _preview_values(cards, ratings, average, saved):
    return {
        'card_count': int(cards), 'rating_count': int(ratings),
        'average_rating': round(float(average or 0), 1), 'is_favorite': bool(saved),
    }


def get_public_deck_preview_state(deck_ids, user_id=None, *, include_ratings=True):
    """Return card, rating, and bookmark state with a fixed query count."""
    deck_ids = list(dict.fromkeys(
        int(deck_id) for deck_id in deck_ids if deck_id is not None
    ))
    if not deck_ids:
        return {}
    if not include_ratings:
        # Share-link previews for private decks may show size but never ratings.
        card_count = db.select(func.count(Card.card_id)).where(
            Card.deck_id == Deck.deck_id,
        ).correlate(Deck).scalar_subquery()
        favorite = db.literal(False)
        if user_id is not None:
            favorite = db.select(DeckFavorite.deck_id).where(
                DeckFavorite.user_id == user_id, DeckFavorite.deck_id == Deck.deck_id,
            ).correlate(Deck).exists()
        rows = db.session.query(
            Deck.deck_id, card_count, favorite,
        ).filter(Deck.deck_id.in_(deck_ids)).all()
        return {
            row[0]: {
                'card_count': int(row[1] or 0),
                'rating_count': 0,
                'average_rating': 0.0,
                'is_favorite': bool(row[2]),
            }
            for row in rows
        }

    rows = db.session.query(
        Deck.deck_id, *_preview_columns(user_id),
    ).outerjoin(DeckRating, DeckRating.deck_id == Deck.deck_id).filter(
        Deck.deck_id.in_(deck_ids),
    ).group_by(Deck.deck_id).all()
    return {row.deck_id: _preview_values(*row[1:]) for row in rows}


def get_public_quiz_preview_state(quiz_ids, user_id=None, *, include_ratings=True):
    """Return question, rating, and bookmark state for quiz previews in one query."""
    quiz_ids = list(dict.fromkeys(
        int(quiz_id) for quiz_id in quiz_ids if quiz_id is not None
    ))
    if not quiz_ids:
        return {}
    questions = db.select(func.count(QuizQuestion.question_id)).where(
        QuizQuestion.quiz_id == Quiz.quiz_id,
    ).correlate(Quiz).scalar_subquery()
    saved = db.literal(False)
    if user_id is not None:
        saved = db.select(QuizFavorite.quiz_id).where(
            QuizFavorite.quiz_id == Quiz.quiz_id,
            QuizFavorite.user_id == user_id,
        ).correlate(Quiz).exists()
    if not include_ratings:
        # Share-link previews for private quizzes may show size but never ratings.
        rows = db.session.query(
            Quiz.quiz_id, questions, saved,
        ).filter(Quiz.quiz_id.in_(quiz_ids)).all()
        return {
            row[0]: {
                'question_count': int(row[1] or 0),
                'rating_count': 0,
                'average_rating': 0.0,
                'is_favorite': bool(row[2]),
            }
            for row in rows
        }
    ratings = db.select(func.count(QuizRating.user_id)).where(
        QuizRating.quiz_id == Quiz.quiz_id,
    ).correlate(Quiz).scalar_subquery()
    average = db.select(func.avg(QuizRating.rating)).where(
        QuizRating.quiz_id == Quiz.quiz_id,
    ).correlate(Quiz).scalar_subquery()
    rows = db.session.query(
        Quiz.quiz_id, questions, ratings, average, saved,
    ).filter(Quiz.quiz_id.in_(quiz_ids)).all()
    return {
        row[0]: {
            'question_count': int(row[1] or 0),
            'rating_count': int(row[2] or 0),
            'average_rating': round(float(row[3] or 0), 1),
            'is_favorite': bool(row[4]),
        }
        for row in rows
    }


def get_collection_preview_state(collection_ids, public_only=True):
    """Return deck totals and independent star ratings for collection previews."""
    collection_ids = list(dict.fromkeys(
        int(collection_id) for collection_id in collection_ids if collection_id is not None
    ))
    if not collection_ids:
        return {}
    if public_only:
        deck_count = _visible_collection_decks().with_only_columns(
            func.count(),
        ).correlate(CuratedCollection).scalar_subquery()
    else:
        deck_count = db.select(func.count(CuratedCollectionDeck.deck_id)).where(
            CuratedCollectionDeck.collection_id == CuratedCollection.collection_id,
        ).correlate(CuratedCollection).scalar_subquery()
    ratings = db.select(func.count(CollectionRating.user_id)).where(
        CollectionRating.collection_id == CuratedCollection.collection_id,
    ).correlate(CuratedCollection).scalar_subquery()
    average = db.select(func.avg(CollectionRating.rating)).where(
        CollectionRating.collection_id == CuratedCollection.collection_id,
    ).correlate(CuratedCollection).scalar_subquery()
    rows = db.session.query(
        CuratedCollection.collection_id, deck_count, ratings, average,
    ).filter(CuratedCollection.collection_id.in_(collection_ids)).all()
    return {
        row[0]: {
            'deck_count': int(row[1] or 0),
            'rating_count': int(row[2] or 0),
            'average_rating': round(float(row[3] or 0), 1),
        }
        for row in rows
    }


def _enrich_public_deck_community_state(deck_results, user_id=None):
    """Attach shared preview state to serialized public search results."""
    if deck_results and all(
        'rating_count' in deck and 'average_rating' in deck for deck in deck_results
    ):
        favorite_ids = _public_deck_favorite_ids(
            [deck['deck_id'] for deck in deck_results], user_id,
        )
        for deck in deck_results:
            deck['is_favorite'] = deck['deck_id'] in favorite_ids
        return

    state = get_public_deck_preview_state(
        (deck['deck_id'] for deck in deck_results), user_id,
    )

    for deck in deck_results:
        deck.update(state.get(deck['deck_id'], {
            'card_count': int(deck.get('card_count') or 0),
            'rating_count': 0,
            'average_rating': 0.0,
            'is_favorite': False,
        }))


def _empty_search_result(limit, section_pages, query_tokens=None):
    section_pagination = {
        section: _search_pagination(
            section_pages[section], limit, False, total=0,
        )
        for section in ('decks', 'quizzes', 'collections')
    }
    return {
        'decks': [], 'quizzes': [], 'collections': [],
        'has_exact_match': False,
        'query_tokens': query_tokens or [],
        'expanded_tokens': [],
        'pagination': section_pagination['decks'],
        'section_pagination': section_pagination,
        'totals': {
            section: 0 for section in ('decks', 'quizzes', 'collections')
        },
    }


def search_public_content(query_text, limit=SEARCH_SECTION_PAGE_SIZE, page=1, user_id=None,
                          *, kind='all', order='all', sort='relevance', tag='',
                          deck_page=None, quiz_page=None, collection_page=None):
    query_text = (query_text or '').strip()
    _, limit = _bounded_page(1, limit)
    section_pages = _search_section_pages(
        page, deck_page=deck_page, quiz_page=quiz_page,
        collection_page=collection_page,
    )
    kind, order, sort, tag = _normalize_search_filters(kind, order, sort, tag)

    # A tag or any non-default filter can start a search without query text.
    has_filters = kind != 'all' or order != 'all' or sort != 'relevance'
    if not query_text and not tag and not has_filters:
        return _empty_search_result(limit, section_pages)
    if query_text:
        fts_query, query_tokens = _build_fts_query(query_text)
        if not query_tokens:
            return _empty_search_result(limit, section_pages)
    else:
        fts_query, query_tokens = '', []
    if not _selected_search_kinds(kind, order):
        return _empty_search_result(limit, section_pages, query_tokens)

    deck_results, quiz_results, collection_results = [], [], []
    has_exact_match = False
    fallback = False
    try:
        statement = _build_search_statement(
            query_text, fts_query, query_tokens, user_id, limit,
            kind, order, sort, tag, section_pages, use_fts=bool(query_text),
        )
        rows = public_rows(statement) if statement is not None else []
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning('public_search_query_failed: %s', type(exc).__name__)
        # Fall back to simple LIKE search if FTS fails.
        fallback = True
        rows = _fallback_search_public_content(
            query_text, limit=limit, user_id=user_id,
            kind=kind, order=order, sort=sort, tag=tag, _rows_only=True,
            section_pages=section_pages,
        )

    page_rows, section_has_next, totals = _slice_search_rows(
        rows, limit, section_pages,
    )
    section_pagination = {
        section: _search_pagination(
            section_pages[section], limit, section_has_next[section],
            total=totals[section],
        )
        for section in ('decks', 'quizzes', 'collections')
    }
    normalized = _normalize_search_text(query_text) if query_text else ''
    for section in ('decks', 'quizzes', 'collections'):
        for row in page_rows[section]:
            if normalized and normalized in _normalize_search_text(row.headline or ''):
                has_exact_match = True
            item = {
                'slug': row.slug, 'owned_by': row.owned_by,
                'is_owned': user_id is not None and user_id == row.owned_by,
                'tags': row.tags, 'is_public': True,
                'score': round(float(row.score or 0), 4),
                'match_reasons': ['fallback match'] if fallback else [],
            }
            if row.kind == 'deck':
                item.update(
                    deck_id=row.item_id, description=row.headline,
                    detailed_description=row.summary, sortable=bool(row.sortable),
                )
                item.update(_preview_values(
                    row.size, row.rating_count, row.average_rating, row.saved,
                ))
                deck_results.append(item)
            elif row.kind == 'quiz':
                item.update(
                    quiz_id=row.item_id, title=row.headline, description=row.summary,
                    question_count=int(row.size or 0),
                    rating_count=int(row.rating_count or 0),
                    average_rating=round(float(row.average_rating or 0), 1),
                    is_favorite=bool(row.saved),
                )
                quiz_results.append(item)
            else:
                collection_results.append({
                    'collection_id': row.item_id,
                    'slug': row.slug,
                    'title': row.headline,
                    'description': row.summary,
                    'tags': row.tags,
                    'deck_count': int(row.size or 0),
                    'average_rating': round(float(row.average_rating or 0), 1),
                    'rating_count': int(row.rating_count or 0),
                })
    if fallback:
        has_exact_match = any(section_rows for section_rows in page_rows.values())

    return {
        'decks': deck_results,
        'quizzes': quiz_results,
        'collections': collection_results,
        'has_exact_match': has_exact_match,
        'query_tokens': query_tokens,
        'expanded_tokens': [],
        'pagination': section_pagination.get(kind, section_pagination['decks']),
        'section_pagination': section_pagination,
        'totals': totals,
    }


def _search_pagination(page, per_page, has_next, total=None):
    if total is None:
        has_prev = page > 1
        prev_page = page - 1 if has_prev else None
    else:
        total = int(total or 0)
        has_prev = bool(page > 1 and total > 0)
        if not has_prev:
            prev_page = None
        elif total:
            last_page = max(1, (total + per_page - 1) // per_page)
            prev_page = min(page - 1, last_page)
        else:
            prev_page = None
    return {
        'page': page,
        'per_page': per_page,
        'total': int(total) if total is not None else None,
        'has_prev': has_prev,
        'has_next': has_next,
        'prev_page': prev_page,
        'next_page': page + 1 if has_next else None,
    }

# Card and answer helpers.
def add_card(deck_id, question, answers):
    # Positions are 1-based within each deck.
    question, answers = _validate_card_payload(question, answers)
    last_error = None
    for _ in range(ORDER_MUTATION_RETRIES):
        db.session.rollback()
        try:
            # SQLite must reserve the writer before reading the last position.
            # Otherwise simultaneous inserts can all choose the same number.
            if db.engine.dialect.name == 'sqlite':
                db.session.execute(text('BEGIN IMMEDIATE'))
            if not _locked_deck(deck_id):
                db.session.rollback()
                return None

            max_position = db.session.query(db.func.max(Card.position)).filter_by(deck_id=deck_id).scalar() or 0
            card = Card(deck_id=deck_id, question=question, position=max_position + 1)
            db.session.add(card)
            db.session.flush()
            db.session.add_all([CardAnswer(card_id=card.card_id, answer=answer_text) for answer_text in answers])
            db.session.commit()
            return card
        except (IntegrityError, OperationalError) as exc:
            last_error = exc
            db.session.rollback()
            time.sleep(0.01)
    raise ValueError('That card could not be added because another change is in progress.') from last_error


def add_answer_to_card(card_id, answer):
    card = db.session.get(Card, card_id)
    if card:
        card_answer = CardAnswer(card_id=card_id, answer=answer)
        db.session.add(card_answer)
        db.session.commit()
        return card_answer
    return None


def delete_answer(answer_id):
    # Remove the card if its last answer disappears.
    answer = db.session.get(CardAnswer, answer_id)
    if not answer:
        return None

    card = answer.card
    deck_id = card.deck_id if card else None
    card_id = card.card_id if card else None
    if deck_id:
        _locked_deck(deck_id)

    answer_count = CardAnswer.query.filter_by(card_id=card_id).count() if card_id else 0
    card_deleted = bool(card and answer_count <= 1)
    if card_deleted:
        db.session.delete(card)
        db.session.flush()
        _renumber_deck_cards(deck_id)
    else:
        db.session.delete(answer)
        db.session.flush()

    db.session.commit()
    return {'answer_deleted': True, 'card_deleted': card_deleted, 'card_id': card_id, 'deck_id': deck_id}


def delete_card(card_id):
    card = db.session.get(Card, card_id)
    if card:
        deck_id = card.deck_id
        _locked_deck(deck_id)
        db.session.delete(card)
        db.session.flush()
        _renumber_deck_cards(deck_id)
        _commit_domain_error('That card could not be deleted. Please try again.')
        return True
    return False


def edit_card(card_id, question, answers):
    card = db.session.get(Card, card_id)
    if card:
        answers = _normalize_answers(answers)
        if not answers:
            deck_id = card.deck_id
            _locked_deck(deck_id)
            db.session.delete(card)
            db.session.flush()
            _renumber_deck_cards(deck_id)
            _commit_domain_error('That card could not be updated. Please try again.')
            return {'deleted': True, 'card_id': card_id, 'deck_id': deck_id}

        question, answers = _validate_card_payload(question, answers)
        card.question = question

        # Replace the answer set in one pass.
        CardAnswer.query.filter_by(card_id=card_id).delete()
        for answer_text in answers:
            card_answer = CardAnswer(card_id=card_id, answer=answer_text)
            db.session.add(card_answer)
        db.session.commit()
        return card
    return None


def bulk_edit_cards(source_deck_id, card_ids, action, target_deck_id=None):
    """Apply one bounded, atomic action to cards in a single editable deck."""
    if action not in ('delete', 'duplicate', 'move'):
        raise ValueError('Choose delete, duplicate, or move for the selected cards.')
    if not isinstance(card_ids, (list, tuple)) or not card_ids:
        raise ValueError('Select at least one card.')
    if len(card_ids) > MAX_BULK_CARD_ACTION:
        raise ValueError(f'Select at most {MAX_BULK_CARD_ACTION} cards at a time.')
    if any(not isinstance(card_id, int) or card_id < 1 for card_id in card_ids):
        raise ValueError('Selected card IDs must be positive integers.')
    if len(set(card_ids)) != len(card_ids):
        raise ValueError('Each selected card may appear only once.')
    if action == 'move' and (not target_deck_id or target_deck_id == source_deck_id):
        raise ValueError('Choose a different destination deck.')

    db.session.rollback()
    deck_ids = sorted({source_deck_id, target_deck_id} - {None})
    locked_decks = Deck.query.filter(Deck.deck_id.in_(deck_ids)).order_by(
        Deck.deck_id.asc(),
    ).with_for_update().all()
    deck_by_id = {deck.deck_id: deck for deck in locked_decks}
    if source_deck_id not in deck_by_id:
        raise ValueError('Source deck not found.')
    if action == 'move' and target_deck_id not in deck_by_id:
        raise ValueError('Destination deck not found.')

    cards = Card.query.options(selectinload(Card.answers)).filter(
        Card.deck_id == source_deck_id,
        Card.card_id.in_(card_ids),
    ).order_by(Card.position.asc(), Card.card_id.asc()).all()
    if len(cards) != len(card_ids):
        raise ValueError('One or more selected cards are not in the source deck.')

    if action == 'delete':
        for card in cards:
            db.session.delete(card)
        db.session.flush()
        _renumber_deck_cards(source_deck_id)
    elif action == 'duplicate':
        existing_count = Card.query.filter_by(deck_id=source_deck_id).count()
        if existing_count + len(cards) > MAX_IMPORT_CARD_COUNT:
            raise ValueError(f'Decks may contain at most {MAX_IMPORT_CARD_COUNT} cards.')
        new_cards = [
            Card(
                deck_id=source_deck_id,
                question=card.question,
                position=existing_count + offset,
            )
            for offset, card in enumerate(cards, start=1)
        ]
        db.session.add_all(new_cards)
        db.session.flush()
        db.session.add_all([
            CardAnswer(card_id=new_card.card_id, answer=answer.answer)
            for card, new_card in zip(cards, new_cards)
            for answer in card.answers
        ])
    else:
        target_count = Card.query.filter_by(deck_id=target_deck_id).count()
        if target_count + len(cards) > MAX_IMPORT_CARD_COUNT:
            raise ValueError(f'Decks may contain at most {MAX_IMPORT_CARD_COUNT} cards.')
        for offset, card in enumerate(cards, start=1):
            card.deck_id = target_deck_id
            card.position = target_count + offset
        db.session.flush()
        _renumber_deck_cards(source_deck_id)

    _commit_domain_error('The bulk card action could not be completed. Please try again.')
    return {
        'success': True,
        'action': action,
        'count': len(cards),
        'source_deck_id': source_deck_id,
        'target_deck_id': target_deck_id if action == 'move' else None,
    }


def duplicate_deck_for_user(source_deck_id, user_id):
    """Create a private text-only copy of an editable deck for a user."""
    source = _deck_query_with_content().filter(Deck.deck_id == source_deck_id).first()
    if not source:
        raise ValueError('Deck not found.')
    cards = sorted(source.cards, key=lambda card: (card.position, card.card_id))
    if len(cards) > MAX_IMPORT_CARD_COUNT:
        raise ValueError(f'Only decks with at most {MAX_IMPORT_CARD_COUNT} cards can be duplicated.')
    suffix = ' (Copy)'
    source_name = source.description or 'Untitled Deck'
    copy_name = f'{source_name[:MAX_DECK_DESCRIPTION_LENGTH - len(suffix)]}{suffix}'
    copy_name, detailed_description, tags = _validate_deck_metadata(
        copy_name, source.detailed_description, source.tags,
    )
    try:
        deck_id = _insert_deck_graph(
            user_id,
            copy_name,
            detailed_description,
            tags,
            source.sortable,
            False,
            [
                {
                    'position': position,
                    'question': card.question,
                    'answers': [answer.answer for answer in card.answers],
                }
                for position, card in enumerate(cards, start=1)
            ],
            is_featured=False,
        )
        _commit_domain_error('That deck could not be duplicated. Please try again.')
        return db.session.get(Deck, deck_id)
    except Exception:
        db.session.rollback()
        raise


def get_card_from_deck(card_id, detailed=False):
    card = Card.query.options(selectinload(Card.answers)).filter(
        Card.card_id == card_id
    ).first()
    if card:
        if detailed:
            return _serialize_card(card, detailed=True)
        return {
            'card_id': card.card_id,
            'question': card.question,
            'answers': [answer.answer for answer in card.answers],
            'deck_id': card.deck_id,
            'position': card.position,
        }
    return None


def get_deck_study_data(deck_id, shuffle=True):
    deck = get_deck_with_content(deck_id)
    if not deck:
        return None

    return _serialize_deck(deck, detailed_cards=True, shuffle_cards=shuffle, shuffle_answers=shuffle)


def get_match_strategy_catalog(include_account_only=True):
    catalog = [
        {'value': 'standard_shuffle', 'label': 'Standard', 'description': 'Shuffle the deck and clear the board in balanced batches.', 'requires_account': False},
        {'value': 'retry_misses', 'label': 'Retry Misses', 'description': 'Bring missed pairs back for another pass after the current round.', 'requires_account': False},
        {'value': 'progressive_build', 'label': 'Progressive Difficulty', 'description': 'Start with fewer pairs and add more as you clear each batch.', 'requires_account': False},
        {'value': 'reverse_pressure', 'label': 'Reverse Pressure', 'description': 'Show one question at a time with several answer choices, then rotate to the next one.', 'requires_account': False},
        {'value': 'timed_recovery', 'label': 'Recovery Sprint', 'description': 'Play a normal round first, then race through your missed questions one at a time against the clock.', 'requires_account': False},
        {'value': 'weakest_first', 'label': 'Weakest First', 'description': 'Move your hardest pairs to the front based on past mistakes.', 'requires_account': True},
        {'value': 'mastery_mix', 'label': 'Mastery Mix', 'description': 'Blend weak pairs, fresh pairs, and retries into one steady rotation.', 'requires_account': True},
    ]
    if include_account_only:
        return catalog
    return [strategy for strategy in catalog if not strategy.get('requires_account')]


def normalize_match_strategy(strategy, include_account_only=True):
    requested = (strategy or '').strip().lower()
    allowed = {item['value'] for item in get_match_strategy_catalog(include_account_only=include_account_only)}
    return requested if requested in allowed else 'standard_shuffle'


def _get_match_progress_by_answer(user_id, answer_ids):
    if not user_id or not answer_ids:
        return {}
    rows = MatchPairProgress.query.filter(
        MatchPairProgress.user_id == user_id,
        MatchPairProgress.answer_id.in_(answer_ids)
    ).all()
    return {row.answer_id: row for row in rows}


def _match_pair_weight(answer_payload):
    return (
        (answer_payload.get('incorrect_count') or 0) * 3
        - (answer_payload.get('correct_count') or 0)
        + (2 if answer_payload.get('last_outcome') == 'incorrect' else 0)
    )


def _match_card_weight(card_payload):
    if not card_payload.get('answer_objects'):
        return 0
    return max(_match_pair_weight(answer) for answer in card_payload['answer_objects'])


def _interleave_match_groups(groups):
    queues = [list(group) for group in groups if group]
    ordered = []
    while queues:
        next_queues = []
        for queue in queues:
            if queue:
                ordered.append(queue.pop(0))
            if queue:
                next_queues.append(queue)
        queues = next_queues
    return ordered


def _build_match_question_order(cards, strategy):
    if strategy == 'weakest_first':
        return sorted(cards, key=lambda card: (-card.get('match_weight', 0), card.get('position', 0), card.get('card_id', 0)))

    if strategy == 'mastery_mix':
        weak = [card for card in cards if card.get('match_weight', 0) > 0]
        fresh = [card for card in cards if card.get('total_attempts', 0) == 0]
        steady = [card for card in cards if card not in weak and card not in fresh]
        random.shuffle(weak)
        random.shuffle(fresh)
        random.shuffle(steady)
        return _interleave_match_groups([weak, fresh, steady, weak])

    randomized = list(cards)
    random.shuffle(randomized)
    return randomized


def get_match_game_data(user_id, deck_id, strategy='standard_shuffle'):
    deck = get_deck_with_content(deck_id)
    return match_payload(user_id, deck, strategy) if deck else None


def match_payload(user_id, deck, strategy):
    # Reuse the permission-checked record already loaded by the practice page.
    serialized = _serialize_deck(deck, detailed_cards=True, shuffle_cards=False, shuffle_answers=False)
    cards = serialized['cards']
    answer_ids = [answer['answer_id'] for card in cards for answer in card.get('answer_objects', [])]
    progress_by_answer_id = _get_match_progress_by_answer(user_id, answer_ids)

    for card in cards:
        enriched_answers = []
        for answer in card.get('answer_objects', []):
            progress = progress_by_answer_id.get(answer['answer_id'])
            enriched_answer = {
                **answer,
                'correct_count': progress.correct_count if progress else 0,
                'incorrect_count': progress.incorrect_count if progress else 0,
                'last_outcome': progress.last_outcome if progress else None,
            }
            enriched_answer['attempt_count'] = enriched_answer['correct_count'] + enriched_answer['incorrect_count']
            enriched_answer['match_weight'] = _match_pair_weight(enriched_answer)
            enriched_answers.append(enriched_answer)
        card['answer_objects'] = enriched_answers
        card['answer_count'] = len(enriched_answers)
        card['total_attempts'] = sum(answer['attempt_count'] for answer in enriched_answers)
        card['incorrect_count'] = sum(answer['incorrect_count'] for answer in enriched_answers)
        card['match_weight'] = _match_card_weight(card)

    normalized_strategy = normalize_match_strategy(strategy)
    ordered_cards = _build_match_question_order(cards, normalized_strategy)

    return {
        'deck_id': serialized['deck_id'],
        'description': serialized['description'],
        'detailed_description': serialized.get('detailed_description'),
        'tags': serialized.get('tags'),
        'card_count': serialized['card_count'],
        'answer_count': serialized['answer_count'],
        'cards': ordered_cards,
        'strategy': normalized_strategy,
    }


def record_match_attempt(user_id, answer_id, is_correct):
    if not user_id or not answer_id:
        return
    for _ in range(2):
        progress = MatchPairProgress.query.filter_by(user_id=user_id, answer_id=answer_id).first()
        if not progress:
            try:
                progress = MatchPairProgress(user_id=user_id, answer_id=answer_id, correct_count=0, incorrect_count=0)
                db.session.add(progress)
                db.session.flush()
            except IntegrityError:
                db.session.rollback()
                continue
        if is_correct:
            updated = MatchPairProgress.query.filter_by(user_id=user_id, answer_id=answer_id).update(
                {
                    MatchPairProgress.correct_count: MatchPairProgress.correct_count + 1,
                    MatchPairProgress.last_outcome: 'correct',
                },
                synchronize_session=False,
            )
        else:
            updated = MatchPairProgress.query.filter_by(user_id=user_id, answer_id=answer_id).update(
                {
                    MatchPairProgress.incorrect_count: MatchPairProgress.incorrect_count + 1,
                    MatchPairProgress.last_outcome: 'incorrect',
                },
                synchronize_session=False,
            )
        if updated:
            db.session.commit()
            return
        db.session.rollback()

    current_app.logger.warning('match_progress_update_skipped user_id=%s answer_id=%s', user_id, answer_id)


def check_deck_order(deck_id, ordered_card_ids):
    """Validate a user-submitted card order against stored card positions."""
    deck = Deck.query.options(selectinload(Deck.cards)).filter(
        Deck.deck_id == deck_id
    ).first()
    if not deck:
        return {'valid': False, 'error': 'Deck not found'}
    if not deck.sortable:
        return {'valid': False, 'error': 'Deck is not ordered'}

    # Stored positions define the correct order.
    cards = sorted(list(deck.cards), key=lambda card: card.position)
    expected_order = [card.card_id for card in cards]

    if len(expected_order) == 0:
        return {'valid': True, 'is_correct': True, 'incorrect_card_ids': [], 'expected_order': [], 'received_order': []}

    if len(ordered_card_ids) != len(expected_order):
        return {'valid': False, 'error': 'Submitted order does not include all cards'}

    if set(ordered_card_ids) != set(expected_order):
        return {'valid': False, 'error': 'Submitted order contains unknown cards'}

    incorrect_card_ids = []
    for index, card_id in enumerate(ordered_card_ids):
        if card_id != expected_order[index]:
            incorrect_card_ids.append(card_id)

    return {
        'valid': True,
        'is_correct': len(incorrect_card_ids) == 0,
        'incorrect_card_ids': incorrect_card_ids,
        'expected_order': expected_order,
        'received_order': ordered_card_ids,
    }


def move_card_in_deck(card_id, direction):
    """Move a card up or down within its deck by swapping position with a neighbor."""
    if direction not in ('up', 'down'):
        return {'success': False, 'error': 'Invalid direction'}
    for _ in range(ORDER_MUTATION_RETRIES):
        db.session.rollback()
        card = db.session.get(Card, card_id)
        if not card:
            return {'success': False, 'error': 'Card not found'}
        deck = _locked_deck(card.deck_id)
        if not deck.sortable:
            return {'success': False, 'error': 'Card order can only be changed in ordered decks'}
        deck_cards = Card.query.filter_by(deck_id=deck.deck_id).order_by(Card.position, Card.card_id).all()
        current_index = next((index for index, deck_card in enumerate(deck_cards) if deck_card.card_id == card_id), None)
        if current_index is None:
            return {'success': False, 'error': 'Card not found in deck'}
        target_index = current_index - 1 if direction == 'up' else current_index + 1
        if target_index < 0 or target_index >= len(deck_cards):
            return {'success': True, 'moved': False, 'deck_id': deck.deck_id}
        try:
            _swap_positions(deck_cards[current_index], deck_cards[target_index])
            db.session.commit()
            return {'success': True, 'moved': True, 'deck_id': deck.deck_id}
        except (IntegrityError, OperationalError):
            db.session.rollback()
            time.sleep(0.01)
    return {'success': False, 'error': 'Card order changed concurrently; please try again.'}


def swap_cards_in_deck(card_id, target_card_id):
    """Swap two cards in the same sortable deck."""
    for _ in range(ORDER_MUTATION_RETRIES):
        db.session.rollback()
        first_card = db.session.get(Card, card_id)
        second_card = db.session.get(Card, target_card_id)
        if not first_card or not second_card:
            return {'success': False, 'error': 'One or more cards were not found'}
        if first_card.deck_id != second_card.deck_id:
            return {'success': False, 'error': 'Cards must be in the same deck'}
        deck = _locked_deck(first_card.deck_id)
        if not deck.sortable:
            return {'success': False, 'error': 'Card order can only be changed in ordered decks'}
        if first_card.card_id == second_card.card_id:
            return {'success': True, 'swapped': False, 'deck_id': deck.deck_id}
        try:
            _swap_positions(first_card, second_card)
            db.session.commit()
            return {'success': True, 'swapped': True, 'deck_id': deck.deck_id}
        except (IntegrityError, OperationalError):
            db.session.rollback()
            time.sleep(0.01)
    return {'success': False, 'error': 'Card order changed concurrently; please try again.'}


def reorder_cards_in_deck(deck_id, ordered_card_ids):
    """Persist a complete order atomically for administrative/import callers."""
    if not isinstance(ordered_card_ids, list):
        return {'success': False, 'error': 'Card order must be a list'}
    for _ in range(ORDER_MUTATION_RETRIES):
        db.session.rollback()
        deck = _locked_deck(deck_id)
        if not deck:
            return {'success': False, 'error': 'Deck not found'}
        cards = Card.query.filter_by(deck_id=deck_id).order_by(Card.position, Card.card_id).all()
        by_id = {card.card_id: card for card in cards}
        if len(ordered_card_ids) != len(cards) or set(ordered_card_ids) != set(by_id):
            return {'success': False, 'error': 'Submitted order does not include all cards'}
        temporary_base = max([card.position for card in cards] + [len(cards)]) + len(cards) + 1
        try:
            for offset, card in enumerate(cards):
                card.position = temporary_base + offset
            db.session.flush()
            for position, card_id in enumerate(ordered_card_ids, start=1):
                by_id[card_id].position = position
            db.session.commit()
            return {'success': True, 'deck_id': deck_id}
        except (IntegrityError, OperationalError):
            db.session.rollback()
            time.sleep(0.01)
    return {'success': False, 'error': 'Card order changed concurrently; please try again.'}

# Read-only deck access helpers.
def list_cards_from_deck(deck_id, detailed=False, shuffle=False):
    deck = get_deck_with_content(deck_id)
    if not deck:
        return []
    return _serialize_deck(deck, detailed_cards=detailed, shuffle_cards=shuffle, shuffle_answers=False)['cards']


def _public_deck_query(slug):
    # Check publication again when fetching cards in case the owner just
    # made the deck private between the two SELECTs.
    visible = current_deck_read_filter(None)
    public_cards = Deck.cards.and_(Card.deck_id.in_(db.select(Deck.deck_id).where(visible)))
    return db.select(Deck).where(Deck.slug == slug, visible).options(
        selectinload(public_cards).joinedload(Card.answers),
    )


def study_deck_by_slug(slug, user_id):
    """Load a directly readable deck with its cards in two queries."""
    if user_id is None:
        rows = public_rows(_public_deck_query(slug))
        return rows[0][0] if rows else None

    # Personal access and progress remain on the signed-in session.
    return _deck_query_with_content().filter(
        Deck.slug == slug, current_deck_read_filter(user_id),
    ).first()


def study_payload(deck):
    """Reuse the authorized deck already loaded for this study page."""
    return _serialize_deck(deck, detailed_cards=True)


def get_deck_details(deck_id, shuffle_cards=False, shuffle_answers=False):
    deck = get_deck_with_content(deck_id)
    if not deck:
        return None
    return _serialize_deck(deck, detailed_cards=True, shuffle_cards=shuffle_cards, shuffle_answers=shuffle_answers)


# Mastery mode helpers.
def _mastery_status_for_rating(rating):
    if rating == 'understood':
        return 'mastered'
    if rating == 'still_learning':
        return 'learning'
    return 'unknown'


def get_mastery_strategy_catalog():
    return [
        {'value': 'linear', 'label': 'Linear', 'requires_sortable': True, 'description': 'Follow the saved deck order from start to finish.'},
        {'value': 'weakest_first', 'label': 'Weakest First', 'requires_sortable': False, 'description': 'Prioritize cards you miss most often or struggle with most.'},
        {'value': 'exam', 'label': 'Exam preparation', 'requires_sortable': False, 'description': 'Cover the full deck, starting with weaker cards.'},
        {'value': 'spaced', 'label': 'Intelligent (spaced)', 'requires_sortable': False, 'description': 'Review due cards first, then Match trouble spots, new cards and extra practice.'},
        {'value': 'mastery_mix', 'label': 'Mastery Mix', 'requires_sortable': False, 'description': 'Blend weak, learning, and newer cards into one balanced queue.'},
        {'value': 'random', 'label': 'Random', 'requires_sortable': False, 'description': 'Shuffle the remaining cards into a random order.'},
    ]


def normalize_mastery_strategy(strategy, deck_sortable=False):
    requested = (strategy or '').strip().lower()
    allowed = {'exam', 'weakest_first', 'spaced', 'mastery_mix', 'random'}
    if deck_sortable:
        allowed.add('linear')
    return requested if requested in allowed else 'spaced'


def _mastery_card_priority_bucket(card_payload):
    if (card_payload.get('dont_know_count') or 0) > 0 or card_payload.get('last_rating') == 'dont_know':
        return 0
    if card_payload.get('status') == 'learning' or (card_payload.get('learning_count') or 0) > 0:
        return 1
    if (card_payload.get('reviewed_count') or 0) == 0:
        return 2
    return 3


def _order_mastery_cards_by_weakest(card_payloads):
    return sorted(
        card_payloads,
        key=lambda card: (
            _mastery_card_priority_bucket(card),
            -(card.get('dont_know_count') or 0),
            -(card.get('learning_count') or 0),
            card.get('understood_count') or 0,
            card.get('reviewed_count') or 0,
            card.get('position') or 0,
            card.get('card_id') or 0,
        ),
    )


def _mastery_spacing_hours(card_payload):
    reviewed_count = card_payload.get('reviewed_count') or 0
    if reviewed_count == 0:
        return 0.0
    if card_payload.get('last_rating') == 'dont_know':
        return 0.25
    if card_payload.get('status') == 'learning' or card_payload.get('last_rating') == 'still_learning':
        return min(72.0, 6.0 * (2 ** min(card_payload.get('learning_count') or 0, 4)))
    return min(96.0, 12.0 * (2 ** min(card_payload.get('understood_count') or 0, 3)))


def _order_mastery_cards_by_spaced(card_payloads):
    now = datetime.now(timezone.utc)

    def due_key(card):
        updated_at = card.get('updated_at')
        if updated_at is not None:
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            elapsed_hours = max(0.0, (now - updated_at).total_seconds() / 3600.0)
        else:
            elapsed_hours = 999999.0

        target_hours = _mastery_spacing_hours(card)
        due_ratio = float('inf') if target_hours == 0 else elapsed_hours / target_hours

        return (
            -due_ratio,
            _mastery_card_priority_bucket(card),
            -(card.get('dont_know_count') or 0),
            -(card.get('learning_count') or 0),
            card.get('position') or 0,
            card.get('card_id') or 0,
        )

    return sorted(card_payloads, key=due_key)


def _order_mastery_cards_by_mix(card_payloads):
    weakest_sorted = _order_mastery_cards_by_weakest(card_payloads)
    weak = []
    learning = []
    fresh = []
    review = []

    for card in weakest_sorted:
        bucket = _mastery_card_priority_bucket(card)
        if bucket == 0:
            weak.append(card)
        elif bucket == 1:
            learning.append(card)
        elif bucket == 2:
            fresh.append(card)
        else:
            review.append(card)

    queue = []
    pattern = [weak, learning, fresh, weak, review]
    while any(pattern_group for pattern_group in (weak, learning, fresh, review)):
        appended = False
        for group in pattern:
            if group:
                queue.append(group.pop(0))
                appended = True
        if not appended:
            break
    return queue


def order_mastery_cards(card_payloads, strategy, deck_sortable=False):
    normalized_strategy = normalize_mastery_strategy(strategy, deck_sortable=deck_sortable)
    cards = list(card_payloads)

    if normalized_strategy == 'linear':
        return sorted(cards, key=lambda card: (card.get('position') or 0, card.get('card_id') or 0))
    if normalized_strategy == 'weakest_first':
        return _order_mastery_cards_by_weakest(cards)
    if normalized_strategy == 'spaced':
        return _order_mastery_cards_by_spaced(cards)
    if normalized_strategy == 'mastery_mix':
        return _order_mastery_cards_by_mix(cards)
    if normalized_strategy == 'random':
        random.shuffle(cards)
        return cards
    return _order_mastery_cards_by_spaced(cards)


def _intelligent_queue(user_id, cards):
    # Aggregate across alternative answers without loading another row per pair.
    mistakes = dict(db.session.query(
        CardAnswer.card_id,
        func.sum(MatchPairProgress.incorrect_count - MatchPairProgress.correct_count),
    ).join(MatchPairProgress, MatchPairProgress.answer_id == CardAnswer.answer_id).filter(
        MatchPairProgress.user_id == user_id,
        CardAnswer.card_id.in_([card['card_id'] for card in cards]),
    ).group_by(CardAnswer.card_id).all())
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    queue = []
    for card in cards:
        due = card['next_review_at']
        if due and due.replace(tzinfo=None) <= now:
            priority, reason = 0, 'Due for review'
        elif card['status'] == 'mastered':
            continue
        elif mistakes.get(card['card_id'], 0) > 0:
            priority, reason = 1, 'More misses than hits in Match'
        elif card['status'] == 'new':
            priority, reason = 2, 'New card'
        else:
            priority, reason = 3, 'Extra practice before your next review'
        card['review_reason'] = reason
        card['priority'] = priority
        queue.append(card)

    # Use the existing difficulty and spacing rules to break ties within each group.
    return sorted(_order_mastery_cards_by_spaced(queue), key=lambda card: card['priority'])


def get_mastery_snapshot(user_id, deck_id, strategy='spaced'):
    deck = _deck_query_with_content().filter(
        Deck.deck_id == deck_id, current_deck_read_filter(user_id),
    ).first()
    return mastery_payload(user_id, deck, strategy) if deck else None


def mastery_payload(user_id, deck, strategy):
    # The route and the ID-based service both check access before serialization.
    cards = list(deck.cards)
    cards.sort(key=lambda card: card.position)
    if not cards:
        return {
            'deck': deck,
            'cards': [],
            'queue': [],
            'current_card': None,
            'strategy': normalize_mastery_strategy(strategy, deck_sortable=deck.sortable),
            'stats': {
                'total': 0,
                'mastered': 0,
                'learning': 0,
                'unknown': 0,
                'remaining': 0,
            }
        }

    card_ids = [card.card_id for card in cards]
    progress_rows = CardMasteryProgress.query.filter(
        CardMasteryProgress.user_id == user_id,
        CardMasteryProgress.card_id.in_(card_ids)
    ).all()
    progress_by_card_id = {row.card_id: row for row in progress_rows}

    card_payloads = []
    mastered_count = 0
    learning_count = 0
    unknown_count = 0
    for card in cards:
        progress = progress_by_card_id.get(card.card_id)
        status = progress.status if progress else 'new'
        if status == 'mastered':
            mastered_count += 1
        elif status == 'learning':
            learning_count += 1
        else:
            unknown_count += 1
        card_payloads.append({
            'card_id': card.card_id,
            'question': card.question,
            'answers': [answer.answer for answer in card.answers],
            'position': card.position,
            'status': status,
            'reviewed_count': progress.reviewed_count if progress else 0,
            'understood_count': progress.understood_count if progress else 0,
            'learning_count': progress.learning_count if progress else 0,
            'dont_know_count': progress.dont_know_count if progress else 0,
            'last_rating': progress.last_rating if progress else None,
            'next_review_at': progress.next_review_at if progress else None,
            'interval_days': progress.interval_days if progress else 0,
            'updated_at': progress.updated_at if progress else None,
        })

    normalized_strategy = normalize_mastery_strategy(strategy, deck_sortable=deck.sortable)
    remaining_payloads = [payload for payload in card_payloads if payload['status'] != 'mastered']
    if normalized_strategy == 'exam':
        # Include strong cards too so a learner can cover the entire syllabus.
        queue_payloads = _order_mastery_cards_by_weakest(card_payloads)
    elif normalized_strategy == 'spaced':
        queue_payloads = _intelligent_queue(user_id, card_payloads)
    else:
        queue_payloads = order_mastery_cards(remaining_payloads, normalized_strategy, deck_sortable=deck.sortable)
    current_payload = queue_payloads[0] if queue_payloads else None

    return {
        'deck': deck,
        'cards': card_payloads,
        'queue': queue_payloads,
        'current_card': current_payload,
        'strategy': normalized_strategy,
        'stats': {
            'total': len(cards),
            'mastered': mastered_count,
            'learning': learning_count,
            'unknown': unknown_count,
            'remaining': len(queue_payloads),
        }
    }


def record_mastery_rating(user_id, deck_id, card_id, rating, practice_mode=None):
    card = db.session.get(Card, card_id)
    if not card or card.deck_id != deck_id or not current_readable_deck(deck_id, user_id):
        return {'success': False, 'error': 'Card not found in deck'}

    if rating not in ('understood', 'still_learning', 'dont_know'):
        return {'success': False, 'error': 'Invalid rating'}

    for _ in range(2):
        progress = CardMasteryProgress.query.filter_by(user_id=user_id, card_id=card_id).first()
        if not progress:
            try:
                progress = CardMasteryProgress(
                    user_id=user_id,
                    card_id=card_id,
                    status='new',
                    understood_count=0,
                    learning_count=0,
                    dont_know_count=0,
                    reviewed_count=0,
                )
                db.session.add(progress)
                db.session.flush()
            except IntegrityError:
                db.session.rollback()
                continue

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        interval = int(progress.interval_days or 0)
        ease = float(progress.ease_factor or 2.5)
        lapses = int(progress.lapse_count or 0)
        if rating == 'understood':
            interval = 1 if interval < 1 else max(interval + 1, round(interval * ease))
            ease = min(3.0, ease + 0.1)
            next_review_at = now + timedelta(days=interval)
        elif rating == 'still_learning':
            interval = max(1, interval)
            ease = max(1.3, ease - 0.15)
            next_review_at = now + timedelta(days=1)
        else:
            interval = 0
            ease = max(1.3, ease - 0.2)
            lapses += 1
            next_review_at = now

        updates = {
            CardMasteryProgress.reviewed_count: CardMasteryProgress.reviewed_count + 1,
            CardMasteryProgress.last_rating: rating,
            CardMasteryProgress.status: _mastery_status_for_rating(rating),
            CardMasteryProgress.interval_days: interval,
            CardMasteryProgress.ease_factor: ease,
            CardMasteryProgress.lapse_count: lapses,
            CardMasteryProgress.next_review_at: next_review_at,
        }
        if rating == 'understood':
            updates[CardMasteryProgress.understood_count] = CardMasteryProgress.understood_count + 1
        elif rating == 'still_learning':
            updates[CardMasteryProgress.learning_count] = CardMasteryProgress.learning_count + 1
        else:
            updates[CardMasteryProgress.dont_know_count] = CardMasteryProgress.dont_know_count + 1

        updated = CardMasteryProgress.query.filter_by(user_id=user_id, card_id=card_id).update(
            updates,
            synchronize_session=False,
        )
        if updated:
            if practice_mode in ('review', 'exam'):
                from .statistics import count_practice
                count_practice(user_id, practice_mode, rating == 'understood')
            db.session.commit()
            return {'success': True}
        db.session.rollback()

    current_app.logger.warning('mastery_progress_update_skipped user_id=%s card_id=%s', user_id, card_id)
    return {'success': False, 'error': 'Could not save progress right now.'}


def get_due_review_cards(user_id, limit=50):
    """Return calendar-scheduled cards due for the signed-in learner."""
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 5
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return CardMasteryProgress.query.options(
        joinedload(CardMasteryProgress.card).joinedload(Card.deck)
    ).join(Card).join(Deck).filter(
        CardMasteryProgress.user_id == user_id,
        current_deck_read_filter(user_id),
        CardMasteryProgress.next_review_at.isnot(None),
        CardMasteryProgress.next_review_at <= now,
    ).order_by(CardMasteryProgress.next_review_at.asc(), CardMasteryProgress.progress_id.asc()).limit(limit).all()


def get_due_review_decks(user_id, page=1, per_page=DUE_REVIEW_DECK_PAGE_SIZE):
    """Page one SQL row per readable deck with cards currently due."""
    try:
        per_page = max(1, min(int(per_page), DUE_REVIEW_DECK_PAGE_SIZE))
    except (TypeError, ValueError):
        per_page = DUE_REVIEW_DECK_PAGE_SIZE
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    due_decks = db.session.query(
        Deck.deck_id.label('deck_id'),
        Deck.slug.label('slug'),
        Deck.description.label('description'),
        func.count(CardMasteryProgress.card_id).label('due_count'),
    ).select_from(Deck).join(
        Card, Card.deck_id == Deck.deck_id,
    ).join(
        CardMasteryProgress, and_(
            CardMasteryProgress.card_id == Card.card_id,
            CardMasteryProgress.user_id == user_id,
        ),
    ).filter(
        current_deck_read_filter(user_id),
        CardMasteryProgress.next_review_at.isnot(None),
        CardMasteryProgress.next_review_at <= now,
    ).group_by(
        Deck.deck_id, Deck.slug, Deck.description,
    ).order_by(
        # Earliest due wins; deck_id keeps ties stable across pages.
        func.min(CardMasteryProgress.next_review_at).asc(),
        Deck.deck_id.asc(),
    )

    def payloads(rows):
        return [
            {
                'deck_id': row.deck_id,
                'slug': row.slug,
                'description': row.description,
                'due_count': int(row.due_count or 0),
            }
            for row in rows
        ]

    return _page_rows(due_decks, payloads, page, per_page)


def reset_mastery_progress(user_id, deck_id):
    card_ids_query = db.session.query(Card.card_id).filter(Card.deck_id == deck_id)
    deleted_rows = CardMasteryProgress.query.filter(
        CardMasteryProgress.user_id == user_id,
        CardMasteryProgress.card_id.in_(card_ids_query)
    ).delete(synchronize_session=False)
    db.session.commit()
    return deleted_rows


def _quiz_attempt_retention_window(now=None, max_age_seconds=None):
    now = _quiz_now() if now is None else now
    if max_age_seconds is None:
        max_age_seconds = current_app.config['QUIZ_ATTEMPT_MAX_AGE_SECONDS']
    return (
        now - timedelta(seconds=max_age_seconds),
        now - timedelta(seconds=QUIZ_ATTEMPT_DEADLINE_GRACE_SECONDS),
    )


def _quiz_attempt_retained_filter(now=None, max_age_seconds=None):
    created_cutoff, deadline_cutoff = _quiz_attempt_retention_window(now, max_age_seconds)
    return or_(
        QuizAttempt.created_at >= created_cutoff,
        and_(
            QuizAttempt.deadline_at.isnot(None),
            QuizAttempt.deadline_at >= deadline_cutoff,
        ),
    )


def _quiz_attempt_is_retained(attempt, now=None, max_age_seconds=None):
    created_cutoff, deadline_cutoff = _quiz_attempt_retention_window(now, max_age_seconds)
    if attempt.created_at >= created_cutoff:
        return True
    deadline = _quiz_deadline(attempt)
    return bool(deadline and deadline >= deadline_cutoff)


def _quiz_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _quiz_deadline(attempt):
    if attempt.deadline_at:
        return attempt.deadline_at
    if attempt.time_limit_seconds:
        return attempt.created_at + timedelta(seconds=attempt.time_limit_seconds)
    return None


def _quiz_owner_filter(attempt_token, user_id, session_id):
    conditions = [QuizAttempt.attempt_token == attempt_token]
    if user_id is None:
        if not session_id:
            return None
        conditions.extend((QuizAttempt.user_id.is_(None), QuizAttempt.session_id == session_id))
    else:
        conditions.append(QuizAttempt.user_id == user_id)
    return and_(*conditions)


def _bounded_quiz_answers(answers):
    """Bound client snapshots; correctness still comes from the attempt's answer key."""
    if not isinstance(answers, dict) or len(answers) > _max_quiz_questions():
        raise ValueError('Quiz answers are invalid.')
    bounded = {}
    total_length = 0
    for question_id, values in answers.items():
        if not isinstance(question_id, str) or len(question_id) > 64:
            raise ValueError('Quiz answers are invalid.')
        if not isinstance(values, list) or len(values) > MAX_IMPORT_ANSWERS_PER_CARD:
            raise ValueError('Quiz answers are invalid.')
        if any(not isinstance(value, str) or len(value) > MAX_CARD_ANSWER_LENGTH for value in values):
            raise ValueError('Quiz answers are invalid.')
        total_length += sum(len(value) for value in values)
        bounded[question_id] = values
    if total_length > 100000:
        raise ValueError('Quiz answers are too large.')
    return bounded


def delete_expired_quiz_attempts(max_age_seconds=None):
    now = _quiz_now()
    deleted_rows = QuizAttempt.query.filter(
        ~_quiz_attempt_retained_filter(now=now, max_age_seconds=max_age_seconds)
    ).delete(synchronize_session=False)
    db.session.commit()
    return deleted_rows


def create_quiz_attempt(
    user_id, session_id, quiz_questions, *, question_limit=None,
    time_limit_seconds=None, source_type=None, source_id=None, source_title=None,
):
    """Create one bounded attempt and return browser-safe questions."""
    if user_id is None and not session_id:
        raise ValueError('Anonymous quiz attempts require a session identifier.')
    max_questions = max(1, current_app.config['MAX_QUIZ_QUESTIONS'])
    max_active_attempts = max(1, current_app.config['MAX_ACTIVE_QUIZ_ATTEMPTS'])
    quiz_questions = list(quiz_questions)
    if question_limit is not None:
        try:
            question_limit = int(question_limit)
        except (TypeError, ValueError) as exc:
            raise ValueError('Question count must be a whole number.') from exc
        if not 1 <= question_limit <= max_questions:
            raise ValueError(f'Question count must be between 1 and {max_questions}.')
    selection_limit = min(question_limit or max_questions, max_questions)
    if len(quiz_questions) > selection_limit:
        quiz_questions = random.sample(quiz_questions, selection_limit)
    if not quiz_questions:
        return None, [], []

    if time_limit_seconds is not None:
        try:
            if isinstance(time_limit_seconds, bool) or (
                isinstance(time_limit_seconds, float) and not time_limit_seconds.is_integer()
            ):
                raise ValueError
            time_limit_seconds = int(time_limit_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError('Time limit must be a whole number of seconds.') from exc
        if not is_valid_quiz_time_limit(time_limit_seconds):
            raise ValueError('Time limit must be 1 to 120 minutes in 1-minute steps.')
    if source_type is not None:
        if source_type not in ('deck', 'custom') or not source_id or not source_title:
            raise ValueError('Quiz source metadata is invalid.')
        source_title = _validate_text_length(
            'Quiz source title', source_title, 255, required=True,
        )

    now = _quiz_now()
    QuizAttempt.query.filter(
        ~_quiz_attempt_retained_filter(now=now)
    ).delete(synchronize_session=False)

    if user_id is not None:
        owner_query = QuizAttempt.query.filter(QuizAttempt.user_id == user_id)
    else:
        owner_query = QuizAttempt.query.filter(
            QuizAttempt.user_id.is_(None),
            QuizAttempt.session_id == session_id,
        )

    active_query = owner_query.filter(QuizAttempt.finalized_at.is_(None))
    keep_count = max_active_attempts - 1
    kept_tokens = []
    if keep_count:
        kept_tokens = [
            token
            for (token,) in active_query.with_entities(QuizAttempt.attempt_token)
            .order_by(QuizAttempt.created_at.desc(), QuizAttempt.attempt_token.desc())
            .limit(keep_count)
            .all()
        ]

    displaced_query = active_query
    if kept_tokens:
        displaced_query = displaced_query.filter(
            ~QuizAttempt.attempt_token.in_(kept_tokens)
        )
    displaced_query.delete(synchronize_session=False)

    correct_answers = {
        str(question['id']): {
            'answers': [option['text'] for option in question['options'] if option.get('is_correct')],
            'answer_mode': question.get('answer_mode', 'choice'),
            'explanation': question.get('explanation') or '',
            'question': question.get('question') or '',
        }
        for question in quiz_questions
    }
    display_questions = [
        {
            'id': question['id'],
            'question': question['question'],
            'options': (
                [] if question.get('answer_mode') == 'typed'
                else [{'text': option['text']} for option in question['options']]
            ),
            'answer_mode': question.get('answer_mode', 'choice'),
            'pool': question.get('pool'),
        }
        for question in quiz_questions
    ]
    attempt = QuizAttempt(
        attempt_token=secrets.token_urlsafe(32),
        user_id=user_id,
        session_id=session_id,
        correct_answers_json=json.dumps(correct_answers),
        question_count=len(quiz_questions),
        time_limit_seconds=time_limit_seconds,
        created_at=now,
        deadline_at=now + timedelta(seconds=time_limit_seconds) if time_limit_seconds else None,
        display_questions_json=json.dumps(display_questions),
        saved_answers_json='{}',
        source_type=source_type,
        source_id=source_id,
        source_title=source_title,
    )
    # Keep only the locally generated token across commit, never an expired ORM row.
    token_value = attempt.attempt_token
    db.session.add(attempt)
    db.session.commit()

    recent_final_tokens = [
        token for (token,) in owner_query.with_entities(QuizAttempt.attempt_token)
        .filter(QuizAttempt.finalized_at.isnot(None))
        .order_by(QuizAttempt.finalized_at.desc(), QuizAttempt.attempt_token.desc())
        .limit(10).all()
    ]
    active_tokens = list(reversed(recent_final_tokens)) + list(reversed(kept_tokens)) + [token_value]
    return token_value, display_questions, active_tokens


def get_quiz_attempt_state(attempt_token, user_id, session_id):
    """Return only the owner's resumable questions, saved draft, or final result."""
    owner_filter = _quiz_owner_filter(attempt_token, user_id, session_id)
    if owner_filter is None:
        return None
    attempt = QuizAttempt.query.filter(owner_filter).first()
    if not attempt:
        return None
    if not _quiz_attempt_is_retained(attempt):
        db.session.delete(attempt)
        db.session.commit()
        return None
    return {
        'attempt_token': attempt.attempt_token,
        'quiz_data': json.loads(attempt.display_questions_json) if attempt.display_questions_json else None,
        'saved_answers': json.loads(attempt.saved_answers_json or '{}'),
        'result': json.loads(attempt.final_result_json) if attempt.final_result_json else None,
        'deadline_at': _quiz_deadline(attempt),
        'time_limit_seconds': attempt.time_limit_seconds,
        'source_type': attempt.source_type,
        'source_id': attempt.source_id,
        'source_title': attempt.source_title,
    }


def save_quiz_answers(attempt_token, user_id, session_id, answers):
    """Persist a bounded full snapshot only while the server deadline is open."""
    bounded = _bounded_quiz_answers(answers)
    owner_filter = _quiz_owner_filter(attempt_token, user_id, session_id)
    if owner_filter is None:
        return None
    now = _quiz_now()
    try:
        updated = db.session.execute(
            update(QuizAttempt).where(
                owner_filter,
                QuizAttempt.finalized_at.is_(None),
                _quiz_attempt_retained_filter(now=now),
                or_(QuizAttempt.deadline_at.is_(None), QuizAttempt.deadline_at > now),
            ).values(saved_answers_json=json.dumps(bounded)).execution_options(
                synchronize_session=False,
            )
        ).rowcount
        if updated:
            attempt = QuizAttempt.query.populate_existing().filter(owner_filter).one()
            deadline = _quiz_deadline(attempt)
            if deadline and _quiz_now() >= deadline:
                db.session.rollback()
                return {'success': False, 'expired': True}
            db.session.commit()
            return {'success': True, 'saved': True}
        db.session.rollback()
        state = get_quiz_attempt_state(attempt_token, user_id, session_id)
        if not state:
            return None
        if state['result']:
            return {'success': True, 'finalized': True, 'result': state['result']}
        return {'success': False, 'expired': True}
    except Exception:
        db.session.rollback()
        raise


def score_quiz_attempt(attempt_token, user_id, session_id, submitted_answers):
    """Claim, score, and persist exactly one recoverable result in one transaction."""
    owner_filter = _quiz_owner_filter(attempt_token, user_id, session_id)
    if owner_filter is None:
        return None
    accepted_at = _quiz_now()
    try:
        claimed = db.session.execute(
            update(QuizAttempt).where(
                owner_filter,
                QuizAttempt.finalized_at.is_(None),
                _quiz_attempt_retained_filter(now=accepted_at),
            ).values(finalized_at=accepted_at).execution_options(
                synchronize_session=False,
            )
        ).rowcount
        if not claimed:
            db.session.rollback()
            state = get_quiz_attempt_state(attempt_token, user_id, session_id)
            return state['result'] if state else None
        attempt = QuizAttempt.query.populate_existing().filter(owner_filter).one()
        deadline = _quiz_deadline(attempt)
        timed_out = bool(deadline and accepted_at >= deadline)
        selected_answers = (
            json.loads(attempt.saved_answers_json or '{}') if timed_out
            else _bounded_quiz_answers(submitted_answers)
        )
        correct_answers = json.loads(attempt.correct_answers_json)
        results = []
        score = 0
        for question_id, answer_spec in correct_answers.items():
            # Attempts created before advanced modes stored a bare answer list.
            if isinstance(answer_spec, list):
                answer_spec = {
                    'answers': answer_spec, 'answer_mode': 'choice',
                    'explanation': '', 'question': '',
                }
            answers = answer_spec.get('answers', [])
            answer_mode = answer_spec.get('answer_mode', 'choice')
            selected_values = selected_answers.get(question_id, [])
            if answer_mode == 'typed':
                selected = [value for value in selected_values if value.strip()]
                normalized_answers = {_normalize_typed_answer(answer) for answer in answers}
                is_correct = (
                    len(selected) == 1
                    and _normalize_typed_answer(selected[0]) in normalized_answers
                )
            else:
                selected = set(selected_values)
                correct = set(answers)
                is_correct = bool(selected) and selected == correct
            if is_correct:
                score += 1
            results.append({
                'id': question_id,
                'is_correct': is_correct,
                'correct_answers': list(answers),
                'explanation': answer_spec.get('explanation') or '',
                'question': answer_spec.get('question') or '',
            })

        result = {
            'success': True,
            'score': score,
            'total': attempt.question_count,
            # Restore the selections we scored, even if a draft save was still in flight.
            'scored_answers': selected_answers,
            'results': results,
            'timed_out': timed_out,
            'missed_question_ids': [item['id'] for item in results if not item['is_correct']],
        }
        if user_id is not None and attempt.source_type and attempt.source_id and attempt.source_title:
            history = QuizResult(
                attempt_token=attempt.attempt_token,
                user_id=user_id,
                source_type=attempt.source_type,
                source_id=attempt.source_id,
                source_title=attempt.source_title,
                score=score,
                question_count=attempt.question_count,
                timed_out=timed_out,
                question_results_json=json.dumps([
                    {
                        'id': item['id'],
                        'question': item['question'],
                        'is_correct': item['is_correct'],
                    }
                    for item in results
                ]),
            )
            db.session.add(history)
            db.session.flush()
            result['result_id'] = history.result_id
        attempt.saved_answers_json = json.dumps(selected_answers)
        attempt.final_result_json = json.dumps(result)
        db.session.commit()
        return result
    except Exception:
        db.session.rollback()
        raise


def _practice_options(answers, candidates, max_correct=1):
    """Use real alternatives only. With no alternatives, accept any correct typed answer."""
    valid = {answer.strip().casefold() for answer in answers}
    wrong = {}
    for candidate in candidates:
        key = candidate.strip().casefold()
        if key and key not in valid:
            wrong[key] = candidate
    if not wrong:
        return 'typed', [{'text': answer, 'is_correct': True} for answer in answers]

    # A short list is preferable to making up choices for a small deck.
    unique = list({answer.strip().casefold(): answer for answer in answers}.values())
    count = random.randint(1, min(max_correct, len(unique)))
    options = [{'text': answer, 'is_correct': True} for answer in random.sample(unique, count)]
    for answer in random.sample(list(wrong.values()), min(4 - count, len(wrong))):
        options.append({'text': answer, 'is_correct': False})
    random.shuffle(options)
    return 'choice', options


def _generate_deck_quiz_questions(deck_id, question_ids=None):
    """Build multiple-choice questions from one deck's cards and answers."""
    deck = get_deck_with_content(deck_id)
    cards = list(deck.cards) if deck else []
    deck_answers = list(dict.fromkeys(
        answer.answer for card in cards for answer in card.answers
    ))
    quiz_questions = []
    allowed_ids = {str(question_id) for question_id in question_ids} if question_ids else None
    for card in cards:
        if allowed_ids is not None and str(card.card_id) not in allowed_ids:
            continue
        correct_answers = list(dict.fromkeys(answer.answer for answer in card.answers))
        if not correct_answers:
            continue
        mode, options = _practice_options(correct_answers, deck_answers, max_correct=2)
        quiz_questions.append({
            'id': card.card_id,
            'question': card.question,
            'options': options,
            'answer_mode': mode,
        })
    return quiz_questions


def _generate_custom_quiz_questions(custom_quiz_id, pool=None, question_ids=None):
    """Build either static or dynamic multiple-choice questions from a saved custom quiz."""
    quiz = get_quiz_with_content(custom_quiz_id)
    if not quiz:
        return []

    all_quiz_options = {question.question_id: [option.text for option in question.options] for question in quiz.questions}
    quiz_questions = []
    requested_pool = ' '.join(str(pool or '').split()).casefold()
    allowed_ids = {str(question_id) for question_id in question_ids} if question_ids else None
    for question in quiz.questions:
        question_key = f'q_{question.question_id}'
        if allowed_ids is not None and question_key not in allowed_ids:
            continue
        if requested_pool and (question.pool or '').casefold() != requested_pool:
            continue
        mode = question.answer_mode
        if mode == 'typed':
            options = [
                {'text': option.text, 'is_correct': option.is_correct}
                for option in question.options if option.is_correct
            ]
        elif question.type == 'static':
            options = [{'text': option.text, 'is_correct': option.is_correct} for option in question.options]
            random.shuffle(options)
        else:
            correct_answers = [option.text for option in question.options]
            distractor_pool = []
            for other_question_id, options_for_question in all_quiz_options.items():
                if other_question_id != question.question_id:
                    distractor_pool.extend(options_for_question)
            if not correct_answers:
                continue
            mode, options = _practice_options(correct_answers, distractor_pool)

        quiz_questions.append({
            'id': question_key,
            'question': question.question,
            'options': options,
            'answer_mode': mode,
            'pool': question.pool,
            'explanation': question.explanation,
        })
    return quiz_questions


def generate_quiz_data(deck_id=None, custom_quiz_id=None, *, pool=None, question_ids=None):
    """Generate a browser-safe quiz payload from a deck or custom quiz."""
    if deck_id:
        return _generate_deck_quiz_questions(deck_id, question_ids=question_ids)
    if custom_quiz_id:
        return _generate_custom_quiz_questions(
            custom_quiz_id, pool=pool, question_ids=question_ids,
        )
    return []


@click.command('check-samples')
@click.argument('folder', required=False, type=click.Path(exists=True, file_okay=False))
@with_appcontext
def check_samples_command(folder):
    """Validate repository files without publishing anything."""
    from pathlib import Path
    from ..content.sample_files import SAMPLE_FOLDER, read_samples

    samples, errors = read_samples(Path(folder) if folder else SAMPLE_FOLDER)
    for item in samples.values():
        for key in item.get('decks', []):
            if samples.get(key, {}).get('type') != 'deck':
                errors.append(f"{item['file']}: missing deck file for {key}.")
    if errors:
        raise click.ClickException('\n'.join(errors))
    click.echo(f'Validated {len(samples)} sample files. No content published.')


def register_cli_commands(flask_app):
    """Attach application CLI commands exactly once to one app instance."""
    for command in (
        check_samples_command,
        provision_admin,
        set_user_role_command,
        rebuild_public_search_index_command,
        check_public_search_index_command,
        cleanup_quiz_attempts_command,
    ):
        if command.name not in flask_app.cli.commands:
            flask_app.cli.add_command(command)



