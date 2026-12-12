"""Keep each learner's starred cards private."""

from alembic import op
import sqlalchemy as sa

revision = '20261212030000'
down_revision = '20261212020000'
branch_labels = None
depends_on = None


def upgrade():
    # Removing a card or account also removes its stars.
    op.create_table('card_star',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('card_id', sa.Integer(), sa.ForeignKey('card.card_id', ondelete='CASCADE'), primary_key=True),
    )


def downgrade():
    op.drop_table('card_star')
