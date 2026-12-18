"""bezahlt fremdkasse

Merkmal "über eine Fremdkasse bezahlt" an Auftrag und Saisonverleih. Bezahlt bleibt daneben gesetzt.
Bestehende Vorgänge werden aus dem Verlauf nachgetragen: zuletzt per Fremdkasse bezahlt, noch bezahlt, ohne Quittung.

Revision ID: c8f3a5d1e927
Revises: b5e1c8d3f740
Create Date: 2026-12-18 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c8f3a5d1e927"
down_revision: Union[str, Sequence[str], None] = "b5e1c8d3f740"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _letztes_bezahlt_ereignis_fremdkasse(spalte: str, id_spalte: str) -> str:
    # Das jüngste bezahlt/unbezahlt-Ereignis des Vorgangs ist "bezahlt" mit Text "Fremdkasse"
    return f"""
        EXISTS (
            SELECT 1 FROM ereignisse e
            WHERE e.{spalte} = {id_spalte} AND e.Art = 'bezahlt' AND e.Text = 'Fremdkasse'
              AND NOT EXISTS (
                  SELECT 1 FROM ereignisse s
                  WHERE s.{spalte} = {id_spalte} AND s.Art IN ('bezahlt', 'unbezahlt') AND s.ID > e.ID
              )
        )
    """


def upgrade() -> None:
    op.add_column("auftraege", sa.Column("Bezahlt_Fremdkasse", sa.Boolean(), nullable=False,
                                         server_default=sa.text("0")))
    op.add_column("saisonverleih", sa.Column("Bezahlt_Fremdkasse", sa.Boolean(), nullable=False,
                                             server_default=sa.text("0")))
    op.execute(f"""
        UPDATE auftraege SET Bezahlt_Fremdkasse = 1
        WHERE LOWER(Bezahlt) = 'ja' AND QuittungID IS NULL
          AND {_letztes_bezahlt_ereignis_fremdkasse("Auftrag_ID", "auftraege.id")}
    """)
    op.execute(f"""
        UPDATE saisonverleih SET Bezahlt_Fremdkasse = 1
        WHERE Bezahlt = 1 AND QuittungID IS NULL
          AND {_letztes_bezahlt_ereignis_fremdkasse("Verleih_ID", "saisonverleih.ID")}
    """)


def downgrade() -> None:
    op.drop_column("saisonverleih", "Bezahlt_Fremdkasse")
    op.drop_column("auftraege", "Bezahlt_Fremdkasse")
