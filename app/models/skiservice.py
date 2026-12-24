from sqlalchemy import Boolean, Integer, String, Double, Date, DateTime, TIMESTAMP, Text, ForeignKey, Numeric, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from datetime import date, datetime
from typing import Optional
from decimal import Decimal

from app.db.base import Base
from app.models.kunde import SkiKunde
from app.models.benutzer import Benutzer
from app.models.skiservicepreise import SkiServicePreise

class Ski(Base):
    __tablename__ = "ski"

    id: Mapped[int] = mapped_column("ID", Integer, primary_key=True)
    auftrag_id: Mapped[int] = mapped_column("Auftrag_ID", ForeignKey("auftraege.id", ondelete="CASCADE"), nullable=False)
    service: Mapped[str] = mapped_column("Service", Text, nullable=False)
    preis: Mapped[float] = mapped_column("Preis", Numeric(10,2), nullable=False)
    status: Mapped[Optional[int]] = mapped_column("Status", Integer)
    komentar: Mapped[Optional[str]] = mapped_column("komentar", Text)
    dabei: Mapped[Optional[int]] = mapped_column("dabei", Integer)
    fertig_date: Mapped[Optional[str]] = mapped_column("Fertig_Date", String(10))
    bindung_id: Mapped[int] = mapped_column("BindungID", Integer, default=0)
    bindung_check: Mapped[bool] = mapped_column("BindungCheck", Boolean, default=False)
    bindung_preis: Mapped[float] = mapped_column("BindungPreis", Numeric(10,2), nullable=False)
    name: Mapped[Optional[str]] = mapped_column("Name", String(100))
    band: Mapped[int] = mapped_column("Band", Integer, default=0)
    sack: Mapped[int] = mapped_column("Sack", Integer, default=0)
    bindung_status: Mapped[bool] = mapped_column("BindungStatus", Boolean, default=False)
    gepueft: Mapped[Optional[date]] = mapped_column("Gepueft", Date)
    # Gewählte Leistung (1 Leistung : n Ski), liefert u.a. die Artikelnummer der Fremdkasse.
    # Name und Preis bleiben zusätzlich als Kopie am Ski, damit alte Aufträge unverändert bleiben.
    dienstleistung_id: Mapped[Optional[int]] = mapped_column(
        "Dienstleistung_ID", ForeignKey("dienstleistung.id", ondelete="SET NULL"), nullable=True, index=True)
    # Bindungs-Leistung, die beim Beauftragen des Bindungschecks galt
    bindung_dienstleistung_id: Mapped[Optional[int]] = mapped_column(
        "Bindung_Dienstleistung_ID", ForeignKey("dienstleistung.id", ondelete="SET NULL"), nullable=True, index=True)
    dienstleistung: Mapped[Optional["SkiServicePreise"]] = relationship(
        "SkiServicePreise", foreign_keys=[dienstleistung_id], viewonly=True)
    bindung_dienstleistung: Mapped[Optional["SkiServicePreise"]] = relationship(
        "SkiServicePreise", foreign_keys=[bindung_dienstleistung_id], viewonly=True)

    @property
    def nur_bindung(self) -> bool:
        """Leistung „Kein Service“: nur Bindungscheck, mit der Bindungsprüfung ist der Ski fertig."""
        return bool(self.dienstleistung is not None and self.dienstleistung.KeinService)

    # Relation zu Auftrag
    auftrag: Mapped["Auftrag"] = relationship("Auftrag", back_populates="skis")
    # Bindungsdaten des Fahrers (nur bei Bindungscheck)
    bindungsdaten: Mapped[Optional["Bindungsdaten"]] = relationship("Bindungsdaten", back_populates="ski", uselist=False)


