"""
Testdaten für die Analysen (nur Entwicklung!): drei Vorsaisons und zusätzliche Vorgänge in der aktuellen Saison.

    python docker/testdb/testdaten.py               # anlegen
    python docker/testdb/testdaten.py --entfernen   # genau diese wieder löschen

Läuft nur gegen eine Datenbank auf diesem Rechner (DB_HOST wie bei der API, auch aus app/.env).
Erkennbar sind die Testdaten an "TEST-…" (Aufträge, Verleihe, Quittungen, Leihski), am Zusatz "Test" der Saisons
und an der Ausweis- bzw. Artikelnummer "TESTDATEN…" (Kunden, Leistungen, Preise).
"""
import argparse
import logging
import random
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.orm import Session  # noqa: E402

import app.db  # noqa: E402,F401  (alle Modelle laden)
from app.core.config import dbSettings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.bindungsdaten import Bindungsdaten  # noqa: E402
from app.models.kunde import SkiKunde  # noqa: E402
from app.models.materialski import EigenSki, VerleihSkiModell  # noqa: E402
from app.models.materialskiservice import VerleihSkiService  # noqa: E402
from app.models.ort import Ort  # noqa: E402
from app.models.quittung import Quittung, QuittungArtikel  # noqa: E402
from app.models.saison import Saison  # noqa: E402
from app.models.saisonverleih import SaisonVerleih, SaisonVerleihMaterial, SkiSaisonverleihPreise  # noqa: E402
from app.models.skiservice import Auftrag, Ski  # noqa: E402
from app.models.skiservicepreise import SkiServicePreise  # noqa: E402

MARKE = "TESTDATEN"
VORSILBE = "TEST-"

# Jahre vor der aktuellen Saison -> Anzahl Aufträge, Saisonverleihe, Tagesverleihe, Handware-Quittungen, Services an Leihski
VORSAISONS = {3: (120, 22, 28, 30, 60), 2: (150, 27, 36, 42, 75), 1: (180, 33, 41, 50, 90)}
AKTUELL = (60, 18, 9, 16, 55)
KUNDEN = 170
LEIHSKI = 110

NACHNAMEN = ("Huber", "Mayr", "Berger", "Wagner", "Fischer", "Bauer", "Keller", "Vogel", "Haas", "Schmid", "Winter", "Lang", "Roth",
             "Kaiser", "Brunner", "Moser", "Egger", "Pichler", "Lechner", "Stadler")
VORNAMEN = ("Anna", "Ben", "Clara", "David", "Emma", "Felix", "Greta", "Hannes", "Ida", "Jakob", "Lena", "Max", "Nina", "Paul", "Rosa", "Tim")
# Name, Preis der ältesten Saison, Preissteigerung je Saison, Häufigkeit
LEISTUNGEN = (("Großer Service", 42, 2, 40), ("Kleiner Service", 27, 1, 30), ("Wachsen", 12, 1, 15), ("Belag ausbessern", 35, 2, 8),
              ("Rennpräparation", 65, 3, 4))
PREISE_SAISON = (("Kinderset", 89, 5, 45), ("Jugendset", 129, 5, 30), ("Erwachsenenset", 189, 10, 25))
PREISE_TAG = (("Tagesset Kinder", 15, 1, 40), ("Tagesset Erwachsene", 28, 2, 60))
LEIHSKI_SERVICE = ("Wachsen (Test)", "Kanten schleifen (Test)", "Belag schleifen (Test)")
WARE = (("Skiwachs", 9.9), ("Handschuhe", 39.95), ("Skisocken", 19.95), ("Mütze", 24.5), ("Skibrille", 59.9))


class Abbruch(Exception):
    pass


def _wuerfel(zufall: random.Random, liste, gewicht: int):
    return zufall.choices(liste, weights=[e[gewicht] for e in liste])[0]


