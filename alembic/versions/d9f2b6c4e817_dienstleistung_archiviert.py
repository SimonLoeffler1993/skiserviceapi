"""dienstleistung archiviert

Leistungen, die mit Skis verknüpft sind, werden archiviert statt gelöscht.

Revision ID: d9f2b6c4e817
Revises: c3e7a9b1d524
Create Date: 2026-12-11 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d9f2b6c4e817"
down_revision: Union[str, Sequence[str], None] = "c3e7a9b1d524"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("dienstleistung", sa.Column("Archiviert", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("dienstleistung", "Archiviert")
