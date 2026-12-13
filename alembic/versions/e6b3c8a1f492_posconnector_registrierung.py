"""posconnector registrierung

POS-Connectoren müssen im Center registriert (gekoppelt) sein, bevor sie Daten bekommen.

Revision ID: e6b3c8a1f492
Revises: d9f2b6c4e817
Create Date: 2026-12-11 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e6b3c8a1f492"
down_revision: Union[str, Sequence[str], None] = "d9f2b6c4e817"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "posconnector",
        sa.Column("ID", sa.Integer(), nullable=False),
        sa.Column("Chip_ID", sa.String(length=32), nullable=False),
        sa.Column("Name", sa.String(length=50), nullable=False),
        sa.Column("Token_Hash", sa.String(length=64), nullable=False),
        sa.Column("Aktiv", sa.Boolean(), nullable=False),
        sa.Column("Registriert_Am", sa.DateTime(), nullable=False),
        sa.Column("Registriert_Von", sa.Integer(), nullable=True),
        sa.Column("Bestaetigt_Am", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["Registriert_Von"], ["benutzer.ID"], name="fk_posconnector_benutzer", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("ID"),
        sa.UniqueConstraint("Chip_ID"),
        sa.UniqueConstraint("Token_Hash"),
    )


def downgrade() -> None:
    op.drop_table("posconnector")
