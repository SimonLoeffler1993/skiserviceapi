from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Analyse(Base):
    """Gespeicherte Auswertung aus dem Expertenmodus der Analysen, für alle mit dem Recht sichtbar."""
    __tablename__ = "analysen"
    ID: Mapped[int] = mapped_column(Integer, primary_key=True)
    Name: Mapped[str] = mapped_column(String(100), nullable=False)
    # JSON nach schemas/analysen.py: AnalyseKonfiguration
    Konfiguration: Mapped[str] = mapped_column(Text, nullable=False)
    Angelegt_Von: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("benutzer.ID", ondelete="SET NULL", name="fk_analysen_angelegt_von"), nullable=True)
    Angelegt_Am: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    Geaendert_Am: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
