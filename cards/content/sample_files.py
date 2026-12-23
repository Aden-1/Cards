"""Read repository JSON without writing to the library."""
import hashlib
import json
import re
from pathlib import Path

from ..services import core

SAMPLE_FOLDER = Path(__file__).resolve().parents[2] / 'samples'
COMMON = {'id', 'type', 'title', 'description'}
FIELDS = {
    'deck': COMMON | {'tags', 'sortable', 'featured', 'cards'},
    'quiz': COMMON | {'tags', 'questions'},
    'collection': COMMON | {'decks', 'tags'},
}


def _unique_keys(pairs):
    # JSON normally discards the first value of a repeated key without warning.
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Repeated JSON field.')
        result[key] = value
    return result


def _fields(item, allowed):
    if not isinstance(item, dict):
        raise ValueError('Expected a JSON object.')
    extra = item.keys() - allowed
    if extra:
        raise ValueError(f'Unknown field {min(extra)!r}.')


def _text(value):
    if not isinstance(value, str) or not value.strip() or '\0' in value:
        raise ValueError('Expected nonempty text.')
    return value.strip()


def _flag(item, key, *, default=False):
    value = item.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f'{key} must be true or false.')
    return value


def _items(item, key, limit):
    items = item.get(key)
    if not isinstance(items, list) or not 1 <= len(items) <= limit:
        raise ValueError(f'{key} must be a list of 1 to {limit} items.')
    return items


def _cards(item):
    # JSON array order is the saved sequence used by Reorder.
    cards = []
    for position, card in enumerate(_items(item, 'cards', core.MAX_IMPORT_CARD_COUNT), 1):
        _fields(card, {'question', 'answers'})
        answers = _items(card, 'answers', core.MAX_IMPORT_ANSWERS_PER_CARD)
        question, answers = core._validate_card_payload(
            _text(card.get('question')), [_text(answer) for answer in answers]
        )
        if len(set(answers)) != len(answers):
            raise ValueError(f'Card {position} repeats an answer.')
        cards.append(dict(position=position, question=question, answers=answers))
    return cards


def _questions(item):
    questions = _items(item, 'questions', core._max_quiz_questions())
    for question in questions:
        _fields(question, {'question', 'type', 'options', 'answer_mode', 'pool', 'explanation'})
        text = _text(question.get('question'))
        core._validate_text_length('Question', text, core.MAX_CARD_QUESTION_LENGTH, required=True)
        for key in ('pool', 'explanation'):
            if question.get(key) is not None:
                _text(question[key])
        mode = question.get('answer_mode', 'choice')
        core._quiz_question_details(mode, question.get('pool'), question.get('explanation'))
        for option in _items(question, 'options', core.MAX_QUIZ_OPTIONS_PER_QUESTION):
            _fields(option, {'text', 'is_correct'})
            _text(option.get('text'))
            _flag(option, 'is_correct')
        # A typed answer can have a single accepted option and no distractors.
        question.setdefault('type', 'dynamic' if mode == 'typed' else 'static')
        core._validate_quiz_question_options(question['type'], question['options'])
    return questions


def _parse(item):
    kind = _text(item.get('type')) if isinstance(item, dict) else None
    if kind not in FIELDS:
        raise ValueError('Choose type deck, quiz or collection.')
    _fields(item, FIELDS[kind])
    key = _text(item.get('id'))
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,99}', key):
        raise ValueError('Use a lowercase ID with letters, numbers, hyphens or underscores.')
    title = _text(item.get('title'))
    description = _text(item['description']) if item.get('description') is not None else None
    result = dict(id=key, type=kind, title=title, description=description)
    tags = item.get('tags', [])
    if not isinstance(tags, list) or any(',' in _text(tag) for tag in tags):
        raise ValueError('Supply tags as a list of individual names.')
    result['tags'] = ', '.join(tag.strip() for tag in tags) or None
    if kind == 'collection':
        core._validate_collection_metadata(title, description, result['tags'])
        decks = [_text(entry) for entry in _items(item, 'decks', core.MAX_COLLECTION_DECKS)]
        if len(set(decks)) != len(decks):
            raise ValueError('Repeated deck in collection.')
        return dict(result, decks=decks)

    if kind == 'deck':
        core._validate_deck_metadata(title, description, result['tags'])
        # Sample decks are featured by default; featured:false is an explicit opt-out.
        return dict(
            result, cards=_cards(item), sortable=_flag(item, 'sortable'),
            featured=_flag(item, 'featured', default=True),
        )
    core._validate_quiz_metadata(title, description, result['tags'])
    return dict(result, questions=_questions(item))


def read_samples(folder=SAMPLE_FOLDER):
    """Return valid items and file-specific errors. Never pick a winner for duplicate IDs."""
    samples = {}
    errors = []
    seen = {}
    for path in sorted(folder.rglob('*.json')):
        name = path.relative_to(folder).as_posix()
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError('Sample files must be inside the samples folder.')
            with path.open('rb') as stream:
                raw = stream.read(core.MAX_IMPORT_RAW_TEXT_BYTES + 1)
            if len(raw) > core.MAX_IMPORT_RAW_TEXT_BYTES:
                raise ValueError('File exceeds the 2 MiB import limit.')
            item = _parse(json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_keys))
            key = item['id']
            if key in seen:
                samples.pop(key, None)
                raise ValueError(f'Duplicate ID also found in {seen[key]}.')
            seen[key] = name
            normalized = json.dumps(item, sort_keys=True, ensure_ascii=False).encode()
            item['fingerprint'] = hashlib.sha256(normalized).hexdigest()
            item['file'] = name
            samples[key] = item
        except (ValueError, OSError, RecursionError) as exc:
            errors.append(f'{name}: {exc}')
    return samples, errors
