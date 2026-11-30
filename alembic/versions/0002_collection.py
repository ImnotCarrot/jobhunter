"""collection: job tracking columns, run status/stats, http cache

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-30 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('http_cache',
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('etag', sa.String(length=255), nullable=True),
    sa.Column('last_modified', sa.String(length=100), nullable=True),
    sa.Column('body', sa.LargeBinary(), nullable=False),
    sa.Column('content_type', sa.String(length=100), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('url', name=op.f('pk_http_cache'))
    )
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('seniority_reason', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('is_relevant', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('relevance_reason', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('missing_runs', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('scope', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('duplicate_of_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_jobs_is_relevant'), ['is_relevant'], unique=False)
        batch_op.create_index(batch_op.f('ix_jobs_duplicate_of_id'), ['duplicate_of_id'], unique=False)
        batch_op.create_index('ix_jobs_source_scope_active', ['source', 'scope', 'is_active'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_jobs_duplicate_of_id_jobs'), 'jobs', ['duplicate_of_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('status', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('stats', sa.JSON(), nullable=True))

    # Quitar los server_default (los pone el ORM); solo hacían falta para filas existentes.
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.alter_column('is_relevant', server_default=None)
        batch_op.alter_column('missing_runs', server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_column('stats')
        batch_op.drop_column('status')

    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_jobs_duplicate_of_id_jobs'), type_='foreignkey')
        batch_op.drop_index('ix_jobs_source_scope_active')
        batch_op.drop_index(batch_op.f('ix_jobs_duplicate_of_id'))
        batch_op.drop_index(batch_op.f('ix_jobs_is_relevant'))
        batch_op.drop_column('duplicate_of_id')
        batch_op.drop_column('scope')
        batch_op.drop_column('missing_runs')
        batch_op.drop_column('relevance_reason')
        batch_op.drop_column('is_relevant')
        batch_op.drop_column('seniority_reason')

    op.drop_table('http_cache')
