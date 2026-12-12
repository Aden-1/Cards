"""Store private counters for practice without saving typed answers."""

from alembic import op
import sqlalchemy as sa

revision = '20261212050000'
down_revision = '20261212040000'
branch_labels = None
depends_on = None


def upgrade():
    # A learner's private data follows their account lifecycle.
    op.create_table('practice_total',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('mode', sa.String(24), primary_key=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('correct', sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table('practice_total')
