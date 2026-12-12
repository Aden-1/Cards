"""Stable, human-readable URLs for public learning content."""

import hashlib
import re
import secrets
import unicodedata

from sqlalchemy import text


def title_slug(value):
    normalized = unicodedata.normalize('NFKD', value or '')
    ascii_value = normalized.encode('ascii', 'ignore').decode('ascii').lower()
    slug = re.sub(r'[^a-z0-9]+', '-', ascii_value).strip('-')
    return slug[:80].rstrip('-') or 'untitled'


def reserve_slug(connection, kind, title):
    """Claim a name atomically, even when two workers save the same title."""
    base = title_slug(title)
    # Old public links end in a numeric ID. Keep that namespace for redirects.
    if base.isdigit() or re.search(r'-[0-9]+$', base):
        base += '-' + kind
    for suffix in ('', '-v2', '-v3', '-' + secrets.token_hex(6) + 'x'):
        slug = base + suffix
        # Keep a digest after deletion so old links never open someone else's work.
        digest = hashlib.sha256(f'{kind}/{slug}'.encode()).hexdigest()
        result = connection.execute(text(
            'INSERT INTO reserved_link (digest) VALUES (:digest) '
            'ON CONFLICT (digest) DO NOTHING RETURNING digest'
        ), {'digest': digest})
        if result.scalar():
            return slug
    raise RuntimeError('Could not reserve a permanent link.')


def deck_url_slug(deck):
    return deck['slug'] if isinstance(deck, dict) else deck.slug


def quiz_url_slug(quiz):
    return quiz['slug'] if isinstance(quiz, dict) else quiz.slug


def id_from_url_slug(value):
    # Bound legacy IDs to PostgreSQL's positive integer range.
    match = re.fullmatch(r'[a-z0-9][a-z0-9-]*-([1-9][0-9]{0,9})', (value or '').lower())
    if match and int(match[1]) <= 2147483647:
        return int(match[1])
    return None
