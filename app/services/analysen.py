"""
Analysen: Saisonvergleich und frei zusammengestellte Auswertung (Pivot).

Grundlage beider sind Positionen: jeder Service und jeder Bindungscheck eines Ski, jeder Service an einem Leihski und
jede Materialzeile eines Verleihs. In der Anzeige heißen nur die Services an Kundenski „Services“, die anderen werden
je Bereich extra gezählt. Verkaufte Handware gehört nicht dazu. Gezählt wird der Auftragswert, bezahlt oder nicht.
Rabatte gibt es in der Anwendung nicht. Beträge werden in Cent gerechnet.

Ohne Mitarbeiter-Felder, das wäre eine Leistungskontrolle.
"""
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO
from typing import Any, Optional
import logging

from openpyxl import Workbook
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.crud import analysen as crud
from app.models.analyse import Analyse
from app.models.saison import Saison
from app.services.kundenbericht import textdatum
from app.schemas.analysen import (AnalyseKatalog, AnalyseKonfiguration, AnalyseRead, BereichWerte, Feld, FeldInfo,
                                  Kennzahl, KennzahlInfo, MonatWerte, PivotAnfrage, PivotErgebnis, PivotZeile,
                                  SaisonVergleich, Teil, VergleichSaison, VergleichWerte, VergleichZeile, ZeitraumWerte, Zelle)

logger = logging.getLogger(__name__)

MAX_ZEILEN = 1000
MAX_SPALTEN = 60

OHNE_ANGABE = "ohne Angabe"
KEIN_LEIHSKI = "kein Leihski"
SKISERVICE, BINDUNGSCHECK, LEIHSKI_SERVICE, SAISONVERLEIH, TAGESVERLEIH = BEREICHE = (
    "Skiservice", "Bindungscheck", "Leihski-Service", "Saisonverleih", "Tagesverleih")
# Der Saisonvergleich zeigt immer nur einen Teil
TEILE: dict[Teil, tuple[str, ...]] = {
    Teil.skiservice: (SKISERVICE, BINDUNGSCHECK, LEIHSKI_SERVICE),
    Teil.verleih: (SAISONVERLEIH, TAGESVERLEIH),
}
# Von der Annahme bis zur Fertigstellung, siehe _dauer_stufe
DAUER_STUFEN = ("selber Tag", "1 Tag", "2 Tage", "3 Tage", "4–7 Tage", "über 7 Tage")

_MONATE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
_WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_VERLEIH_STATUS = {"vorbereitung": "in Vorbereitung", "vorbereitet": "vorbereitet", "unterwegs": "unterwegs", "zurueck": "zurück"}
_STATUS = ("in Bearbeitung", "fertig", "abgeholt", *_VERLEIH_STATUS.values(), "erledigt")
_BEZAHLSTATUS = ("offen", "bezahlt", "bezahlt (Fremdkasse)", "ohne Berechnung")


class AnalyseFehler(ValueError):
    """Die Auswertung lässt sich so nicht erstellen, der Text ist für die Anzeige."""


@dataclass(slots=True)
class Position:
    bereich: str
    # Saison-ID als Text wie in Auftrag.zu
    saison: Optional[str]
    # Annahme oder Beginn des Verleihs
    tag: Optional[date]
    # Fertigstellung, unterscheidet sich nur im Skiservice
    fertig_tag: Optional[date]
    leistung: str
    cent: int
    vorgang: str
    status: str
    bezahlstatus: str
    zahlungsart: str
    # Nur Skiservice und Bindungscheck
    ski_id: Optional[int] = None
    # Diese Position steht für die Dauer des Ski: der Service, bei „Kein Service“ der Bindungscheck
    haupt: bool = False
    # Kalendertage von der Annahme bis zur Fertigstellung, None ohne echtes Fertigdatum
    dauer: Optional[int] = None
    offen: bool = False
    kunde_id: Optional[int] = None
    kunde: str = "ohne Kunde"
    plz: Optional[int] = None
    ort: Optional[str] = None
    skiart: str = KEIN_LEIHSKI
    hersteller: str = KEIN_LEIHSKI
    modell: str = KEIN_LEIHSKI


@dataclass(slots=True)
class Summe:
    # Je Bereich
    anzahl: Counter[str] = field(default_factory=Counter)
    cents: Counter[str] = field(default_factory=Counter)
    # Mengen, damit Summen Aufträge, Kunden und Ski nicht doppelt zählen
    auftraege: set[str] = field(default_factory=set)
    verleihe: set[str] = field(default_factory=set)
    kunden: set[int] = field(default_factory=set)
    ski: set[int] = field(default_factory=set)
    # Ski -> Tage bis fertig. Der Bindungscheck neben einem Service zählt nur, wo es ausschließlich um Bindungschecks geht
    _dauer: dict[int, int] = field(default_factory=dict)
    _dauer_bindung: dict[int, int] = field(default_factory=dict)
    _mit_service: bool = False

    def dazu(self, p: Position, teil: bool = False) -> None:
        """teil: Tage und Monate, die später addiert werden. Dort zählt ein Ski nur mit seiner Hauptposition."""
        self.anzahl[p.bereich] += 1
        self.cents[p.bereich] += p.cent
        if p.kunde_id is not None:
            self.kunden.add(p.kunde_id)
        if p.bereich in (SAISONVERLEIH, TAGESVERLEIH):
            self.verleihe.add(p.vorgang)
        if p.ski_id is not None:
            self.auftraege.add(p.vorgang)
            self.ski.add(p.ski_id)
            self.offen(p)
            if p.dauer is not None and (p.haupt or not teil):
                (self._dauer if p.haupt else self._dauer_bindung)[p.ski_id] = p.dauer

    def offen(self, p: Position) -> None:
        """Auch ein noch offener Service sagt, dass es hier nicht nur um Bindungschecks geht."""
        if p.bereich == SKISERVICE:
            self._mit_service = True

    @property
    def cent(self) -> int:
        return self.cents.total()

    @property
    def material(self) -> int:
        return self.anzahl[SAISONVERLEIH] + self.anzahl[TAGESVERLEIH]

    def dauern(self) -> list[int]:
        return [*self._dauer.values(), *(() if self._mit_service else self._dauer_bindung.values())]

    def zelle(self, kennzahlen: list[Kennzahl]) -> Zelle:
        return [_WERT[k](self) for k in kennzahlen]


def _tage_bis_fertig(s: Summe) -> Optional[float]:
    dauern = s.dauern()
    return _anteil(sum(dauern), len(dauern), 1)


