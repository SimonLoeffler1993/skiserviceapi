"""posconnector ohne handscanner

Betrieb ohne Handscanner je POS-Connector (Vorgänge kommen nur aus dem Center), im Center und im Leser
einstellbar. NULL = noch nicht mit dem Leser abgeglichen.

Revision ID: b5e1c8d3f740
Revises: a7d4e2c9b631
Create Date: 2026-12-13 21:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b5e1c8d3f740"
down_revision: Union[str, Sequence[str], None] = "a7d4e2c9b631"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posconnector", sa.Column("Ohne_Handscanner", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("posconnector", "Ohne_Handscanner")
