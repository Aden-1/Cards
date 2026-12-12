"""Store feedback in the Cards database without account identifiers."""

from alembic import op
import sqlalchemy as sa


revision = '20261211020000'
down_revision = '20261211010000'
branch_labels = None
depends_on = None


def upgrade():
    # Use the database clock so timestamps are independent of device settings.
    op.create_table(
        'feedback',
        sa.Column('feedback_id', sa.Integer(), primary_key=True),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('page', sa.String(100)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('feedback')
