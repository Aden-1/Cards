"""Add new public samples during web startup, outside the request path."""
import secrets

from flask import current_app
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CuratedCollection, CuratedCollectionDeck, Deck, Quiz, SamplePublication, User
from ..services import core
from .sample_files import SAMPLE_FOLDER, read_samples


def sample_owner():
    """Use the same standard account for the legacy seed script and repository files."""
    owner = core.get_user('cards')
    pinned = current_app.config.get('SAMPLE_OWNER_ID')
    if pinned and (not owner or str(owner.user_id) != str(pinned)):
        raise ValueError('SAMPLE_OWNER_ID does not match the Cards account.')
    if owner:
        if not owner.is_active:
            raise ValueError('The Cards account is inactive.')
        return owner, False
    owner = User(username='cards', role='standard', is_active=True)
    # A fresh install never gets a shared password or an administrative account.
    owner.set_password(secrets.token_urlsafe(48))
    db.session.add(owner)
    db.session.flush()
    return owner, True


def _collection(owner_id, item):
    # Resolve only previously published, still-public Cards decks in the requested order.
    rows = db.session.query(SamplePublication.sample_id, Deck.deck_id).join(
        Deck, Deck.deck_id == SamplePublication.deck_id
    ).filter(
        SamplePublication.sample_id.in_(item['decks']), Deck.owned_by == owner_id,
        Deck.is_public.is_(True), Deck.is_suspended.is_(False),
    ).all()
    ids = dict(rows)
    if len(ids) != len(item['decks']):
        raise ValueError('One or more deck IDs are missing, private or suspended.')
    collection = CuratedCollection(
        owned_by=owner_id, title=item['title'], description=item['description'], tags=item['tags'], is_public=True
    )
    collection.entries = [
        CuratedCollectionDeck(deck_id=ids[key], position=index)
        for index, key in enumerate(item['decks'], 1)
    ]
    db.session.add(collection)
    db.session.flush()
    return collection.collection_id


def _publish(owner_id, item):
    receipt = SamplePublication(
        sample_id=item['id'], fingerprint=item['fingerprint'], owner_id=owner_id
    )
    if item['type'] == 'deck':
        receipt.deck_id = core._insert_deck_graph(
            owner_id, item['title'], item['description'], item['tags'], item['sortable'],
            True, item['cards'], is_featured=item['featured'],
        )
    elif item['type'] == 'quiz':
        receipt.quiz_id = core._insert_quiz_graph(
            owner_id, item['title'], item['description'], item['tags'], item['questions'], is_public=True
        )
    else:
        receipt.collection_id = _collection(owner_id, item)
    # Save the ID in the same transaction as the complete item.
    db.session.add(receipt)


def _existing_titles(owner_id, pending):
    """Avoid duplicating existing Cards publications, including manually seeded decks."""
    titles = set()
    for kind, column in [('deck', Deck.description), ('quiz', Quiz.title), ('collection', CuratedCollection.title)]:
        names = [item['title'] for item in pending if item['type'] == kind]
        if names:
            rows = db.session.query(column).filter_by(owned_by=owner_id).filter(column.in_(names))
            titles.update((kind, title) for title, in rows)
    return titles


def _publish_new(samples, errors):
    # Serialize overlapping web boots. Readers and ordinary content edits stay available.
    if db.engine.dialect.name == 'postgresql':
        db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cards.sample_publication'))"))
    else:
        db.session.execute(text('BEGIN IMMEDIATE'))

    previous = {row.sample_id: row for row in SamplePublication.query.all()}
    pending = []
    for key, item in samples.items():
        if key not in previous:
            pending.append(item)
        elif previous[key].fingerprint != item['fingerprint']:
            errors.append(f"{item['file']}: already published with this ID. Changes ignored.")
    if not pending:
        return 0

    owner, _ = sample_owner()
    if any(row.owner_id != owner.user_id for row in previous.values()):
        raise ValueError('The original publisher account changed. Check Cards ownership.')
    existing = _existing_titles(owner.user_id, pending)
    created = 0
    # Collections can refer to any deck in this deployment, regardless of filename.
    for item in sorted(pending, key=lambda entry: entry['type'] == 'collection'):
        title = (item['type'], item['title'])
        if title in existing:
            errors.append(f"{item['file']}: Cards already has a {item['type']} with that title.")
            continue
        try:
            # A bad item must not leave partial rows or block unrelated valid files.
            with db.session.begin_nested():
                _publish(owner.user_id, item)
        except ValueError as exc:
            errors.append(f"{item['file']}: {exc}")
        except SQLAlchemyError as exc:
            errors.append(f"{item['file']}: database rejected the item ({type(exc).__name__}).")
        else:
            existing.add(title)
            created += 1
    return created


def publish_samples(folder=SAMPLE_FOLDER):
    """Run in a fresh application context. A failed import is retried on the next boot."""
    samples, errors = read_samples(folder)
    created = 0
    if samples:
        try:
            with db.session.begin():
                created = _publish_new(samples, errors)
        except ValueError as exc:
            errors.append(str(exc))
        except SQLAlchemyError as exc:
            # Do not write SQL parameters or credentials to production logs.
            created = 0  # A failed commit rolls back even the successful items.
            errors.append(f'Database import rolled back ({type(exc).__name__}). Check migrations.')
    for message in errors:
        current_app.logger.warning('Sample publication: %s', message)
    if samples or errors:
        current_app.logger.info('Samples published=%d checked=%d warnings=%d', created, len(samples), len(errors))
    return created