def _anteil(wert: int, anzahl: int, stellen: int) -> Optional[float]:
    """Durchschnitt, kaufmännisch gerundet wie im Center (vergleich/groesse.ts)."""
    faktor = 10 ** stellen
    return (2 * wert * faktor + anzahl) // (2 * anzahl) / faktor if anzahl else None


_WERT: dict[Kennzahl, Callable[[Summe], Optional[float]]] = {
    Kennzahl.positionen: lambda s: s.anzahl[SKISERVICE],
    Kennzahl.bindungschecks: lambda s: s.anzahl[BINDUNGSCHECK],
    Kennzahl.leihski_services: lambda s: s.anzahl[LEIHSKI_SERVICE],
    Kennzahl.vorgaenge: lambda s: len(s.auftraege),
    Kennzahl.verleihe: lambda s: len(s.verleihe),
    Kennzahl.material: lambda s: s.material,
    Kennzahl.kunden: lambda s: len(s.kunden),
    Kennzahl.ski: lambda s: len(s.ski),
    Kennzahl.ski_je_auftrag: lambda s: _anteil(len(s.ski), len(s.auftraege), 2),
    Kennzahl.tage_bis_fertig: _tage_bis_fertig,
    Kennzahl.umsatz: lambda s: s.cent / 100,
    # In Cent gerundet
    Kennzahl.je_position: lambda s: _euro_anteil(s.cents[SKISERVICE], s.anzahl[SKISERVICE]),
    Kennzahl.durchschnitt: lambda s: _euro_anteil(s.cents[SKISERVICE] + s.cents[BINDUNGSCHECK], len(s.auftraege)),
}


def _euro_anteil(cent: int, anzahl: int) -> Optional[float]:
    ganze_cent = _anteil(cent, anzahl, 0)
    return None if ganze_cent is None else ganze_cent / 100


@dataclass(slots=True)
class Vergleichssumme:
    """Dieselben Positionen nach beiden Tagen gezählt."""
    annahme: Summe = field(default_factory=Summe)
    fertig: Summe = field(default_factory=Summe)
    # Je Bereich
    offen: Counter[str] = field(default_factory=Counter)

    def zeitraum(self) -> dict[str, float]:
        """Felder von ZeitraumWerte."""
        a, f, dauern = self.annahme, self.fertig, self.fertig.dauern()
        return dict(umsatz=a.cent / 100, positionen=a.anzahl.total(), positionen_fertig=f.anzahl.total(),
                    services=a.anzahl[SKISERVICE], services_fertig=f.anzahl[SKISERVICE], umsatz_services=a.cents[SKISERVICE] / 100,
                    bindungschecks=a.anzahl[BINDUNGSCHECK], bindungschecks_fertig=f.anzahl[BINDUNGSCHECK],
                    umsatz_bindungschecks=a.cents[BINDUNGSCHECK] / 100, leihski_services=a.anzahl[LEIHSKI_SERVICE],
                    vorgaenge=len(a.auftraege), ski=len(a.ski), verleihe=len(a.verleihe), material=a.material,
                    dauer_ski=len(dauern), dauer_tage=sum(dauern))

    def werte(self) -> VergleichWerte:
        dauern = self.fertig.dauern()
        stufen = [0] * len(DAUER_STUFEN)
        for tage in dauern:
            stufen[_dauer_stufe(tage)] += 1
        return VergleichWerte(**self.zeitraum(), kunden=len(self.annahme.kunden), offen=self.offen.total(),
                              services_offen=self.offen[SKISERVICE], bindungschecks_offen=self.offen[BINDUNGSCHECK],
                              dauer_max=max(dauern, default=None), dauer_stufen=stufen)


def _dauer_stufe(tage: int) -> int:
    return tage if tage <= 3 else 4 if tage <= 7 else 5


def _cent(preis) -> int:
    return round(float(preis or 0) * 100)


def _text(wert: Optional[str], sonst: str = OHNE_ANGABE) -> str:
    return (wert or "").strip() or sonst


def _bezahlstatus(bezahlt: bool, fremdkasse: bool) -> str:
    if not bezahlt:
        return _BEZAHLSTATUS[0]
    return _BEZAHLSTATUS[2] if fremdkasse else _BEZAHLSTATUS[1]


def _zahlungsart(zeile, bezahlstatus: str) -> str:
    if bezahlstatus == _BEZAHLSTATUS[0]:
        return "noch offen"
    if bezahlstatus == _BEZAHLSTATUS[2]:
        return "Fremdkasse"
    if zeile.quittung_id is None:
        return "von Hand bezahlt"
    for gesetzt, name in ((zeile.Bar, "bar"), (zeile.Karte, "Karte"), (zeile.Ueberweisung, "Überweisung")):
        if gesetzt:
            return name
    return OHNE_ANGABE


def _kunde(zeile) -> dict[str, Any]:
    if zeile.kunde_id is None:
        return {}
    name = ", ".join(t.strip() for t in (zeile.Nachname, zeile.Vorname) if t and t.strip()) or "Kunde"
    # Mit Nummer, sonst fielen gleiche Namen zusammen
    return {"kunde_id": zeile.kunde_id, "kunde": f"{name} (Nr. {zeile.kunde_id})", "plz": zeile.Plz, "ort": zeile.ort}


def _service_positionen(db: Session, saison_ids: list[int] | None) -> Iterable[Position]:
    for z in crud.service_zeilen(db, saison_ids):
        bezahlstatus = _bezahlstatus(z.bezahlt == "ja", bool(z.bezahlt_fremdkasse))
        annahme = z.start_date.date() if z.start_date else None
        gemeinsam = dict(
            saison=z.zu, tag=annahme,
            vorgang=f"S{z.auftrag_id}", status={"1": "fertig", "2": "abgeholt"}.get(z.wie, "in Bearbeitung"),
            bezahlstatus=bezahlstatus, zahlungsart=_zahlungsart(z, bezahlstatus), ski_id=z.ski_id, **_kunde(z),
        )
        # Altbestand ohne eigenes Datum: für den Verlauf geschätzt, für die Dauer nicht verwendet
        geschaetzt = textdatum(z.auftrag_fertig) or z.abgeholt_am or annahme

        def fertigstellung(erledigt: bool, tag: Optional[date]) -> dict[str, Any]:
            if not erledigt:
                return dict(offen=True, fertig_tag=None)
            return dict(fertig_tag=tag or geschaetzt, dauer=max(0, (tag - annahme).days) if tag and annahme else None)

        # „Kein Service“: nur der Bindungscheck zählt
        if not z.KeinService:
            # Heutiger Name der Leistung, damit umbenannte über die Saisons zusammenbleiben
            yield Position(bereich=SKISERVICE, leistung=_text(z.leistung or z.service, "ohne Service"), cent=_cent(z.preis), haupt=True, **gemeinsam,
                           **fertigstellung(z.status == 1 or z.wie in ("1", "2"), textdatum(z.fertig_date)))
        if z.bindung_check:
            yield Position(bereich=BINDUNGSCHECK, leistung=BINDUNGSCHECK, cent=_cent(z.bindung_preis), haupt=bool(z.KeinService), **gemeinsam,
                           **fertigstellung(bool(z.bindung_status) or z.wie == "2", z.gepueft))


