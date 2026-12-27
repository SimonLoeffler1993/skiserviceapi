"""
Zeilen sperren, bevor sie gelesen und geändert werden. So sehen gleichzeitige Anfragen (z.B. zwei Tablets
am selben Auftrag) immer den Stand nach der jeweils anderen.
"""
from collections.abc import Iterable

from sqlalchemy.orm import InstrumentedAttribute, Session


def sperre(db: Session, id_spalte: InstrumentedAttribute, ids: Iterable[int]) -> None:
    """
    Sperrt die Zeilen bis zum Commit bzw. Rollback, z.B. sperre(db, Auftrag.id, [5]).

    Muss die ERSTE Abfrage der Transaktion sein: Schon ein normales SELECT legt den Stand fest, den die Transaktion
    sieht. Eine Sperre danach wartet zwar, MariaDB meldet dann aber „Record has changed since last read“ (1020).
    Nur die ID abfragen: das ganze Objekt würde über seine Joins auch den Benutzer sperren.
    Nach ID sortiert, damit sich zwei Anfragen nicht gegenseitig blockieren.
    """
    eindeutig = sorted(set(ids))
    if eindeutig:
        db.query(id_spalte).filter(id_spalte.in_(eindeutig)).order_by(id_spalte).with_for_update().all()


def sperre_alle(db: Session, id_spalte: InstrumentedAttribute) -> None:
    """Wie sperre(), für alle Zeilen einer kleinen Tabelle (z.B. Preise), wenn eine Regel über mehrere Zeilen gilt."""
    db.query(id_spalte).order_by(id_spalte).with_for_update().all()