class Auftrag(Base):
    __tablename__ = "auftraege"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kunden_id: Mapped[int] = mapped_column("Kunden_ID", Integer, ForeignKey("adresse.ID"))
    start_date: Mapped[datetime] = mapped_column("Start_Date", TIMESTAMP, server_default=func.now())
    ende_date: Mapped[Optional[str]] = mapped_column("Ende_Date", String(150))
    # Status: "1" fertig, "2" abgeholt, alles andere (auch NULL) in Bearbeitung
    wie: Mapped[Optional[str]] = mapped_column("Wie", String(1))
    a_ski: Mapped[Optional[str]] = mapped_column("A_Ski", String(11))
    ettiket: Mapped[Optional[str]] = mapped_column("Ettiket", String(5))
    zu: Mapped[str] = mapped_column("ZU", String(10), nullable=False)
    fertig_date: Mapped[Optional[str]] = mapped_column("Fertig_Date", String(10))
    # Gewünschtes "Fertig bis", nicht die tatsächliche Abholung
    abhol_date: Mapped[Optional[str]] = mapped_column("Abhol_Date", String(10))
    # Tatsächliche Abholung, gehört zu Wie = "2"
    abgeholt_am: Mapped[Optional[date]] = mapped_column("Abgeholt_Am", Date)
    anzahlung: Mapped[Optional[str]] = mapped_column("Anzahlung", String(11))
    bezahlt: Mapped[str] = mapped_column("Bezahlt", String(11), default="nein")
    bezahlt_am: Mapped[Optional[date]] = mapped_column("Bezahlt_Am", Date)
    # Bezahlt in einer Fremdkasse (POS-Connector oder von Hand), "bezahlt" ist dann trotzdem "ja"
    bezahlt_fremdkasse: Mapped[bool] = mapped_column("Bezahlt_Fremdkasse", Boolean, nullable=False, default=False,
                                                     server_default=text("0"))
    benachrichtigt: Mapped[str] = mapped_column("Benachrichtigt", String(10), default="nein")
    abgerechnet: Mapped[Optional[int]] = mapped_column("Abgerechnet", Integer)
    uberweisung: Mapped[Optional[int]] = mapped_column("Uberweisung", Integer)
    name: Mapped[str] = mapped_column("Name", String(100))
    anz_leih: Mapped[Optional[int]] = mapped_column("AnzLeih", Integer)
    rabat: Mapped[Optional[float]] = mapped_column("Rabat", Double)
    rabat_name: Mapped[Optional[str]] = mapped_column("RabatName", String(25))
    rabat_waerung: Mapped[Optional[int]] = mapped_column("RabatWaerung", Integer)
    leih_versicherung: Mapped[Optional[int]] = mapped_column("Leih_Versicherung", Integer)
    quittung_id: Mapped[Optional[int]] = mapped_column("QuittungID", Integer)
    # Nachvollziehbarkeit, gesetzt von app/services/nachvollziehbarkeit.py
    angelegt_von: Mapped[Optional[int]] = mapped_column(
        "Angelegt_Von", Integer, ForeignKey("benutzer.ID", ondelete="SET NULL", name="fk_auftraege_angelegt_von"))
    geaendert_von: Mapped[Optional[int]] = mapped_column(
        "Geaendert_Von", Integer, ForeignKey("benutzer.ID", ondelete="SET NULL", name="fk_auftraege_geaendert_von"))
    geaendert_am: Mapped[Optional[datetime]] = mapped_column("Geaendert_Am", DateTime)
    angelegt_von_benutzer: Mapped[Optional[Benutzer]] = relationship(Benutzer, foreign_keys=[angelegt_von], viewonly=True, lazy="joined")
    geaendert_von_benutzer: Mapped[Optional[Benutzer]] = relationship(Benutzer, foreign_keys=[geaendert_von], viewonly=True, lazy="joined")

    @property
    def angelegt_von_name(self) -> Optional[str]:
        return self.angelegt_von_benutzer.Anzeigename if self.angelegt_von_benutzer else None

    @property
    def geaendert_von_name(self) -> Optional[str]:
        return self.geaendert_von_benutzer.Anzeigename if self.geaendert_von_benutzer else None

    # Relation zu Ski
    skis: Mapped[list["Ski"]] = relationship(Ski, back_populates="auftrag", cascade="all, delete-orphan")
    kunde: Mapped["SkiKunde"] = relationship("SkiKunde")

class AuftragNummer(Base):
    __tablename__ = "auftragnummer"
    NeuNr: Mapped[int] = mapped_column(Integer, primary_key=True)
    Jahr: Mapped[int] = mapped_column("Jahr", Integer, nullable=False)