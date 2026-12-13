"""posconnector rueckmeldung

Was nach dem Eingeben in der Fremdkasse mit dem Vorgang passiert, je POS-Connector, im Center und im Leser
einstellbar. NULL = noch nicht mit dem Leser abgeglichen, dann gilt der Wert, den er mitschickt.

Revision ID: a7d4e2c9b631
Revises: e6b3c8a1f492
Create Date: 2026-12-13 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d4e2c9b631"
down_revision: Union[str, Sequence[str], None] = "e6b3c8a1f492"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posconnector", sa.Column("Rueckmeldung", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("posconnector", "Rueckmeldung")
