"""Keep a private preparation deadline for each deck."""

from alembic import op
import sqlalchemy as sa

revision = '20261212040000'
down_revision = '20261212030000'
branch_labels = None
depends_on = None


def upgrade():
    # A learner's private data follows their account lifecycle.
    op.create_table('exam_plan',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('deck_id', sa.Integer(), sa.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('exam_date', sa.Date(), nullable=False),
    )


def downgrade():
    op.drop_table('exam_plan')
