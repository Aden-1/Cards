"""Persist quiz drafts, deadlines, and one recoverable final result.

Revision ID: 20260917010000
Revises: 20260715070000
"""

from alembic import context, op
import sqlalchemy as sa


revision = '20260917010000'
down_revision = '20260715070000'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('quiz_attempt', sa.Column('deadline_at', sa.DateTime(), nullable=True))
    op.add_column('quiz_attempt', sa.Column('display_questions_json', sa.Text(), nullable=True))
    op.add_column('quiz_attempt', sa.Column(
        'saved_answers_json', sa.Text(), nullable=False, server_default=sa.text("'{}'"),
    ))
    op.add_column('quiz_attempt', sa.Column('finalized_at', sa.DateTime(), nullable=True))
    op.add_column('quiz_attempt', sa.Column('final_result_json', sa.Text(), nullable=True))
    op.add_column('quiz_result', sa.Column('attempt_token', sa.String(length=64), nullable=True))
    op.create_index('ux_quiz_result_attempt_token', 'quiz_result', ['attempt_token'], unique=True)

    if not context.is_offline_mode():
        dialect = op.get_bind().dialect.name
        if dialect == 'postgresql':
            op.execute(sa.text(
                "UPDATE quiz_attempt SET deadline_at = created_at + "
                "(time_limit_seconds * INTERVAL '1 second') "
                "WHERE time_limit_seconds IS NOT NULL"
            ))
        elif dialect == 'sqlite':
            op.execute(sa.text(
                "UPDATE quiz_attempt SET deadline_at = "
                "datetime(created_at, '+' || time_limit_seconds || ' seconds') "
                "WHERE time_limit_seconds IS NOT NULL"
            ))


def downgrade():
    op.drop_index('ux_quiz_result_attempt_token', table_name='quiz_result')
    if context.is_offline_mode():
        op.drop_column('quiz_result', 'attempt_token')
        for column in (
            'final_result_json', 'finalized_at', 'saved_answers_json',
            'display_questions_json', 'deadline_at',
        ):
            op.drop_column('quiz_attempt', column)
    else:
        with op.batch_alter_table('quiz_result') as batch:
            batch.drop_column('attempt_token')
        with op.batch_alter_table('quiz_attempt') as batch:
            for column in (
                'final_result_json', 'finalized_at', 'saved_answers_json',
                'display_questions_json', 'deadline_at',
            ):
                batch.drop_column(column)
