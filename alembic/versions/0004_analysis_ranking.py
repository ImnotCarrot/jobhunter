"""analysis and ranking: jobs.analysis_meta/analyzed_at/scored_at/feedback_at,
job_embeddings.text_hash/created_at

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30 21:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('analysis_meta', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('analyzed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('scored_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('feedback_at', sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table('job_embeddings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('text_hash', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('created_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('job_embeddings', schema=None) as batch_op:
        batch_op.drop_column('created_at')
        batch_op.drop_column('text_hash')
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.drop_column('feedback_at')
        batch_op.drop_column('scored_at')
        batch_op.drop_column('analyzed_at')
        batch_op.drop_column('analysis_meta')
