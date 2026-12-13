"""artikelnummer fremdkasse

Artikelnummer der Fremdkasse (POS-Connector) an Skiservice-Leistungen und Saisonverleihpreisen.

Revision ID: b8d2f4a6c913
Revises: a7c3e9f1b524
Create Date: 2026-12-10 09:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b8d2f4a6c913"
down_revision: Union[str, Sequence[str], None] = "a7c3e9f1b524"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("dienstleistung", sa.Column("Artikelnummer", sa.String(64), nullable=True))
    op.add_column("saisonverleihpreise", sa.Column("Artikelnummer", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("saisonverleihpreise", "Artikelnummer")
    op.drop_column("dienstleistung", "Artikelnummer")