def _saison_am(tag: date, saisons: list[Saison]) -> Optional[str]:
    """Saison zu einem Datum: dazwischen zählt die Vorbereitung schon zur kommenden, nach der letzten zur letzten."""
    mit_start = [s for s in saisons if s.Start]
    treffer = (next((s for s in mit_start if s.Start <= tag and s.Ende and tag <= s.Ende), None)
               or next((s for s in mit_start if s.Start > tag), None) or (mit_start[-1] if mit_start else None))
    return None if treffer is None else str(treffer.ID)


def _leihski_service_positionen(db: Session, alle: list[Saison], saison_ids: list[int] | None) -> Iterable[Position]:
    for z in crud.leihski_service_zeilen(db):
        saison = _saison_am(z.Datum, alle)
        if saison_ids is not None and (saison is None or int(saison) not in saison_ids):
            continue
        yield Position(
            bereich=LEIHSKI_SERVICE, saison=saison, tag=z.Datum, fertig_tag=z.Datum, leistung=_text(z.Bezeichnung),
            # Der eingetragene Abzug ist interne Verrechnung und kein Umsatz
            cent=0, vorgang=f"L{z.ID}", status="erledigt", bezahlstatus=_BEZAHLSTATUS[3], zahlungsart=_BEZAHLSTATUS[3],
            skiart=_text(z.skiart), hersteller=_text(z.hersteller), modell=_text(z.modell),
        )


def _verleih_positionen(db: Session, saison_ids: list[int] | None) -> Iterable[Position]:
    for z in crud.verleih_zeilen(db, saison_ids):
        bezahlstatus = _bezahlstatus(bool(z.Bezahlt), bool(z.Bezahlt_Fremdkasse))
        leihski = {} if z.skinr is None else {
            "skiart": _text(z.skiart), "hersteller": _text(z.hersteller), "modell": _text(z.modell)}
        yield Position(
            bereich=TAGESVERLEIH if z.Art == "tag" else SAISONVERLEIH,
            saison=None if z.Saison_ID is None else str(z.Saison_ID), tag=z.Start_Am, fertig_tag=z.Start_Am,
            leistung=_text(z.leistung or z.PreisBezeichnung, "individueller Preis"), cent=_cent(z.Preis),
            vorgang=f"V{z.verleih_id}", status=_VERLEIH_STATUS.get(z.Status, OHNE_ANGABE),
            bezahlstatus=bezahlstatus, zahlungsart=_zahlungsart(z, bezahlstatus), **leihski, **_kunde(z),
        )


def _jahre_verschieben(tag: date, jahre: int) -> date:
    try:
        return tag.replace(year=tag.year + jahre)
    except ValueError:  # 29. Februar
        return tag.replace(year=tag.year + jahre, day=28)


def _im_rahmen(tag: date, saison: Saison) -> date:
    """Tag für den Verlauf: vertippte Daten (z.B. Jahr 0024) an den Rand, sonst reicht die Achse über Jahrhunderte."""
    return max(saison.Start - timedelta(days=90), min(tag, saison.Start + timedelta(days=365)))


def _stichtage(saisons: list[Saison], heute: date) -> dict[str, date]:
    """Je Saison der Kalendertag, der heute in der neuesten der Saisons entspricht."""
    mit_start = [s for s in saisons if s.Start]
    if not mit_start:
        return {}
    neueste = mit_start[-1]
    return {str(s.ID): _jahre_verschieben(heute, s.Start.year - neueste.Start.year) for s in mit_start}


def _lade(db: Session, alle: list[Saison], saison_ids: list[int] | None, teil: Optional[Teil] = None) -> list[Position]:
    """Alle Positionen der Saisons, auf Wunsch nur eines Teils. alle: sämtliche Saisons, älteste zuerst."""
    positionen: list[Position] = []
    if teil != Teil.verleih:
        positionen += [*_service_positionen(db, saison_ids), *_leihski_service_positionen(db, alle, saison_ids)]
    if teil != Teil.skiservice:
        positionen += _verleih_positionen(db, saison_ids)
    return positionen


def _bis_stichtag(positionen: Iterable[Position], stichtage: dict[str, date], nach_fertig: bool) -> Iterable[Position]:
    """
    Für die Pivot-Auswertung: tag ist danach der gewünschte Tag, und es gilt der Stand am Stichtag der Saison.
    Ohne Datum lässt sich der Stichtag nicht prüfen, solche zählen mit.
    """
    for p in positionen:
        stichtag = stichtage.get(p.saison)
        if stichtag is not None:
            if p.tag is not None and p.tag > stichtag:
                continue
            if p.fertig_tag is not None and p.fertig_tag > stichtag:
                p.offen, p.fertig_tag, p.dauer = True, None, None
        if nach_fertig:
            p.tag = p.fertig_tag
        yield p


# Sortierschlüssel und Anzeigetext eines Feldwertes
Wert = tuple[Any, str]

_LEER: Wert = ((1, 0), OHNE_ANGABE)


def _aus_liste(liste: tuple[str, ...], text: str) -> Wert:
    return ((0, liste.index(text)) if text in liste else (1, 0)), text


def _alphabetisch(text: Optional[str]) -> Wert:
    text = _text(text)
    # "ohne …" und "kein …" ans Ende
    return (1 if text.startswith(("ohne ", "kein ")) else 0, text.casefold()), text


def _saisonmonat(monat: int) -> int:
    """Eine Saison geht über den Jahreswechsel: Juli zuerst, Juni zuletzt."""
    return (monat - 7) % 12


def _ohne_tag(p: Position) -> Wert:
    return ((0, 99), "noch offen") if p.offen else _LEER


def _monat(p: Position) -> Wert:
    return _ohne_tag(p) if p.tag is None else ((0, _saisonmonat(p.tag.month)), _MONATE[p.tag.month - 1])


