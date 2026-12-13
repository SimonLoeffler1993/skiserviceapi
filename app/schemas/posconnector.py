"""
POS-Connector: zwei ESP32 zwischen Handscanner und einer Fremdkasse. Der „Leser“ fragt bei einem
Skiservice- oder Verleih-Etikett die Positionen mit den Artikelnummern der Fremdkasse ab,
der „Tipper“ gibt sie dort wie ein Handscanner ein.
"""
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, model_validator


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
    # Gilt nur, solange für den Connector in der Datenbank nichts steht (siehe models/posconnector.py)
    rueckmeldung: Rueckmeldung = "verlauf"
    # Positionen ohne Artikelnummer, die der Leser übersprungen hat (für den Verlaufstext)
    uebersprungen: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=50)


class PosConnectorMeldung(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    # MAC des Lesers, daran wird er bei der Registrierung erkannt (ältere Firmware schickt sie nicht)
    chip_id: Annotated[
        Optional[Annotated[str, Field(max_length=32, pattern=r"^[0-9A-F:]{12,32}$")]],
        BeforeValidator(lambda w: w.strip().upper() if isinstance(w, str) else w),
    ] = None
    firmware: Optional[str] = Field(default=None, max_length=50)
    ip: Optional[str] = Field(default=None, max_length=50)
    usb_scanner: Optional[bool] = None
    # Tipper antwortet und ist von der Fremdkasse als Tastatur angenommen
    tipper: Optional[bool] = None
    tipper_firmware: Optional[str] = Field(default=None, max_length=50)
    # Selbst-Update von GitHub Pages (Leser und Tipper), wie beim Skiscanner
    update_faehig: bool = False
    update_status: Optional[str] = Field(default=None, max_length=20)
    update_fehler: Optional[str] = Field(default=None, max_length=200)
    # Im Leser eingestellter Vermerk nach dem Eingeben (ältere Firmware schickt ihn hier nicht)
    rueckmeldung: Optional[Rueckmeldung] = None
    # In der Web-Oberfläche des Lesers geändert und noch nicht übernommen: dann gilt der Wert des Lesers
    rueckmeldung_geaendert: bool = False


# ja = registriert und vom Leser bestätigt, uebertragung = registriert, Token noch nicht beim Leser
# angekommen bzw. bestätigt, abgelaufen = Token nicht übergeben (API neu gestartet oder 10 min vorbei),
# gesperrt = im Center gesperrt, nein = nicht registriert
RegistrierungStatus = Literal["ja", "uebertragung", "abgelaufen", "gesperrt", "nein"]


class PosConnectorGeraet(PosConnectorMeldung):
    # Eindeutig je Gerät: chip_id, bei alter Firmware "name:<Name>". Pfad für Update und Registrieren
    kennung: str
    # None = nur aus der Registrierung bekannt, hat sich in den letzten 24 h nicht gemeldet
    zuletzt: Optional[datetime] = None
    verbunden: bool
    schluessel: Optional[str] = None
    update_angefordert: Optional[datetime] = None
    registriert: RegistrierungStatus = "nein"
    registrierung_id: Optional[int] = None
    registriert_am: Optional[datetime] = None
    registriert_von: Optional[str] = None


class PosMeldenAntwort(BaseModel):
    """Antwort an den Leser auf /melden."""
    status: Literal["ok", "fehler"]
    datenbank: bool
    # Nur bei "true": im Center wurde ein Firmware-Update angestoßen
    update: Optional[bool] = None
    # ja | gesperrt | nein. Bei "nein" verwirft der Leser ein gespeichertes Token
    registriert: Literal["ja", "gesperrt", "nein"] = "nein"
    # Einmalig nach der Registrierung im Center: das Token, das der Leser ab jetzt mitschickt
    registrierung: Optional[str] = None
    # Nur bei registriert = "ja": der gültige Vermerk nach dem Eingeben, der Leser übernimmt ihn
    rueckmeldung: Optional[Rueckmeldung] = None


class PosRegistrierungAendern(BaseModel):
    """Nur die angegebenen Felder werden geändert."""
    aktiv: Optional[bool] = None
    rueckmeldung: Optional[Rueckmeldung] = None

    @model_validator(mode="after")
    def _etwas_angegeben(self):
        if self.aktiv is None and self.rueckmeldung is None:
            raise ValueError("aktiv oder rueckmeldung angeben")
        return self
