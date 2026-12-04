from datetime import date

from pydantic import BaseModel


class BerichtLeistung(BaseModel):
    """Eine Leistung eines Auftrags: der Service eines Skis oder sein Bindungscheck."""
    ski_name: str
    leistung: str
    preis: float
    erledigt: bool
    erledigt_am: date | None = None


class BerichtAuftrag(BaseModel):
    id: int
    name: str
    angenommen: date | None = None
    status: str
    abgeholt_am: date | None = None
    bezahlt: bool
    leistungen: list[BerichtLeistung] = []


class ServiceAnzahl(BaseModel):
    service: str
    erledigt: int = 0
    offen: int = 0
    gesamt: int = 0
    summe: float = 0


class Kundenbericht(BaseModel):
    kunde_id: int
    kunde_name: str
    von: date | None = None
    bis: date | None = None
    auftraege: list[BerichtAuftrag] = []
    zusammenfassung: list[ServiceAnzahl] = []
    gesamt_auftraege: int = 0
    gesamt_skis: int = 0
    gesamt_leistungen: int = 0
    gesamt_summe: float = 0
