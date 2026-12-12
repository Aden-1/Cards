"""Least-privilege authorization and audit-safe authorization logging."""

from __future__ import annotations

import json

from flask import current_app, has_request_context, request
from sqlalchemy import exists, or_


ROLE_STANDARD = 'standard'
ROLE_MODERATOR = 'moderator'
ROLE_ADMIN = 'admin'


def current_deck_read_filter(user_id):
    """SQL predicate for current direct read access, excluding saved progress."""
    from ..models import Deck, DeckCollaborator

    permissions = [Deck.is_public.is_(True)]
    if user_id is not None:
        permissions.extend((
            Deck.owned_by == user_id,
            exists().where(
                (DeckCollaborator.deck_id == Deck.deck_id)
                & (DeckCollaborator.user_id == user_id)
            ),
        ))
    return Deck.is_suspended.is_(False) & or_(*permissions)


def current_readable_deck(deck_id, user_id=None, share_token=None):
    """Resolve direct access or a valid, deck-bound unlisted view capability."""
    from ..models import Deck, DeckShareLink, db

    if not deck_id:
        return None
    if share_token is not None:
        if not share_token:
            return None
        link = db.session.get(DeckShareLink, share_token)
        if not link or link.deck_id != deck_id or link.permission not in ('view', 'copy'):
            return None
        return Deck.query.filter_by(deck_id=deck_id, is_suspended=False).first()
    return Deck.query.filter(Deck.deck_id == deck_id, current_deck_read_filter(user_id)).first()


def has_role(user, *roles) -> bool:
    return bool(user and user.is_active and user.role in roles)


def can_manage_accounts(user) -> bool:
    return has_role(user, ROLE_ADMIN)


def can_moderate_public_content(user) -> bool:
    return has_role(user, ROLE_MODERATOR, ROLE_ADMIN)


def audit_event(event, actor, outcome, *, target_type=None, target_id=None, **fields):
    """Emit only bounded identifiers and outcome metadata, never credentials."""
    payload = {
        'event': event,
        'actor_id': actor.user_id if actor else None,
        'outcome': outcome,
    }
    if target_type is not None:
        payload['target_type'] = target_type
    if target_id is not None:
        payload['target_id'] = target_id
    payload.update(fields)
    current_app.logger.info(
        'audit_event=%s',
        json.dumps(payload, sort_keys=True, separators=(',', ':')),
    )
    # Operational audit history must remain queryable after its actor or
    # target account is deleted, so the model intentionally has no foreign
    # keys. Never let logging failure undo a completed user action.
    try:
        from ..models import AuditLog, db

        metadata = json.dumps(fields, sort_keys=True, separators=(',', ':')) if fields else None
        db.session.add(AuditLog(
            actor_id=payload['actor_id'], event=event, outcome=outcome,
            target_type=target_type, target_id=str(target_id) if target_id is not None else None,
            ip_address=(request.remote_addr if has_request_context() else None),
            metadata_json=metadata,
        ))
        db.session.commit()
    except Exception:
        # The structured application log remains available if the database is
        # unavailable. Avoid exposing or re-raising operational logging errors.
        try:
            db.session.rollback()
        except Exception:
            pass
        current_app.logger.exception('audit_log_persistence_failed event=%s', event)
