"""Assign permanent links to existing and future learning content."""

from alembic import context, op
from migrations.offline_safety import require_empty_postgresql_source
import sqlalchemy as sa

from cards.urls import reserve_slug

revision = '20261212010000'
down_revision = '20261211020000'
branch_labels = None
depends_on = None

# Fixed identifiers only. Titles and generated slugs are always bound values.
CONTENT = (
    ('deck', 'deck_id', 'description', 'flashcards'),
    ('quiz', 'quiz_id', 'title', 'quiz'),
    ('curated_collection', 'collection_id', 'title', 'collection'),
)


def upgrade():
    connection = op.get_bind()
    op.create_table('reserved_link', sa.Column('digest', sa.String(64), primary_key=True))
    for table, key, title, kind in CONTENT:
        op.add_column(table, sa.Column('slug', sa.String(110)))
        # Oldest items get the unsuffixed name. Process one bounded batch at a time.
        last_id = 0
        require_empty_postgresql_source(table, 'permanent link backfill')
        while not context.is_offline_mode():
            rows = connection.execute(sa.text(
                f'SELECT {key}, {title} FROM {table} WHERE {key} > :last ORDER BY {key} LIMIT 500'
            ), {'last': last_id}).all()
            if not rows:
                break
            for last_id, name in rows:
                slug = reserve_slug(connection, kind, name)
                connection.execute(sa.text(f'UPDATE {table} SET slug=:slug WHERE {key}=:id'),
                                   {'slug': slug, 'id': last_id})
        # Avoid rebuilding SQLite tables and losing their search triggers.
        if connection.dialect.name == 'postgresql':
            op.alter_column(table, 'slug', nullable=False)
        op.create_index(f'ux_{table}_slug', table, ['slug'], unique=True)


def downgrade():
    for table, *_ in CONTENT:
        op.drop_index(f'ux_{table}_slug', table_name=table)
        op.drop_column(table, 'slug')
    op.drop_table('reserved_link')
