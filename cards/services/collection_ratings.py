"""Independent star ratings for public curated collections."""

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError

from ..models import CollectionRating, CuratedCollection, User, db


def collection_rating_summary(collection_id, user_id=None):
    """Return the public totals and the signed-in learner's own rating."""
    count, average = db.session.query(
        func.count(CollectionRating.user_id),
        func.avg(CollectionRating.rating),
    ).filter_by(collection_id=collection_id).one()
    my_rating = None
    if user_id is not None:
        record = db.session.get(CollectionRating, (user_id, collection_id))
        my_rating = record.rating if record else None
    return {
        'rating_count': int(count or 0),
        'average_rating': round(float(average or 0), 1),
        'my_rating': my_rating,
    }


def rate_public_collection(collection_id, user_id, rating):
    """Create or update one learner's vote for a currently public collection."""
    if not collection_id or rating not in range(1, 6):
        return None
    for _ in range(3):
        try:
            collection = db.session.query(CuratedCollection).join(
                User, User.user_id == CuratedCollection.owned_by,
            ).filter(
                CuratedCollection.collection_id == collection_id,
                CuratedCollection.is_public.is_(True),
                User.is_active.is_(True),
            ).first()
            # Private previews and inactive creators never accept votes.
            if not collection:
                return None
            collection_slug = collection.slug
            # Upsert the composite key so simultaneous first votes cannot race.
            insert = (
                sqlite_insert if db.engine.dialect.name == 'sqlite'
                else postgres_insert
            )
            statement = insert(CollectionRating).values(
                user_id=user_id, collection_id=collection_id, rating=rating,
            )
            db.session.execute(statement.on_conflict_do_update(
                index_elements=['user_id', 'collection_id'],
                set_={
                    'rating': statement.excluded.rating,
                    'updated_at': func.now(),
                },
            ))
            db.session.commit()
            summary = collection_rating_summary(collection_id, user_id)
            return {
                'collection_slug': collection_slug,
                'rating': rating,
                'count': summary['rating_count'],
                'average': summary['average_rating'],
            }
        except (IntegrityError, OperationalError):
            # Retry a transient lock or a row deleted between check and write.
            db.session.rollback()
    return None
