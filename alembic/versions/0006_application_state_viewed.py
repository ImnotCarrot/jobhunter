"""applications.state: add 'viewed'

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD = ('new', 'interesting', 'preparing', 'ready', 'applied', 'interview', 'offer', 'rejected', 'discarded')
_NEW = ('new', 'viewed') + _OLD[1:]


def _enum(values: tuple[str, ...]) -> sa.Enum:
    return sa.Enum(*values, name='application_state', native_enum=False, create_constraint=True, length=20)


def upgrade() -> None:
    with op.batch_alter_table('applications', schema=None, recreate='always') as batch_op:
        batch_op.alter_column('state', existing_type=_enum(_OLD), type_=_enum(_NEW), existing_nullable=False)


def downgrade() -> None:
    op.execute("UPDATE applications SET state = 'new' WHERE state = 'viewed'")
    with op.batch_alter_table('applications', schema=None, recreate='always') as batch_op:
        batch_op.alter_column('state', existing_type=_enum(_NEW), type_=_enum(_OLD), existing_nullable=False)
