from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PosConnector(Base):
    """
    Im Center registrierter (gekoppelter) POS-Connector. Nur registrierte Connectoren bekommen Daten
    (/posconnector/aufloesen, /uebergeben): sie tippen in eine Fremdkasse und können Vorgänge bezahlt setzen.
    Erkannt wird der Leser an seiner Chip-ID (MAC), ausgewiesen mit seinem Token (X-Posconnector-Token).
    """
    __tablename__ = "posconnector"
    ID: Mapped[int] = mapped_column(Integer, primary_key=True)
    # MAC des Lesers, z.B. "AA:BB:CC:DD:EE:FF"
    Chip_ID: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    # Zuletzt gemeldeter Name (nur zur Anzeige)
    Name: Mapped[str] = mapped_column(String(50), nullable=False)
    # SHA-256 des Tokens pk_…, das der Leser einmalig bei der Registrierung bekommt
    Token_Hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # Gesperrt = False: das Token bleibt beim Leser, wird aber abgewiesen
    Aktiv: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    Registriert_Am: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    Registriert_Von: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("benutzer.ID", ondelete="SET NULL", name="fk_posconnector_benutzer"), nullable=True)
    # Erste Meldung mit dem Token: der Leser hat es sicher gespeichert
    Bestaetigt_Am: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Was nach dem Eingeben in der Fremdkasse passiert: keine | verlauf | abgeholt | bezahlt_abgeholt, im Center und
    # im Leser änderbar. NULL = noch nicht abgeglichen, dann gilt der Wert, den der Leser mitschickt
    Rueckmeldung: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Betrieb ohne Handscanner: Vorgänge kommen nur aus dem Center, der fehlende Scanner ist kein Fehler.
    # Im Center und im Leser änderbar, NULL = noch nicht abgeglichen
    Ohne_Handscanner: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
