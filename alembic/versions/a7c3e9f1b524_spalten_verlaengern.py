"""spalten verlaengern

Service-Name 100, Material-Saison 50, Auftrags- und Ski-Name 100
(Saisonname bis 50 + Kürzel bis 10 + Nummer).

Revision ID: a7c3e9f1b524
Revises: f4b8d1e6a352
Create Date: 2026-12-04 13:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7c3e9f1b524"
down_revision: Union[str, Sequence[str], None] = "f4b8d1e6a352"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (Tabelle, Spalte, alte Länge, neue Länge, nullable)
SPALTEN = [
    ("dienstleistung", "Service", 50, 100, False),
    ("eigenski", "Saison", 20, 50, True),
    ("eigenschuh", "Saison", 20, 50, True),
    ("ski", "Name", 15, 100, True),
    ("auftraege", "Name", 15, 100, False),
]


def upgrade() -> None:
    for tabelle, spalte, alt, neu, nullable in SPALTEN:
        op.alter_column(tabelle, spalte, existing_type=sa.String(alt), type_=sa.String(neu), existing_nullable=nullable)


def downgrade() -> None:
    # Schlägt fehl, wenn inzwischen längere Werte gespeichert sind
    for tabelle, spalte, alt, neu, nullable in SPALTEN:
        op.alter_column(tabelle, spalte, existing_type=sa.String(neu), type_=sa.String(alt), existing_nullable=nullable)
