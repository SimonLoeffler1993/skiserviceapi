"""dienstleistung kein service

Leistung „Kein Service“: der Ski bekommt nur einen Bindungscheck, Preis fest 0 €.

Revision ID: a3f7c1e9d482
Revises: c8f3a5d1e927
Create Date: 2026-12-23 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a3f7c1e9d482"
down_revision: Union[str, Sequence[str], None] = "c8f3a5d1e927"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("dienstleistung", sa.Column("KeinService", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("dienstleistung", "KeinService")