def _woche(p: Position) -> Wert:
    if p.tag is None:
        return _ohne_tag(p)
    kw = p.tag.isocalendar().week
    return (0, kw if kw >= 27 else kw + 53), f"KW {kw:02d}"


def _wochentag(p: Position) -> Wert:
    return _ohne_tag(p) if p.tag is None else ((0, p.tag.weekday()), _WOCHENTAGE[p.tag.weekday()])


def _dauer(p: Position) -> Wert:
    if p.dauer is not None:
        stufe = _dauer_stufe(p.dauer)
        return (0, stufe), DAUER_STUFEN[stufe]
    return _ohne_tag(p)


# Feld -> (Titel, Gruppe). Saison und Kundenart brauchen Zusatzdaten, siehe _feldwerte
FELDER: dict[Feld, tuple[str, str]] = {
    Feld.saison: ("Saison", "Zeit"),
    Feld.monat: ("Monat", "Zeit"),
    Feld.woche: ("Kalenderwoche", "Zeit"),
    Feld.wochentag: ("Wochentag", "Zeit"),
    Feld.bereich: ("Bereich", "Vorgang"),
    Feld.leistung: ("Leistung", "Vorgang"),
    Feld.status: ("Status", "Vorgang"),
    Feld.bezahlstatus: ("Bezahlstatus", "Vorgang"),
    Feld.zahlungsart: ("Zahlungsart", "Vorgang"),
    Feld.dauer: ("Dauer bis fertig", "Vorgang"),
    Feld.skiart: ("Skiart", "Leihski"),
    Feld.hersteller: ("Hersteller", "Leihski"),
    Feld.modell: ("Modell", "Leihski"),
    Feld.kunde: ("Kunde", "Kunde"),
    Feld.kundenart: ("Neu-/Stammkunde", "Kunde"),
    Feld.plz: ("PLZ", "Kunde"),
    Feld.ort: ("Ort", "Kunde"),
}

# Kennzahl -> (Titel, Euro, Nachkommastellen ohne Euro)
KENNZAHLEN: dict[Kennzahl, tuple[str, bool, int]] = {
    Kennzahl.positionen: ("Services", False, 0),
    Kennzahl.bindungschecks: ("Bindungschecks", False, 0),
    Kennzahl.leihski_services: ("Leihski-Services", False, 0),
    Kennzahl.vorgaenge: ("Aufträge", False, 0),
    Kennzahl.verleihe: ("Verleihe", False, 0),
    Kennzahl.material: ("Verliehenes Material", False, 0),
    Kennzahl.kunden: ("Kunden", False, 0),
    Kennzahl.ski: ("Ski (Skiservice)", False, 0),
    Kennzahl.ski_je_auftrag: ("Ø Ski je Auftrag", False, 2),
    Kennzahl.tage_bis_fertig: ("Ø Tage bis fertig", False, 1),
    Kennzahl.umsatz: ("Umsatz", True, 0),
    Kennzahl.je_position: ("Ø je Service", True, 0),
    Kennzahl.durchschnitt: ("Ø je Auftrag", True, 0),
}

_EINFACHE: dict[Feld, Callable[[Position], Wert]] = {
    Feld.monat: _monat,
    Feld.woche: _woche,
    Feld.wochentag: _wochentag,
    Feld.dauer: _dauer,
    Feld.bereich: lambda p: _aus_liste(BEREICHE, p.bereich),
    Feld.leistung: lambda p: _alphabetisch(p.leistung),
    Feld.status: lambda p: _aus_liste(_STATUS, p.status),
    Feld.bezahlstatus: lambda p: _aus_liste(_BEZAHLSTATUS, p.bezahlstatus),
    Feld.zahlungsart: lambda p: _alphabetisch(p.zahlungsart),
    Feld.skiart: lambda p: _alphabetisch(p.skiart),
    Feld.hersteller: lambda p: _alphabetisch(p.hersteller),
    Feld.modell: lambda p: _alphabetisch(p.modell),
    Feld.kunde: lambda p: _alphabetisch(p.kunde),
    Feld.plz: lambda p: _alphabetisch(f"{p.plz:05d}" if p.plz else None),
    Feld.ort: lambda p: _alphabetisch(p.ort),
}


def katalog() -> AnalyseKatalog:
    return AnalyseKatalog(
        felder=[FeldInfo(schluessel=f, titel=titel, gruppe=gruppe) for f, (titel, gruppe) in FELDER.items()],
        kennzahlen=[KennzahlInfo(schluessel=k, titel=titel, euro=euro, stellen=stellen)
                    for k, (titel, euro, stellen) in KENNZAHLEN.items()],
    )


def _feldwerte(db: Session, felder: set[Feld], saisons: list[Saison]) -> dict[Feld, Callable[[Position], Wert]]:
    """Funktionen, die zu einer Position den Wert eines Feldes liefern. saisons: alle, älteste zuerst."""
    werte = {f: _EINFACHE[f] for f in felder if f in _EINFACHE}
    reihenfolge = {str(s.ID): nr for nr, s in enumerate(saisons)}

    if Feld.saison in felder:
        namen: dict[str | None, Wert] = {}
        doppelt = {s.Name for s in saisons if sum(1 for t in saisons if t.Name == s.Name) > 1}
        for s in saisons:
            name = f"{s.Name} (Nr. {s.ID})" if s.Name in doppelt else s.Name
            namen[str(s.ID)] = ((0, reihenfolge[str(s.ID)]), name)
        werte[Feld.saison] = lambda p: namen.get(p.saison, ((1, 0), "ohne Saison"))

    if Feld.kundenart in felder:
        erste: dict[int, int] = {}
        for kunde_id, saison in crud.kunden_saisons(db):
            if saison in reihenfolge:
                erste[kunde_id] = min(erste.get(kunde_id, len(saisons)), reihenfolge[saison])

        def kundenart(p: Position) -> Wert:
            if p.kunde_id is None or p.saison not in reihenfolge:
                return (1, 0), "ohne Kunde" if p.kunde_id is None else OHNE_ANGABE
            # Neukunde = in dieser Saison zum ersten Mal da
            return ((0, 1), "Stammkunde") if erste.get(p.kunde_id, 0) < reihenfolge[p.saison] else ((0, 0), "Neukunde")

        werte[Feld.kundenart] = kundenart
    return werte


def _letzte(alle: list[Saison], anzahl: int) -> list[Saison]:
    """Eine schon angelegte künftige Saison zählt erst ab ihrem Beginn, die aktuelle immer."""
    heute = date.today()
    return [s for s in alle if s.Verwendet == 1 or s.Start is None or s.Start <= heute][-anzahl:]


