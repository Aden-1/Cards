"""Look up all ratings for one deck or quiz without scanning every user."""
from alembic import op

revision = '20261212070000'
down_revision = '20261212060000'
branch_labels = None
depends_on = None


def upgrade():
    # Keep the primary keys for one rating per user. Previews use the other direction.
    op.create_index('ix_deck_rating_deck_id', 'deck_rating', ['deck_id'])
    op.create_index('ix_quiz_rating_quiz_id', 'quiz_rating', ['quiz_id'])


def downgrade():
    op.drop_index('ix_quiz_rating_quiz_id', table_name='quiz_rating')
    op.drop_index('ix_deck_rating_deck_id', table_name='deck_rating')
