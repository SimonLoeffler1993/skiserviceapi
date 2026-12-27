from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator

MAX_ZEILENFELDER = 3
MAX_SPALTENFELDER = 2
MAX_VERGLEICH = 5


class Feld(StrEnum):
    """Felder, nach denen sich aufteilen und filtern lässt. Titel in services/analysen.py: FELDER."""
    saison = "saison"
    monat = "monat"
    woche = "woche"
    wochentag = "wochentag"
    bereich = "bereich"
    leistung = "leistung"
    status = "status"
    bezahlstatus = "bezahlstatus"
    zahlungsart = "zahlungsart"
    dauer = "dauer"
    skiart = "skiart"
    hersteller = "hersteller"
    modell = "modell"
    kunde = "kunde"
    kundenart = "kundenart"
    plz = "plz"
    ort = "ort"


class Kennzahl(StrEnum):
    """Die Schlüssel stehen in gespeicherten Auswertungen, Titel in services/analysen.py: KENNZAHLEN."""
    umsatz = "umsatz"
    # Services an Kundenski
    positionen = "positionen"
    bindungschecks = "bindungschecks"
    leihski_services = "leihski_services"
    # Aufträge im Skiservice
    vorgaenge = "vorgaenge"
    verleihe = "verleihe"
    # Materialzeilen der Verleihe
    material = "material"
    kunden = "kunden"
    durchschnitt = "durchschnitt"
    je_position = "je_position"
    ski = "ski"
    ski_je_auftrag = "ski_je_auftrag"
    tage_bis_fertig = "tage_bis_fertig"


class Teil(StrEnum):
    """Der Saisonvergleich zeigt Skiservice (mit Bindungschecks und Leihski-Services) oder Verleih."""
    skiservice = "skiservice"
    verleih = "verleih"


class FeldInfo(BaseModel):
    schluessel: Feld
    titel: str
    gruppe: str


class KennzahlInfo(BaseModel):
    schluessel: Kennzahl
    titel: str
    euro: bool
    # Nachkommastellen, wenn es kein Eurobetrag ist
    stellen: int = 0


class AnalyseKatalog(BaseModel):
    felder: list[FeldInfo]
    kennzahlen: list[KennzahlInfo]


class PivotFilter(BaseModel):
    feld: Feld
    werte: list[str] = Field(max_length=1000)


class PivotAnfrage(BaseModel):
    zeilen: list[Feld] = Field(default=[], max_length=MAX_ZEILENFELDER)
    spalten: list[Feld] = Field(default=[], max_length=MAX_SPALTENFELDER)
    kennzahlen: list[Kennzahl] = Field(default=[Kennzahl.umsatz], min_length=1, max_length=len(Kennzahl))
    filter: list[PivotFilter] = Field(default=[], max_length=len(Feld))
    # Feste Auswahl; leer: die neuesten Saisons nach letzte_saisons (0 = alle).
    # So zeigt eine gespeicherte Auswertung nächstes Jahr von selbst die neuen Saisons
    saisons: list[int] = Field(default=[], max_length=100)
    letzte_saisons: int = Field(default=2, ge=0, le=50)
    # Vorsaisons nur bis zum selben Kalendertag wie heute
    stichtag: bool = False
    # Welcher Tag für Monat, Woche, Wochentag und Stichtag gilt. Unterscheidet sich nur im Skiservice
    datum: Literal["annahme", "fertig"] = "annahme"

    @model_validator(mode="after")
    def _keine_doppelten(self):
        felder = self.zeilen + self.spalten
        if len(set(felder)) != len(felder):
            raise ValueError("Ein Feld kann nur einmal in Zeilen oder Spalten stehen")
        if len(set(self.kennzahlen)) != len(self.kennzahlen):
            raise ValueError("Eine Kennzahl kann nur einmal gewählt werden")
        return self


# Werte einer Zelle in der Reihenfolge der angefragten Kennzahlen, None = nicht berechenbar
Zelle = list[Optional[float]]


class PivotZeile(BaseModel):
    # Werte der Zeilenfelder; kürzer als deren Anzahl = Zwischensumme
    pfad: list[str]
    # Eine Zelle je Spalte
    zellen: list[Zelle]
    gesamt: Zelle