def _gewaehlte(anfrage: PivotAnfrage, alle: list[Saison]) -> tuple[list[Saison], list[int] | None]:
    """Ausgewertete Saisons und die IDs für die Abfrage (None = alles, auch ohne Saison)."""
    if anfrage.saisons:
        gewaehlt = [s for s in alle if s.ID in anfrage.saisons]
    elif anfrage.letzte_saisons:
        gewaehlt = _letzte(alle, anfrage.letzte_saisons)
    else:
        return alle, None
    return gewaehlt, [s.ID for s in gewaehlt]


def pivot(db: Session, anfrage: PivotAnfrage) -> PivotErgebnis:
    alle = crud.alle_saisons(db)
    saisons, saison_ids = _gewaehlte(anfrage, alle)
    positionen = _bis_stichtag(_lade(db, alle, saison_ids), _stichtage(saisons, date.today()) if anfrage.stichtag else {},
                               nach_fertig=anfrage.datum == "fertig")

    werte = _feldwerte(db, {*anfrage.zeilen, *anfrage.spalten, *(f.feld for f in anfrage.filter)}, alle)
    zeilenfelder = [werte[f] for f in anfrage.zeilen]
    spaltenfelder = [werte[f] for f in anfrage.spalten]
    # Ein Filter ohne Werte filtert nicht
    filter_ = [(werte[f.feld], set(f.werte)) for f in anfrage.filter if f.werte]

    # (Zeilenpfad, Spalte) -> Summe, der Pfad () ist die Gesamtzeile und die Spalte None die Gesamtspalte
    summen: dict[tuple[tuple[Wert, ...], Optional[tuple[Wert, ...]]], Summe] = {}
    spalten: set[tuple[Wert, ...]] = set()
    blaetter: set[tuple[Wert, ...]] = set()
    ohne_datum = 0
    for p in positionen:
        if any(feld(p)[1] not in erlaubt for feld, erlaubt in filter_):
            continue
        if p.tag is None and not p.offen:
            ohne_datum += 1
        pfad = tuple(feld(p) for feld in zeilenfelder)
        spalte = tuple(feld(p) for feld in spaltenfelder)
        blaetter.add(pfad)
        if spaltenfelder:
            spalten.add(spalte)
        if len(blaetter) > MAX_ZEILEN:
            raise AnalyseFehler(f"Die Auswertung hat mehr als {MAX_ZEILEN} Zeilen. Bitte filtern oder ein Zeilenfeld weglassen.")
        if len(spalten) > MAX_SPALTEN:
            raise AnalyseFehler(f"Die Auswertung hat mehr als {MAX_SPALTEN} Spalten. Bitte filtern oder das Feld in die Zeilen legen.")
        for tiefe in range(len(pfad) + 1):
            for s in ((None, spalte) if spaltenfelder else (None,)):
                schluessel = (pfad[:tiefe], s)
                if schluessel not in summen:
                    summen[schluessel] = Summe()
                summen[schluessel].dazu(p)

    spalten_sortiert = sorted(spalten)
    # Der kürzere Pfad sortiert vor den längeren: Zwischensumme vor ihren Unterzeilen
    pfade = sorted({pfad for pfad, _ in summen if pfad})
    leer = Summe()

    def zeile(pfad: tuple[Wert, ...]) -> PivotZeile:
        return PivotZeile(
            pfad=[text for _, text in pfad],
            zellen=[summen.get((pfad, s), leer).zelle(anfrage.kennzahlen) for s in spalten_sortiert],
            gesamt=summen.get((pfad, None), leer).zelle(anfrage.kennzahlen),
        )

    return PivotErgebnis(
        spalten=[[text for _, text in s] for s in spalten_sortiert],
        zeilen=[zeile(pfad) for pfad in pfade],
        gesamt=zeile(()),
        saisons=[s.Name for s in saisons],
        ohne_datum=ohne_datum,
    )


def feld_werte(db: Session, feld: Feld) -> list[str]:
    """Alle vorkommenden Werte eines Feldes für die Filterauswahl, über alle Saisons."""
    alle = crud.alle_saisons(db)
    wert = _feldwerte(db, {feld}, alle)[feld]
    return [text for _, text in sorted({wert(p) for p in _lade(db, alle, None)})]


def vergleich(db: Session, saison_ids: list[int], stichtag: bool, teil: Teil) -> SaisonVergleich:
    """Skiservice oder Verleih. Ohne saison_ids die aktuelle und die Vorsaison."""
    alle = crud.alle_saisons(db)
    saisons = [s for s in alle if s.ID in saison_ids] if saison_ids else _letzte(alle, 2)
    if saison_ids and len(saisons) != len(set(saison_ids)):
        raise AnalyseFehler("Eine der Saisons gibt es nicht mehr.")
    heute = date.today()
    stichtage = _stichtage(saisons, heute) if stichtag else {}
    nr = {str(s.ID): i for i, s in enumerate(saisons)}

    def neu() -> list[Vergleichssumme]:
        return [Vergleichssumme() for _ in saisons]

    gesamt = neu()
    bereiche: dict[str, list[Vergleichssumme]] = {}
    leistungen: dict[tuple[str, str], list[Vergleichssumme]] = {}
    ohne_datum = 0
    # Gemeinsame Zeitachse: alle Daten auf die Jahre der neuesten Saison verschoben
    neueste = next((s for s in reversed(saisons) if s.Start), None)
    # (Tag, Bereich) und Monat -> Summe
    je_tag: list[dict[tuple[date, str], Vergleichssumme]] = [{} for _ in saisons]
    je_monat: list[dict[int, Vergleichssumme]] = [{} for _ in saisons]

    for p in _bis_stichtag(_lade(db, alle, [s.ID for s in saisons], teil), stichtage, nach_fertig=False):
        i = nr[p.saison]
        summen = [gesamt[i], bereiche.setdefault(p.bereich, neu())[i]]
        # Unter dem Bindungscheck gibt es nichts aufzuteilen
        if p.bereich != BINDUNGSCHECK:
            summen.append(leistungen.setdefault((p.bereich, p.leistung), neu())[i])
        for summe in summen:
            summe.annahme.dazu(p)
            if p.offen:
                summe.offen[p.bereich] += 1
                summe.fertig.offen(p)
            else:
                summe.fertig.dazu(p)
        if p.tag is None:
            ohne_datum += 1
        if neueste is None or not saisons[i].Start:
            continue
        # Ein Auftrag mit Service und Bindungscheck soll beim Addieren der Bereiche nur einmal zählen
        bereich = SKISERVICE if p.bereich == BINDUNGSCHECK else p.bereich
        for tag, art in ((p.tag, "annahme"), (p.fertig_tag, "fertig")):
            if tag is None:
                continue
            tag = _jahre_verschieben(_im_rahmen(tag, saisons[i]), neueste.Start.year - saisons[i].Start.year)
            for summe in (je_tag[i].setdefault((tag, bereich), Vergleichssumme()), je_monat[i].setdefault(tag.month, Vergleichssumme())):
                getattr(summe, art).dazu(p, teil=True)

    wochen, verlaeufe = _verlauf(saisons, neueste, je_tag, stichtage, heute)

    def bis(s: Saison) -> Optional[date]:
        tag = stichtage.get(str(s.ID))
        return tag if tag is not None and (s.Ende is None or tag < s.Ende) else None

    return SaisonVergleich(
        teil=teil,
        dauer_stufen=list(DAUER_STUFEN),
        saisons=[
            VergleichSaison(ID=s.ID, Name=s.Name, bis=bis(s), gesamt=gesamt[i].werte(), verlauf=verlaeufe[i],
                            monate=[MonatWerte(monat=_MONATE[m - 1], **je_monat[i][m].zeitraum())
                                    for m in sorted(je_monat[i], key=_saisonmonat)])
            for i, s in enumerate(saisons)
        ],
        wochen=wochen,
        bereiche=[VergleichZeile(bereich=b, werte=[s.werte() for s in bereiche[b]]) for b in BEREICHE if b in bereiche],
        leistungen=[
            VergleichZeile(bereich=b, leistung=l, werte=[s.werte() for s in summen])
            for (b, l), summen in sorted(leistungen.items(), key=lambda e: (BEREICHE.index(e[0][0]), -e[1][-1].annahme.anzahl.total(), e[0][1].casefold()))
        ],
        ohne_datum=ohne_datum,
    )


