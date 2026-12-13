"""Remember which repository samples have already been published."""
from alembic import op
import sqlalchemy as sa

revision = '20261212060000'
down_revision = '20261212050000'
branch_labels = None
depends_on = None


def upgrade():
    # A removed item leaves its import ID behind without retaining its content.
    op.create_table(
        'sample_publication',
        sa.Column('sample_id', sa.String(100), primary_key=True),
        sa.Column('fingerprint', sa.String(64), nullable=False),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('user.user_id', ondelete='SET NULL')),
        sa.Column('deck_id', sa.Integer(), sa.ForeignKey('deck.deck_id', ondelete='SET NULL')),
        sa.Column('quiz_id', sa.Integer(), sa.ForeignKey('quiz.quiz_id', ondelete='SET NULL')),
        sa.Column('collection_id', sa.Integer(), sa.ForeignKey('curated_collection.collection_id', ondelete='SET NULL')),
    )


def downgrade():
    op.drop_table('sample_publication')
