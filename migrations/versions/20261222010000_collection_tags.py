"""Allow collections to carry tags without rewriting existing rows."""

from alembic import op
import sqlalchemy as sa

revision = '20261222010000'
down_revision = '20261212070000'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('curated_collection', sa.Column('tags', sa.String(255), nullable=True))


def downgrade():
    with op.batch_alter_table('curated_collection') as batch:
        batch.drop_column('tags')