def _verlauf(saisons: list[Saison], neueste: Optional[Saison], je_tag: list[dict[tuple[date, str], Vergleichssumme]],
             stichtage: dict[str, date], heute: date) -> tuple[list[str], list[list[Optional[list[BereichWerte]]]]]:
    """Werte je Woche und Bereich. Die Achse reicht vom ersten bis zum letzten Tag mit Vorgängen."""
    tage = [t for tage in je_tag for t, _ in tage]
    if neueste is None or not tage:
        return [], [[] for _ in saisons]
    erster, letzter = min(tage), max(tage)
    # Letzter Tag jeder Woche, die letzte endet frühestens am letzten Tag mit Vorgängen
    enden = [erster + timedelta(days=6 + 7 * w) for w in range((letzter - erster).days // 7 + 1)]
    verlaeufe: list[list[Optional[list[BereichWerte]]]] = []
    for i, saison in enumerate(saisons):
        if not saison.Start:
            verlaeufe.append([None] * len(enden))
            continue
        # Letzter Tag, über den schon etwas gesagt werden kann, auf derselben Achse
        verschoben = neueste.Start.year - saison.Start.year
        grenze = _jahre_verschieben(min(stichtage.get(str(saison.ID), heute), heute), verschoben)
        # Vorausgebuchte Verleihe liegen ohne Stichtag nach heute
        grenze = max([grenze, *(tag for tag, _ in je_tag[i])])
        wochen: list[dict[str, BereichWerte]] = [{} for _ in enden]
        for (tag, bereich), summe in je_tag[i].items():
            werte = wochen[(tag - erster).days // 7].setdefault(bereich, BereichWerte(bereich=bereich))
            for feld, wert in summe.zeitraum().items():
                setattr(werte, feld, round(getattr(werte, feld) + wert, 2))
        verlaeufe.append([
            None if ende - timedelta(days=6) > grenze else [woche[b] for b in BEREICHE if b in woche]
            for ende, woche in zip(enden, wochen)
        ])
    return [f"{e:%d.%m.}" for e in enden], verlaeufe


_FETT = Font(bold=True)
_KOPF_FUELLUNG = PatternFill("solid", fgColor="F0F0F0")
_KOPF_RAND = Border(bottom=Side(style="medium"))
_SUMME_RAND = Border(top=Side(style="medium"))
_EURO = '#,##0.00 "€"'
_ZAHL = "#,##0"


def _schreibe_text(blatt, zeile: int, spalte: int, text: str):
    zelle = blatt.cell(row=zeile, column=spalte, value=text)
    # Eingegebene Namen, die mit "=" beginnen, dürfen keine Formel werden
    zelle.data_type = "s"
    return zelle


def als_xlsx(anfrage: PivotAnfrage, ergebnis: PivotErgebnis) -> bytes:
    """Die Pivot-Tabelle mit den Werten, ohne die Prozentanzeige des Centers."""
    mappe = Workbook()
    blatt = mappe.active
    blatt.title = "Analyse"
    blatt["A1"] = "Analyse"
    blatt["A1"].font = Font(bold=True, size=14)
    _schreibe_text(blatt, 2, 1, "Saisons: " + (", ".join(ergebnis.saisons) or "keine"))
    stand = f"Erstellt am {datetime.now():%d.%m.%Y}"
    blatt["A3"] = stand + (", Vorsaisons nur bis zum selben Kalendertag" if anfrage.stichtag else "")
    filter_ = [f"{FELDER[f.feld][0]}: {', '.join(f.werte)}" for f in anfrage.filter if f.werte]
    _schreibe_text(blatt, 4, 1, "Filter: " + ("; ".join(filter_) or "keine"))

    kopf = 6
    titel = [KENNZAHLEN[k][0] for k in anfrage.kennzahlen]
    links = max(1, len(anfrage.zeilen))
    ueberschriften = [FELDER[f][0] for f in anfrage.zeilen] or [""]
    for gruppe in [*(" · ".join(s) for s in ergebnis.spalten), "Gesamt" if ergebnis.spalten else ""]:
        ueberschriften += [f"{gruppe} · {t}" if gruppe and len(titel) > 1 else gruppe or t for t in titel]
    for nr, text in enumerate(ueberschriften, start=1):
        zelle = _schreibe_text(blatt, kopf, nr, text)
        zelle.font, zelle.fill, zelle.border = _FETT, _KOPF_FUELLUNG, _KOPF_RAND

    def zeile_schreiben(nr: int, daten: PivotZeile, fett: bool) -> None:
        for spalte, text in enumerate(daten.pfad, start=1):
            _schreibe_text(blatt, nr, spalte, text)
        spalte = links
        for werte in [*daten.zellen, daten.gesamt]:
            for kennzahl, wert in zip(anfrage.kennzahlen, werte):
                spalte += 1
                zelle = blatt.cell(row=nr, column=spalte, value=wert)
                _, euro, stellen = KENNZAHLEN[kennzahl]
                zelle.number_format = _EURO if euro else f"{_ZAHL}.{'0' * stellen}" if stellen else _ZAHL
        if fett:
            for spalte in range(1, len(ueberschriften) + 1):
                blatt.cell(row=nr, column=spalte).font = _FETT

    nr = kopf
    for daten in ergebnis.zeilen:
        nr += 1
        zeile_schreiben(nr, daten, fett=len(daten.pfad) < len(anfrage.zeilen))
    nr += 1
    zeile_schreiben(nr, ergebnis.gesamt, fett=True)
    blatt.cell(row=nr, column=1, value="Gesamt")
    for spalte in range(1, len(ueberschriften) + 1):
        blatt.cell(row=nr, column=spalte).border = _SUMME_RAND

    for spalte, text in enumerate(ueberschriften, start=1):
        blatt.column_dimensions[get_column_letter(spalte)].width = 30 if spalte <= links else max(14, min(40, len(text) + 2))
    blatt.freeze_panes = blatt.cell(row=kopf + 1, column=links + 1)
    puffer = BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()


def _cent_genau(euro: float) -> int:
    return round(euro * 100)


# Spalten im Excel des Saisonvergleichs: (Titel, Zahlenformat, Wert). Durchschnitte wie im Center (vergleich/groesse.ts)
_Spalte = tuple[str, str, Callable[[Any], Optional[float]]]
_AUFTRAEGE: _Spalte = ("Aufträge", _ZAHL, lambda w: w.vorgaenge)
_VERLEIHE: _Spalte = ("Verleihe", _ZAHL, lambda w: w.verleihe)
_MATERIAL: _Spalte = ("Verliehenes Material", _ZAHL, lambda w: w.material)
_SKI: _Spalte = ("Ski (Skiservice)", _ZAHL, lambda w: w.ski)
_TAGE: _Spalte = ("Ø Tage bis fertig", f"{_ZAHL}.0", lambda w: _anteil(w.dauer_tage, w.dauer_ski, 1))
_KUNDEN: _Spalte = ("Kunden", _ZAHL, lambda w: w.kunden)
_UMSATZ: _Spalte = ("Umsatz", _EURO, lambda w: w.umsatz)
_SERVICES: list[_Spalte] = [
    ("Services nach Fertigstellung", _ZAHL, lambda w: w.services_fertig), ("Services nach Annahme", _ZAHL, lambda w: w.services)]
_BINDUNGSCHECKS: list[_Spalte] = [
    ("Bindungschecks nach Fertigstellung", _ZAHL, lambda w: w.bindungschecks_fertig),
    ("Bindungschecks nach Annahme", _ZAHL, lambda w: w.bindungschecks)]
_LEIHSKI_SERVICES: _Spalte = ("Leihski-Services", _ZAHL, lambda w: w.leihski_services)
_UMSATZ_GETRENNT: list[_Spalte] = [
    ("Umsatz Services", _EURO, lambda w: w.umsatz_services), ("Umsatz Bindungschecks", _EURO, lambda w: w.umsatz_bindungschecks)]
_UEBERSICHT: dict[Teil, list[_Spalte]] = {
    Teil.skiservice: [
        *_SERVICES, ("Services noch offen", _ZAHL, lambda w: w.services_offen),
        *_BINDUNGSCHECKS, ("Bindungschecks noch offen", _ZAHL, lambda w: w.bindungschecks_offen),
        *_UMSATZ_GETRENNT, _LEIHSKI_SERVICES, _AUFTRAEGE, _SKI,
        ("Ø Ski je Auftrag", f"{_ZAHL}.00", lambda w: _anteil(w.ski, w.vorgaenge, 2)),
        _TAGE, ("Längste Dauer in Tagen", _ZAHL, lambda w: w.dauer_max), _KUNDEN,
        ("Ø Umsatz je Service", _EURO, lambda w: _euro_anteil(_cent_genau(w.umsatz_services), w.services)),
        ("Ø Umsatz je Auftrag", _EURO, lambda w: _euro_anteil(_cent_genau(w.umsatz), w.vorgaenge)),
    ],
    Teil.verleih: [
        _VERLEIHE, _MATERIAL, _KUNDEN, _UMSATZ,
        ("Ø Umsatz je Verleih", _EURO, lambda w: _euro_anteil(_cent_genau(w.umsatz), w.verleihe)),
    ],
}
# Je Bereich und Leistung. Die erste Spalte und der Umsatz bekommen eine Veränderung
_JE_LEISTUNG: dict[Teil, list[_Spalte]] = {
    Teil.skiservice: [
        ("Anzahl nach Fertigstellung", _ZAHL, lambda w: w.positionen_fertig), ("Anzahl nach Annahme", _ZAHL, lambda w: w.positionen),
        ("davon noch offen", _ZAHL, lambda w: w.offen), _AUFTRAEGE, _TAGE, _UMSATZ,
    ],
    Teil.verleih: [_MATERIAL, _VERLEIHE, _UMSATZ],
}
_JE_WOCHE: dict[Teil, list[_Spalte]] = {
    Teil.skiservice: [*_SERVICES, *_BINDUNGSCHECKS, _LEIHSKI_SERVICES, _AUFTRAEGE, _SKI, _TAGE, *_UMSATZ_GETRENNT],
    Teil.verleih: [_VERLEIHE, _MATERIAL, _UMSATZ],
}
_TEIL_NAME = {Teil.skiservice: "Skiservice", Teil.verleih: "Verleih"}
_PROZENT = "0.0%"


def _zusammen(eintraege: list[BereichWerte]) -> ZeitraumWerte:
    return ZeitraumWerte(**{f: sum(getattr(e, f) for e in eintraege) for f in ZeitraumWerte.model_fields})


def vergleich_als_xlsx(teile: list[SaisonVergleich], reihenfolge: list[int], stichtag: bool) -> bytes:
    """Alle Zahlen des Saisonvergleichs, Skiservice und Verleih auf eigenen Blättern. reihenfolge: Saison-IDs wie im Center von links nach rechts, die Veränderung gilt zur ersten."""
    mappe = Workbook()
    mappe.remove(mappe.active)
    for daten in teile:
        _teil_blaetter(mappe, daten, reihenfolge, stichtag)
    puffer = BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()


def _teil_blaetter(mappe: Workbook, daten: SaisonVergleich, reihenfolge: list[int], stichtag: bool) -> None:
    teil, name_teil = daten.teil, _TEIL_NAME[daten.teil]
    # Stelle in den Wertelisten je Saison
    stellen = sorted(range(len(daten.saisons)), key=lambda i: reihenfolge.index(daten.saisons[i].ID) if daten.saisons[i].ID in reihenfolge else i)
    namen = [daten.saisons[i].Name for i in stellen]
    mit_vergleich = len(stellen) == 2

    def blatt_anlegen(titel: str, links: list[str], spalten: list[str], hinweis: str = ""):
        blatt = mappe.create_sheet(titel)
        blatt["A1"] = f"Saisonvergleich: {titel}"
        blatt["A1"].font = Font(bold=True, size=14)
        stand = [f"{s.Name} ({f'bis {s.bis:%d.%m.%Y}' if s.bis else 'ganze Saison'})" for s in (daten.saisons[i] for i in stellen)]
        _schreibe_text(blatt, 2, 1, "Saisons: " + (", ".join(stand) or "keine"))
        blatt["A3"] = f"Erstellt am {datetime.now():%d.%m.%Y}" + (", gleicher Stichtag" if stichtag else "")
        blatt["A4"] = hinweis
        for nr, text in enumerate([*links, *spalten], start=1):
            zelle = _schreibe_text(blatt, 6, nr, text)
            zelle.font, zelle.fill, zelle.border = _FETT, _KOPF_FUELLUNG, _KOPF_RAND
            blatt.column_dimensions[get_column_letter(nr)].width = 30 if nr <= len(links) else max(14, len(text) + 2)
        blatt.freeze_panes = blatt.cell(row=7, column=len(links) + 1)
        return blatt

    def schreiben(blatt, zeile: int, links: list[str], werte: list[tuple[Optional[float], str]], fett: bool = False) -> None:
        for nr, text in enumerate(links, start=1):
            _schreibe_text(blatt, zeile, nr, text)
        for nr, (wert, format_) in enumerate(werte, start=len(links) + 1):
            blatt.cell(row=zeile, column=nr, value=wert).number_format = format_
        if fett:
            for nr in range(1, len(links) + len(werte) + 1):
                blatt.cell(row=zeile, column=nr).font = _FETT

    def veraenderung(alt: Optional[float], neu: Optional[float]) -> tuple[Optional[float], str]:
        return (None if neu is None or not alt else (neu - alt) / abs(alt)), _PROZENT

    blatt = blatt_anlegen(name_teil, ["Kennzahl"], [*namen, *(["Veränderung"] if mit_vergleich else [])],
                          f"{daten.ohne_datum} Einträge haben kein Datum. Sie fehlen im Blatt Wochen." if daten.ohne_datum else "")
    for zeile, (titel, format_, wert) in enumerate(_UEBERSICHT[teil], start=7):
        werte = [wert(daten.saisons[i].gesamt) for i in stellen]
        schreiben(blatt, zeile, [titel], [*((w, format_) for w in werte), *([veraenderung(*werte)] if mit_vergleich else [])])

    spalten = _JE_LEISTUNG[teil]
    verglichen = (spalten[0], _UMSATZ)
    blatt = blatt_anlegen(f"{name_teil} Leistungen", ["Bereich", "Leistung"], [
        *(f"{name} · {titel}" for name in namen for titel, _, _ in spalten),
        *([f"Veränderung · {titel}" for titel, _, _ in verglichen] if mit_vergleich else []),
    ], "Fett: Summe des Bereichs. " + ("Aufträge" if teil == Teil.skiservice else "Verleihe") + " können bei mehreren Leistungen vorkommen und lassen sich nicht zusammenzählen.")
    zeile = 7
    for bereich in daten.bereiche:
        for z in [bereich, *(l for l in daten.leistungen if l.bereich == bereich.bereich)]:
            werte = [z.werte[i] for i in stellen]
            schreiben(blatt, zeile, [z.bereich, z.leistung or "Summe"], [
                *((wert(w), format_) for w in werte for _, format_, wert in spalten),
                *([veraenderung(*map(wert, werte)) for _, _, wert in verglichen] if mit_vergleich else []),
            ], fett=z.leistung is None)
            zeile += 1

    spalten = _JE_WOCHE[teil]
    # Im Skiservice eine Zeile je Woche: Services und Bindungschecks haben eigene Spalten
    zeilen = [None] if teil == Teil.skiservice else [b.bereich for b in daten.bereiche]
    blatt = blatt_anlegen(f"{name_teil} Wochen", ["Woche bis", *(["Bereich"] if teil != Teil.skiservice else [])],
                          [f"{name} · {titel}" for name in namen for titel, _, _ in spalten],
                          "Die Wochen gelten für alle Saisons gemeinsam. Leer: die Woche liegt noch in der Zukunft.")
    zeile = 7
    for woche, bis in enumerate(daten.wochen):
        for bereich in zeilen:
            zellen: list[tuple[Optional[float], str]] = []
            for i in stellen:
                eintraege = daten.saisons[i].verlauf[woche]
                werte_ = None if eintraege is None else _zusammen([e for e in eintraege if bereich in (None, e.bereich)])
                zellen += [(None if werte_ is None else wert(werte_), format_) for _, format_, wert in spalten]
            schreiben(blatt, zeile, [bis, *([bereich] if bereich else [])], zellen)
            zeile += 1

    if teil != Teil.skiservice:
        return
    blatt = blatt_anlegen(f"{name_teil} Dauer", ["Annahme bis fertig"], [f"{name} · {titel}" for name in namen for titel in ("Ski", "Anteil")],
                          "Kalendertage. Ski ohne eingetragenes Fertigdatum fehlen.")
    for nr, stufe in enumerate(daten.dauer_stufen):
        gesamt = [daten.saisons[i].gesamt for i in stellen]
        schreiben(blatt, 7 + nr, [stufe], [e for g in gesamt for e in (
            (g.dauer_stufen[nr], _ZAHL), (g.dauer_stufen[nr] / g.dauer_ski if g.dauer_ski else None, _PROZENT))])


def als_read(analyse: Analyse) -> Optional[AnalyseRead]:
    """None, wenn die gespeicherte Konfiguration nicht mehr zu den heutigen Feldern passt."""
    try:
        konfiguration = AnalyseKonfiguration.model_validate_json(analyse.Konfiguration)
    except ValidationError:
        logger.warning("Gespeicherte Analyse %s ist nicht lesbar", analyse.ID)
        return None
    return AnalyseRead(ID=analyse.ID, Name=analyse.Name, Konfiguration=konfiguration)