class PivotErgebnis(BaseModel):
    # Werte der Spaltenfelder je Spalte, leer ohne Spaltenfelder
    spalten: list[list[str]]
    # Jede Zwischensumme steht vor ihren Unterzeilen
    zeilen: list[PivotZeile]
    # Summe über alle Zeilen, eindeutig gezählt und nicht aus den Zeilen addiert
    gesamt: PivotZeile
    # Namen der ausgewerteten Saisons, älteste zuerst
    saisons: list[str]
    # Positionen ohne Datum: beim Stichtag lassen sie sich nicht einordnen und zählen mit
    ohne_datum: int


class ZeitraumWerte(BaseModel):
    """
    Nur addierbare Werte: alles zählt in genau einem Zeitraum und einem Bereich. Durchschnitte rechnet das Center daraus.
    Gezählt am Tag der Annahme, *_fertig und dauer_* am Tag der Fertigstellung.
    """
    umsatz: float = 0
    # Alles zusammen, für die Zeilen je Bereich und Leistung
    positionen: int = 0
    positionen_fertig: int = 0
    # Services an Kundenski und Bindungschecks getrennt
    services: int = 0
    services_fertig: int = 0
    umsatz_services: float = 0
    bindungschecks: int = 0
    bindungschecks_fertig: int = 0
    umsatz_bindungschecks: float = 0
    leihski_services: int = 0
    # Aufträge und ihre verschiedenen Ski, nur Skiservice
    vorgaenge: int = 0
    ski: int = 0
    verleihe: int = 0
    # Materialzeilen der Verleihe
    material: int = 0
    # Fertige Ski und ihre Kalendertage von der Annahme bis zur Fertigstellung
    dauer_ski: int = 0
    dauer_tage: int = 0


class VergleichWerte(ZeitraumWerte):
    kunden: int = 0
    # Angenommen, aber (am Stichtag) noch nicht fertig
    offen: int = 0
    services_offen: int = 0
    bindungschecks_offen: int = 0
    dauer_max: Optional[int] = None
    # Ski je Dauer in der Reihenfolge von SaisonVergleich.dauer_stufen
    dauer_stufen: list[int]


class BereichWerte(ZeitraumWerte):
    # Bindungschecks stehen hier beim Skiservice, sonst zählten ihre Aufträge doppelt
    bereich: str


class MonatWerte(ZeitraumWerte):
    monat: str


class VergleichSaison(BaseModel):
    ID: int
    Name: str
    # Ausgewertet bis zu diesem Tag, None = ganze Saison
    bis: Optional[date] = None
    gesamt: VergleichWerte
    # Je Woche die Bereiche mit Vorgängen (nicht aufgelaufen), None = liegt noch in der Zukunft bzw. nach dem Stichtag
    verlauf: list[Optional[list[BereichWerte]]]
    # Nur Monate mit Vorgängen, in der Reihenfolge der Saison
    monate: list[MonatWerte]


class VergleichZeile(BaseModel):
    bereich: str
    # None = Summe des Bereichs
    leistung: Optional[str] = None
    # In der Reihenfolge der Saisons
    werte: list[VergleichWerte]


class SaisonVergleich(BaseModel):
    teil: Teil
    dauer_stufen: list[str]
    saisons: list[VergleichSaison]
    # Letzter Tag jeder Woche "TT.MM.", gemeinsame Achse aller Saisons
    wochen: list[str]
    bereiche: list[VergleichZeile]
    leistungen: list[VergleichZeile]
    ohne_datum: int


class AnalyseKonfiguration(PivotAnfrage):
    """Pivot-Anfrage und wie das Center sie anzeigt."""
    anzeige: Literal["wert", "zeile", "spalte", "vorsaison"] = "wert"
    ansicht: Literal["tabelle", "diagramm"] = "tabelle"
    diagramm: Literal["saeulen", "balken", "gestapelt", "linie", "kreis"] = "saeulen"
    # Im Diagramm gezeigter Wert, None = der erste aus kennzahlen
    diagramm_kennzahl: Optional[Kennzahl] = None


AnalyseName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class AnalyseCreate(BaseModel):
    Name: AnalyseName
    Konfiguration: AnalyseKonfiguration


class AnalyseUpdate(BaseModel):
    Name: Optional[AnalyseName] = None
    Konfiguration: Optional[AnalyseKonfiguration] = None


class AnalyseRead(BaseModel):
    ID: int
    Name: str
    Konfiguration: AnalyseKonfiguration
