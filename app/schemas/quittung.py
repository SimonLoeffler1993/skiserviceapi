from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from enum import Enum 
from typing import Optional


class BezahlInfoSchema(BaseModel):
    Bezahlt: bool
    Bezahlt_Am: date | None = None
    Offener_Betrag: float | None = None


class QuittungBase(BaseModel):
    Name: str
    AnzAuftrag: int | None = None
    AnzVerleih: int | None = None
    Saison_ID: int
    Bezahlt_Am: date | None = None
    Erstellt_Am: date | None = None
    Ueberweisung: bool
    Bezahlt: bool
    BuchhaltungSync: bool
    LexID: str | None = None
    Storniert: bool = False
    Storniert_Am: date | None = None
    BezahlInfo: BezahlInfoSchema | None = None


class QuittungCreate(QuittungBase):
    pass


class QuittungUpdate(BaseModel):
    Name: str | None = None
    AnzAuftrag: int | None = None
    AnzVerleih: int | None = None
    Saison_ID: int | None = None
    Bezahlt_Am: date | None = None
    Erstellt_Am: date | None = None
    Ueberweisung: bool | None = None
    Bezahlt: bool | None = None
    BuchhaltungSync: bool | None = None
    LexID: str | None = None


def _lexware_modus() -> str | None:
    # Spät importieren, damit das Schema ohne Einstellungen/DB geladen werden kann
    from app.services.lexware_sync import lexware_modus
    return lexware_modus()

class QuittungRead(QuittungBase):
    ID: int
    Nummer: str | None = None
    NurExtern: bool | None = None
    # Lexware-Beleg von Hand zugewiesen, kann geändert oder aufgehoben werden
    ManuellZugewiesen: bool = False
    # Aktuelle Lexware Übertragung ("pdf" / "rechnung"), None wenn aus
    LexwareModus: str | None = Field(default_factory=_lexware_modus)
    # Bezahlt-Status wurde gerade aus Lexware in die Datenbank übernommen
    StatusAktualisiert: bool = False

    model_config = {
        "from_attributes": True
    }

class BezahltSetzen(BaseModel):
    """Bezahlt-Status eines Auftrags oder Verleihs von Hand setzen."""
    bezahlt: bool
    # Quittung und alle Positionen darauf ebenfalls ändern
    mit_quittung: bool = False
    # Nur bei "nicht bezahlt": nur diesen Auftrag oder Verleih von der Quittung nehmen.
    # Die übrigen Positionen bleiben bezahlt, eine dadurch leere Quittung wird storniert
    quittung_entfernen: bool = False
    # Nur bei "bezahlt" und ohne Quittung: in einer Fremdkasse bezahlt
    fremdkasse: bool = False

class QuittungNurExtern(BaseModel):
    # Genau eines von beiden: Saisonverleih oder Skiservice-Auftrag
    SaisonverleihID: Optional[int] = None
    AuftragID: Optional[int] = None
    LexOfficeID: str = Field(max_length=150)
    # Bestehende, von Hand zugewiesene Quittung durch diesen Beleg ersetzen
    ersetzen: bool = False

    @model_validator(mode="after")
    def pruefe_ziel(self):
        if (self.SaisonverleihID is None) == (self.AuftragID is None):
            raise ValueError("Bitte genau eines angeben: SaisonverleihID oder AuftragID.")
        return self

    model_config = {
        "from_attributes": True
    }

# Outputschema für einheitliche Antwort
class QuittungsTyp(str, Enum):
    Auftrag = "Auftrag"
    Verleih = "Verleih"
    Handware = "Handware"

class QuittungKundeSchema(BaseModel):
    # Bei Artikeln unterschiedlicher Kunden: "Sammelkunde" ohne Anschrift
    sammel: bool = False
    id: int | None = None
    name: str
    strasse: str | None = None
    plz: int | None = None
    ort: str | None = None

class QuittungOutSchema(BaseModel):
    id: int
    name: str
    # Angezeigte Quittungsnummer, z.B. "26/27Q12" (Altbestand: die ID)
    nummer: str = ""
    saison_ID: int
    bezahlt: bool 
    bezahlt_Am: date | None = None
    erstellt_Am: date | None = None
    ueberweisung: bool
    karte: bool
    bar: bool
    buchhaltungSync: bool
    lexID: str | None = None
    artikelgruppen: list[QuittungGruppeArtikel] = []
    nurExtern: bool = False
    storniert: bool = False
    storniert_Am: date | None = None
    kunde: QuittungKundeSchema | None = None

class QuittungGruppeArtikel(BaseModel):
    type: QuittungsTyp
    toID: int
    bezeichnung: str
    artikels: list[QuittungArtikelSchema] = []

class QuittungArtikelSchema(BaseModel):
    type: QuittungsTyp
    bezeichnung: str
    preis: float
    anzahl: int
    toID: int

class QuittungBezug(BaseModel):
    art: Literal["auftrag", "verleih"]
    id: int
    name: str | None = None

class QuittungListeEintrag(BaseModel):
    """Zeile der Quittungsliste im Center, mit Artikeln zum Aufklappen."""
    ID: int
    # Angezeigte Quittungsnummer, z.B. "26/27Q12"
    Nummer: str
    Name: str | None = None
    Erstellt_Am: date | None = None
    Bezahlt_Am: date | None = None
    Bezahlt: bool
    # z.B. "Bar" oder "EC, Überweisung"
    Zahlart: str
    Betrag: float
    # Kundenname bzw. "Sammelkunde"
    Kunde: str | None = None
    Bezuege: list[QuittungBezug] = []
    NurExtern: bool
    LexID: str | None = None
    BuchhaltungSync: bool
    Storniert: bool = False
    Storniert_Am: date | None = None
    KassiertVonName: str | None = None
    StorniertVonName: str | None = None
    artikelgruppen: list[QuittungGruppeArtikel] = []


# --- Lexware-Antworten, die unverändert an das Center gehen ------------------
# Nur die Felder, die das Center liest; alles Weitere aus Lexware bleibt über extra="allow" erhalten.

class LexwareBeleg(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    voucherType: str | None = None
    voucherStatus: str | None = None
    voucherNumber: str | None = None
    voucherDate: str | None = None
    contactName: str | None = None
    totalAmount: float | None = None
    openAmount: float | None = None
    currency: str | None = None


class LexwareBelegSeite(BaseModel):
    model_config = ConfigDict(extra="allow")
    content: list[LexwareBeleg] = []
    first: bool | None = None
    last: bool | None = None
    totalPages: int | None = None
    totalElements: int | None = None
    numberOfElements: int | None = None
    size: int | None = None
    number: int | None = None


class LexwareBezahlstatus(BaseModel):
    model_config = ConfigDict(extra="allow")
    openAmount: float | None = None
    paymentStatus: str | None = None
    currency: str | None = None
    voucherType: str | None = None
    voucherStatus: str | None = None