def _gewicht(tag: date) -> float:
    """Wie viel an einem Tag los ist: Spitzen um Weihnachten und Fasching, samstags viel, sonntags zu."""
    if tag.weekday() == 6:
        return 0
    wert = 1.6 if tag.weekday() == 5 else 1.0
    if (tag.month, tag.day) in ((12, 25), (12, 26), (1, 1)):
        return 0
    if tag.month == 12 and tag.day >= 14 or tag.month == 1 and tag.day <= 6:
        return wert * 3.5
    if tag.month == 2 and 5 <= tag.day <= 24:
        return wert * 2.5
    return wert * {11: 1.2, 12: 1.5, 1: 1.2, 2: 1.0, 3: 0.6}.get(tag.month, 0.2)


def _werktag(tag: date) -> date:
    while not _gewicht(tag):
        tag += timedelta(days=1)
    return tag


class Erzeuger:
    def __init__(self, db: Session):
        self.db = db
        self.zufall = random.Random(2627)
        self.nummern = {"A": 0, "V": 0, "Q": 0}

    def _name(self, art: str) -> str:
        self.nummern[art] += 1
        return f"{VORSILBE}{art}{self.nummern[art]}"

    def _dazu(self, objekte: list) -> list:
        self.db.add_all(objekte)
        self.db.flush()
        return objekte

    def stammdaten(self) -> None:
        z = self.zufall
        orte = [plz for plz, in self.db.query(Ort.Postlz).filter(Ort.Postlz.between(87400, 88400)).order_by(Ort.Postlz)] or [None]
        # Die meisten Kunden kommen aus wenigen Orten
        nah = z.sample(orte, min(6, len(orte)))
        self.kunden = self._dazu([
            SkiKunde(Nachname=f"Test-{z.choice(NACHNAMEN)}", Vorname=z.choice(VORNAMEN), Anrede=z.choice("hf"), Strasse=f"Teststraße {nr}",
                     Plz=z.choice(nah if z.random() < 0.7 else orte), AusweisNr=MARKE)
            for nr in range(1, KUNDEN + 1)
        ])
        # Archiviert bzw. inaktiv, damit sie im Center nirgends zur Auswahl stehen
        self.leistungen = self._dazu([
            SkiServicePreise(Service=name, Preis=str(preis), Bindung=False, Artikelnummer=f"{MARKE}-{nr}", Archiviert=True, KeinService=False)
            for nr, (name, preis, *_) in enumerate((*LEISTUNGEN, ("Kein Service (Test)", 0)), start=1)
        ])
        self.kein_service = self.leistungen.pop()
        self.kein_service.KeinService = True
        self.preise = {e[0]: p for e, p in zip((*PREISE_SAISON, *PREISE_TAG), self._dazu([
            SkiSaisonverleihPreise(Bezeichnung=name, Preis=preis, inaktiv=1, Artikelnummer=f"{MARKE}-{nr}")
            for nr, (name, preis, *_) in enumerate((*PREISE_SAISON, *PREISE_TAG), start=1)
        ]))}
        modelle = [i for i, in self.db.query(VerleihSkiModell.ID).order_by(VerleihSkiModell.ID)] or [None]
        self.eigene = self._dazu([
            EigenSki(Modell_ID=z.choice(modelle), Laenge=z.randrange(90, 185, 5), VK=299, EK=180, SkiNr=f"{VORSILBE}{nr:03d}")
            for nr in range(1, LEIHSKI + 1)
        ])
        self.leihski = [s.SkiNr for s in self.eigene]

    def saison(self, saison: Saison, jahr: int, anzahl: tuple[int, int, int, int, int], bis: date, laufend: bool) -> None:
        """jahr: 0 = älteste, bestimmt Preise und Kundenkreis."""
        z = self.zufall
        tage = [t for i in range((bis - saison.Start).days + 1) if _gewicht(t := saison.Start + timedelta(days=i))]
        if not tage:
            raise ValueError(f"In der Saison {saison.Name} gibt es bis {bis:%d.%m.%Y} keinen Tag für Testdaten")
        gewichte = [_gewicht(t) for t in tage]
        # Jedes Jahr kommen neue Kunden dazu, die alten bleiben zum Teil
        kreis = self.kunden[jahr * 15:80 + jahr * 30]
        auftraege, saisonverleihe, tagesverleihe, verkaeufe, leihski = anzahl

        def termine(menge: int, ab: int = 0) -> list[date]:
            return sorted(z.choices(tage[ab:], weights=gewichte[ab:], k=menge))

        for tag in termine(auftraege):
            self._auftrag(saison, jahr, z.choice(kreis), tag, bis, laufend)

        # Ein Drittel der Leihski-Services ist Vorbereitung in den Wochen vor der Saison
        vorher = [_werktag(saison.Start - timedelta(days=z.randint(5, 40))) for _ in range(leihski // 3)]
        self._dazu([VerleihSkiService(EigenSki_ID=z.choice(self.eigene).ID, Datum=tag, Bezeichnung=z.choice(LEIHSKI_SERVICE), Abzug=10)
                    for tag in vorher + termine(leihski - len(vorher))])

        # Saisonverleihe beginnen in den ersten Wochen, jeder Ski ist je Saison nur einmal vergeben
        frei = z.sample(self.leihski, len(self.leihski))
        frueh = tage[:max(1, min(len(tage), 30))]
        for tag in sorted(z.choices(frueh, k=saisonverleihe)):
            self._verleih(saison, jahr, z.choice(kreis), tag, None, frei, laufend)
        for tag in termine(tagesverleihe):
            self._verleih(saison, jahr, z.choice(kreis), tag, min(bis, tag + timedelta(days=z.choice((0, 0, 1, 2, 6)))), frei, laufend)

        for nr, tag in enumerate(termine(verkaeufe)):
            quittung = self._quittung(saison, tag, z.choice(("Bar", "Karte")))
            for name, preis in z.sample(WARE, z.choice((1, 1, 2))):
                self._dazu([QuittungArtikel(Quittung_ID=quittung.ID, Artikel_ID=0, Artikel_Kategorie="Handware", Bezeichnung=name,
                                            Preis=preis, Menge=z.choice((1, 1, 1, 2)))])
            # Eine stornierte je Vorsaison, sie darf in den Analysen nicht auftauchen
            if nr == 5 and not laufend:
                quittung.Storniert, quittung.Storniert_Am, quittung.Bezahlt, quittung.Bezahlt_Am = True, tag, False, None

    def _quittung(self, saison: Saison, tag: date, art: str, **zahlen) -> Quittung:
        # BuchhaltungSync: gilt als übertragen, damit Testquittungen nie bei Lexware landen
        return self._dazu([Quittung(Name=self._name("Q"), Saison_ID=saison.ID, Erstellt_Am=tag, Bezahlt_Am=tag, Bezahlt=True, BuchhaltungSync=True,
                                    **{"AnzAuftrag": 0, "AnzVerleih": 0, "Bar": False, "Karte": False, "Ueberweisung": False, **zahlen, art: True})])[0]

    def _zahlung(self, saison: Saison, tag: date, **zahlen) -> tuple[Quittung | None, bool]:
        """(Quittung, Fremdkasse); ohne beides ist es von Hand bezahlt."""
        art = self.zufall.choices(("Bar", "Karte", "Ueberweisung", "Fremdkasse", "Hand"), weights=(35, 45, 8, 7, 5))[0]
        if art in ("Fremdkasse", "Hand"):
            return None, art == "Fremdkasse"
        return self._quittung(saison, tag, art, **zahlen), False

    def _auftrag(self, saison: Saison, jahr: int, kunde: SkiKunde, tag: date, bis: date, laufend: bool) -> None:
        z = self.zufall
        # In der Hochsaison dauert es länger
        tage = z.choices((0, 1, 2, 3, 5, 9), weights=(5, 15, 25, 25, 20, 10) if _gewicht(tag) > 2 else (25, 35, 22, 12, 5, 1))[0]
        fertig = _werktag(tag + timedelta(days=tage))
        # Reicht die Zeit bis heute nicht, ist der Auftrag noch in Arbeit
        offen = laufend and fertig > bis
        quittung, fremdkasse = self._zahlung(saison, tag if offen else fertig, AnzAuftrag=1)
        name = self._name("A")
        skis = []
        # Mit den Jahren etwas mehr Ski je Auftrag, damit sich der Durchschnitt unterscheidet
        for nr in range(1, z.choices((1, 2, 3, 4), weights=(50 - 6 * jahr, 28, 14 + 3 * jahr, 8 + 3 * jahr))[0] + 1):
            nur_bindung = z.random() < 0.05
            _, preis, plus, _ = eintrag = _wuerfel(z, LEISTUNGEN, 3)
            leistung = self.kein_service if nur_bindung else self.leistungen[LEISTUNGEN.index(eintrag)]
            check = nur_bindung or z.random() < 0.3
            # Der letzte Ski bestimmt, wann der Auftrag fertig ist; bei offenen Aufträgen ist ein Teil schon erledigt
            ski_tag = fertig if nr == 1 else min(fertig, _werktag(tag + timedelta(days=z.randint(0, (fertig - tag).days))))
            ski_offen = ski_tag > bis if laufend else False
            skis.append(Ski(
                name=f"{name}-{nr}", service=leistung.Service, preis=0 if nur_bindung else preis + plus * jahr, dienstleistung_id=leistung.id,
                status=0 if ski_offen else 1, fertig_date=None if ski_offen else f"{ski_tag:%d.%m.%Y}", bindung_id=0, band=0, sack=0, bindung_check=check,
                bindung_preis=15 + jahr if check else 0, bindung_status=check and not ski_offen, gepueft=ski_tag if check and not ski_offen else None,
            ))
        auftrag = self._dazu([Auftrag(
            kunden_id=kunde.ID, start_date=datetime.combine(tag, time(z.randint(9, 17), z.randrange(60))), zu=str(saison.ID), name=name,
            wie=None if offen else "2", fertig_date=None if offen else f"{fertig:%d.%m.%Y}", abhol_date=f"{fertig:%d.%m.%Y}",
            abgeholt_am=None if offen else fertig, bezahlt="ja", bezahlt_am=tag if offen else fertig,
            bezahlt_fremdkasse=fremdkasse, benachrichtigt="nein" if offen else "ja", quittung_id=quittung.ID if quittung else None, skis=skis,
        )])[0]
        if quittung:
            self._dazu([QuittungArtikel(Quittung_ID=quittung.ID, Artikel_ID=auftrag.id, Artikel_Kategorie="Skiservice", Auftrag_ID=auftrag.id)])

    def _verleih(self, saison: Saison, jahr: int, kunde: SkiKunde, tag: date, ende: date | None, frei: list[str], laufend: bool) -> None:
        z = self.zufall
        preise = PREISE_TAG if ende else PREISE_SAISON
        tage = (ende - tag).days + 1 if ende else 1
        zurueck = ende or (None if laufend else saison.Ende - timedelta(days=z.randint(5, 25)))
        quittung, fremdkasse = self._zahlung(saison, tag, AnzVerleih=1)
        material = []
        for _ in range(z.choices((1, 2, 3), weights=(50, 35, 15))[0]):
            name, preis, plus, _ = _wuerfel(z, preise, 3)
            material.append(SaisonVerleihMaterial(
                # Tagesverleihe sind zurück, ihre Ski dürfen mehrfach vorkommen
                skinr=z.choice(frei) if ende else frei.pop(), Preis=float((preis + plus * jahr) * tage), Preis_ID=self.preise[name].ID,
                PreisBezeichnung=name, SkiFahrerName=f"{z.choice(VORNAMEN)} {kunde.Nachname}", BindungGeprueft=True, BindungGeprueft_Am=tag,
            ))
        verleih = self._dazu([SaisonVerleih(
            Kunde_ID=kunde.ID, Ueberweisung=False, Bezahlt=True, Bezahlt_Am=tag, Bezahlt_Fremdkasse=fremdkasse, Zurueck=1 if zurueck else 0,
            Zurueck_Am=zurueck, Status="zurueck" if zurueck else "unterwegs", Abgeholt_Am=tag, Benachrichtigt="nein", Saison_ID=saison.ID,
            Name=self._name("V"), Start_Am=tag, Ende_Am=ende, Art="tag" if ende else "saison",
            QuittungID=quittung.ID if quittung else None, Material=material,
        )])[0]
        if quittung:
            self._dazu([QuittungArtikel(Quittung_ID=quittung.ID, Artikel_ID=verleih.ID, Artikel_Kategorie="Verleih", Verleih_ID=verleih.ID)])


def _testsaison(s: Saison) -> bool:
    return s.Name.endswith(" Test")


def _vor_jahren(tag: date, jahre: int) -> date:
    try:
        return tag.replace(year=tag.year - jahre)
    except ValueError:  # 29. Februar
        return tag.replace(year=tag.year - jahre, day=28)


def anlegen(db: Session) -> None:
    if (db.query(SkiKunde.ID).filter(SkiKunde.AusweisNr == MARKE).first() or db.query(Auftrag.id).filter(Auftrag.name.startswith(VORSILBE)).first()
            or any(_testsaison(s) for s in db.query(Saison))):
        raise Abbruch("Es gibt schon Testdaten. Zuerst mit --entfernen löschen.")
    aktuelle = db.query(Saison).filter(Saison.Verwendet == 1).first()
    if aktuelle is None or not aktuelle.Start or not aktuelle.Ende:
        raise Abbruch("Es gibt keine aktuelle Saison mit Beginn und Ende.")
    heute = min(date.today(), aktuelle.Ende)
    if heute < aktuelle.Start + timedelta(days=7):
        raise Abbruch("Die aktuelle Saison läuft noch keine Woche.")

    erzeuger = Erzeuger(db)
    erzeuger.stammdaten()
    for jahr, (vor, anzahl) in enumerate(VORSAISONS.items()):
        start, ende = _vor_jahren(aktuelle.Start, vor), _vor_jahren(aktuelle.Ende, vor)
        saison = Saison(Start=start, Ende=ende, Name=f"{start:%y}/{ende:%y} Test", Verwendet=0)
        db.add(saison)
        db.flush()
        erzeuger.saison(saison, jahr, anzahl, ende - timedelta(days=10), laufend=False)
    erzeuger.saison(aktuelle, len(VORSAISONS), AKTUELL, heute, laufend=True)
    for art, name in (("A", "Aufträge"), ("V", "Verleihe"), ("Q", "Quittungen")):
        print(f"{erzeuger.nummern[art]} {name}")
    print(f"{KUNDEN} Kunden, {LEIHSKI} Leihski und {len(VORSAISONS)} Vorsaisons angelegt.")


def entfernen(db: Session) -> None:
    def loesche(abfrage) -> int:
        return abfrage.delete(synchronize_session=False)

    test_verleihe = [i for i, in db.query(SaisonVerleih.ID).filter(SaisonVerleih.Name.startswith(VORSILBE))]
    kunden = [i for i, in db.query(SkiKunde.ID).filter(SkiKunde.AusweisNr == MARKE)]
    # Artikel der Quittungen und Ski der Aufträge löscht die Datenbank mit (ON DELETE CASCADE)
    anzahl = {"Quittungen": loesche(db.query(Quittung).filter(Quittung.Name.startswith(VORSILBE))),
              "Aufträge": loesche(db.query(Auftrag).filter(Auftrag.name.startswith(VORSILBE)))}
    loesche(db.query(SaisonVerleihMaterial).filter(SaisonVerleihMaterial.SaisonVerlei_ID.in_(test_verleihe)))
    anzahl["Verleihe"] = loesche(db.query(SaisonVerleih).filter(SaisonVerleih.ID.in_(test_verleihe)))

    test_ski = [i for i, in db.query(EigenSki.ID).filter(EigenSki.SkiNr.startswith(VORSILBE))]
    anzahl["Leihski-Services"] = loesche(db.query(VerleihSkiService).filter(VerleihSkiService.EigenSki_ID.in_(test_ski),
                                                                          VerleihSkiService.Bezeichnung.in_(LEIHSKI_SERVICE)))

    # Was inzwischen an eigenen Vorgängen hängt, bleibt stehen
    def benutzt(spalte) -> set:
        return {wert for wert, in db.query(spalte).filter(spalte.isnot(None)).distinct()}

    bleibt: list[str] = []

    def unbenutzte(titel: str, eintraege: list, belegt: set, schluessel, name) -> None:
        frei = [e for e in eintraege if schluessel(e) not in belegt]
        bleibt.extend(f"{titel} {name(e)}" for e in eintraege if schluessel(e) in belegt)
        for eintrag in frei:
            db.delete(eintrag)
        db.flush()
        anzahl[titel] = len(frei)

    unbenutzte("Leihski", db.query(EigenSki).filter(EigenSki.SkiNr.startswith(VORSILBE)).all(),
               benutzt(SaisonVerleihMaterial.skinr) | {nr for nr, in db.query(EigenSki.SkiNr).join(VerleihSkiService, VerleihSkiService.EigenSki_ID == EigenSki.ID)},
               lambda e: e.SkiNr, lambda e: e.SkiNr)
    unbenutzte("Kunde", db.query(SkiKunde).filter(SkiKunde.ID.in_(kunden)).all(),
               benutzt(Auftrag.kunden_id) | benutzt(SaisonVerleih.Kunde_ID) | benutzt(Bindungsdaten.Kunde_ID),
               lambda e: e.ID, lambda e: f"{e.Nachname}, {e.Vorname} (Nr. {e.ID})")
    unbenutzte("Leistung", db.query(SkiServicePreise).filter(SkiServicePreise.Artikelnummer.startswith(MARKE)).all(),
               benutzt(Ski.dienstleistung_id) | benutzt(Ski.bindung_dienstleistung_id), lambda e: e.id, lambda e: e.Service)
    unbenutzte("Verleihpreis", db.query(SkiSaisonverleihPreise).filter(SkiSaisonverleihPreise.Artikelnummer.startswith(MARKE)).all(),
               benutzt(SaisonVerleihMaterial.Preis_ID), lambda e: e.ID, lambda e: e.Bezeichnung)
    unbenutzte("Saison", [s for s in db.query(Saison) if _testsaison(s)],
               {int(s) for s in benutzt(Auftrag.zu) if s.isdigit()} | benutzt(SaisonVerleih.Saison_ID) | benutzt(Quittung.Saison_ID)
               | {s.ID for s in db.query(Saison).filter(Saison.Verwendet == 1)},
               lambda e: e.ID, lambda e: e.Name)
    print("Entfernt: " + ", ".join(f"{titel}: {zahl}" for titel, zahl in anzahl.items()))
    if bleibt:
        print("Bleibt stehen, weil noch in Benutzung:\n  " + "\n  ".join(bleibt))


def main() -> int:
    parser = argparse.ArgumentParser(description="Testdaten für die Analysen")
    parser.add_argument("--entfernen", action="store_true", help="Testdaten wieder löschen")
    argumente = parser.parse_args()
    logging.disable(logging.INFO)

    ziel = f"{dbSettings.database} auf {dbSettings.host}:{dbSettings.port}"
    if dbSettings.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"Abgebrochen: {ziel} liegt nicht auf diesem Rechner. Testdaten gehören nur in eine lokale Testdatenbank.")
        return 1
    print(f"Datenbank {ziel}")
    # Alles oder nichts
    with SessionLocal() as db:
        try:
            (entfernen if argumente.entfernen else anlegen)(db)
            db.commit()
        except Abbruch as grund:
            print(f"Abgebrochen: {grund}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
