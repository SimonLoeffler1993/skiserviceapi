"""ski dienstleistung

Feste Zuordnung Ski → Leistung (dienstleistung, 1:n) statt Abgleich über den Namen, für die
Artikelnummer der Fremdkasse (POS-Connector). Bindung_Dienstleistung_ID hält die Bindungs-Leistung,
die beim Anlegen galt. Alte Ski werden hier einmalig über den exakten Namen zugeordnet,
nur wenn der Name in dienstleistung eindeutig ist.

Revision ID: c3e7a9b1d524
Revises: b8d2f4a6c913
Create Date: 2026-12-10 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3e7a9b1d524"
down_revision: Union[str, Sequence[str], None] = "b8d2f4a6c913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SPALTEN = ("Dienstleistung_ID", "Bindung_Dienstleistung_ID")


def upgrade() -> None:
    for spalte in SPALTEN:
        op.add_column("ski", sa.Column(spalte, sa.Integer(), nullable=True))
        op.create_index(f"ix_ski_{spalte.lower()}", "ski", [spalte])
        op.create_foreign_key(f"fk_ski_{spalte.lower()}", "ski", "dienstleistung", [spalte], ["id"], ondelete="SET NULL")

    # Einmalige Zuordnung der bestehenden Ski über den Namen (doppelte Namen bleiben leer)
    op.execute("""
        UPDATE ski s
        JOIN (
            SELECT MIN(id) AS id, TRIM(Service) AS name
            FROM dienstleistung
            GROUP BY TRIM(Service)
            HAVING COUNT(*) = 1
        ) d ON TRIM(s.Service) = d.name
        SET s.Dienstleistung_ID = d.id
    """)
    # Bindungscheck: die aktuelle Bindungs-Leistung
    op.execute("""
        UPDATE ski s
        CROSS JOIN (SELECT MIN(id) AS id FROM dienstleistung WHERE `Check` = 1) b
        SET s.Bindung_Dienstleistung_ID = b.id
        WHERE s.BindungCheck = 1 AND b.id IS NOT NULL
    """)


def downgrade() -> None:
    for spalte in SPALTEN:
        op.drop_constraint(f"fk_ski_{spalte.lower()}", "ski", type_="foreignkey")
        op.drop_index(f"ix_ski_{spalte.lower()}", table_name="ski")
        op.drop_column("ski", spalte)
