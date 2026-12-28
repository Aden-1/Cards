"""Add independent star ratings for public curated collections."""

from alembic import op
import sqlalchemy as sa

revision = '20261223010000'
down_revision = '20261222010000'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'collection_rating',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('collection_id', sa.Integer(), nullable=False),
        sa.Column('rating', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('rating BETWEEN 1 AND 5', name='ck_collection_rating_range'),
        sa.ForeignKeyConstraint(['collection_id'], ['curated_collection.collection_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['user.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', 'collection_id'),
    )
    op.create_index('ix_collection_rating_collection_id', 'collection_rating', ['collection_id'])


def downgrade():
    op.drop_index('ix_collection_rating_collection_id', table_name='collection_rating')
    op.drop_table('collection_rating')
