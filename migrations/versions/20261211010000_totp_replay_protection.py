"""Remember the last authenticator time step used by each account."""

from alembic import op
import sqlalchemy as sa


revision = '20261211010000'
down_revision = '20260917010000'
branch_labels = None
depends_on = None


def upgrade():
    # Existing authenticators start tracking usage on the next successful login.
    op.add_column('user', sa.Column('two_factor_totp_last_step', sa.BigInteger(), nullable=True))


def downgrade():
    op.drop_column('user', 'two_factor_totp_last_step')
