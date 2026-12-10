"""
POS-Connector: zwei ESP32 zwischen Handscanner und einer Fremdkasse. Der „Leser“ fragt bei einem
Skiservice- oder Verleih-Etikett die Positionen mit den Artikelnummern der Fremdkasse ab,
der „Tipper“ gibt sie dort wie ein Handscanner ein.
"""
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints


def _artikelnummer(wert):
    """Leer bzw. nur Leerzeichen wird zu None (keine Zuordnung)."""
    if isinstance(wert, str):
        wert = wert.strip()
        return wert or None
    return wert


# Der Tipper gibt sie als Tastatur ein: nur druckbares ASCII ohne Leerzeichen
Artikelnummer = Annotated[
    Optional[Annotated[str, Field(max_length=64, pattern=r"^[\x21-\x7E]+$")]],
    BeforeValidator(_artikelnummer),
]

Rueckmeldung = Literal["keine", "verlauf", "abgeholt", "bezahlt_abgeholt"]


class PosAufloesenAnfrage(BaseModel):
    code: str = Field(min_length=1, max_length=500)


class PosPosition(BaseModel):
    artikelnummer: str
    bezeichnung: str
    menge: int
    # Nur zur Anzeige: die Fremdkasse rechnet mit ihren eigenen Artikelpreisen
    preis: Optional[float] = None


class PosAufloesung(BaseModel):
    # fremd = kein Etikett der Skiservice-App, der Leser reicht den Code unverändert durch
    art: Literal["service", "verleih", "fremd"]
    vorgang_id: Optional[int] = None
    name: Optional[str] = None
    kunde: Optional[str] = None
    positionen: list[PosPosition] = []
    # Positionen ohne Artikelnummer (und ohne Ersatz-Artikelnummer): der Leser überspringt sie
    fehlend: list[str] = []
    # Schon bezahlt oder auf einer Quittung: wird nicht noch einmal eingegeben
    bezahlt: bool = False
    # Vorgang oder Etikett nicht gefunden
    fehler: Optional[str] = None
    # Gleicher Vorgang innerhalb dieser Zeit noch einmal gescannt: nicht noch einmal eingeben
    sperre_sekunden: int = 30


class PosUebergabe(BaseModel):
    art: Literal["service", "verleih"]
    vorgang_id: int
    rueckmeldung: Rueckmeldung = "verlauf"
    # Positionen ohne Artikelnummer, die der Leser übersprungen hat (für den Verlaufstext)
    uebersprungen: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=50)


class PosConnectorMeldung(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    firmware: Optional[str] = Field(default=None, max_length=50)
    ip: Optional[str] = Field(default=None, max_length=50)
    usb_scanner: Optional[bool] = None
    # Tipper antwortet und ist von der Fremdkasse als Tastatur angenommen
    tipper: Optional[bool] = None


class PosConnectorGeraet(PosConnectorMeldung):
    zuletzt: datetime
    verbunden: bool
    schluessel: Optional[str] = None
