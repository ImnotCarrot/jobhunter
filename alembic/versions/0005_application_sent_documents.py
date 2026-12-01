"""tracking: applications.sent_cv_document_id / sent_letter_document_id

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('applications', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sent_cv_document_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sent_letter_document_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_applications_sent_cv_document_id_documents'), 'documents', ['sent_cv_document_id'], ['id'], ondelete='SET NULL')
        batch_op.create_foreign_key(batch_op.f('fk_applications_sent_letter_document_id_documents'), 'documents', ['sent_letter_document_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    with op.batch_alter_table('applications', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_applications_sent_letter_document_id_documents'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('fk_applications_sent_cv_document_id_documents'), type_='foreignkey')
        batch_op.drop_column('sent_letter_document_id')
        batch_op.drop_column('sent_cv_document_id')
