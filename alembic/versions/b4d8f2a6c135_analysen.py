"""analysen

Revision ID: b4d8f2a6c135
Revises: a3f7c1e9d482
Create Date: 2026-12-26 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b4d8f2a6c135"
down_revision: Union[str, Sequence[str], None] = "a3f7c1e9d482"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analysen",
        sa.Column("ID", sa.Integer(), primary_key=True),
        sa.Column("Name", sa.String(100), nullable=False),
        sa.Column("Konfiguration", sa.Text(), nullable=False),
        sa.Column("Angelegt_Von", sa.Integer(), nullable=True),
        sa.Column("Angelegt_Am", sa.DateTime(), nullable=False),
        sa.Column("Geaendert_Am", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["Angelegt_Von"], ["benutzer.ID"], name="fk_analysen_angelegt_von", ondelete="SET NULL"),
    )


def downgrade() -> None:
    op.drop_table("analysen")
