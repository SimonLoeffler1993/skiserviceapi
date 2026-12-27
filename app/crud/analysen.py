"""
Abfragen für die Analysen: je Bereich eine, nur mit den nötigen Spalten, dazu die gespeicherten Auswertungen.
Gerechnet wird in app/services/analysen.py.
"""
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models.analyse import Analyse
from app.models.kunde import SkiKunde
from app.models.materialski import EigenSki, SkiArt, VerleihSkiHersteller, VerleihSkiModell
from app.models.materialskiservice import VerleihSkiService
from app.models.ort import Ort
from app.models.quittung import Quittung, QuittungArtikel
from app.models.saison import Saison
from app.models.saisonverleih import SaisonVerleih, SaisonVerleihMaterial, SkiSaisonverleihPreise
from app.models.skiservice import Auftrag, Ski
from app.models.skiservicepreise import SkiServicePreise

_KUNDE = (SkiKunde.ID.label("kunde_id"), SkiKunde.Nachname, SkiKunde.Vorname, SkiKunde.Plz, Ort.Ort.label("ort"))
_ZAHLUNG = (Quittung.Bar, Quittung.Karte, Quittung.Ueberweisung)


def alle_saisons(db: Session) -> list[Saison]:
    """Älteste zuerst."""
    return sorted(db.query(Saison).all(), key=lambda s: (s.Start or date.min, s.ID))


def service_zeilen(db: Session, saison_ids: list[int] | None) -> list:
    """Jeder Ski mit seinem Auftrag. None = alle Saisons, auch Aufträge ohne Saison."""
    abfrage = (
        db.query(Ski.id.label("ski_id"), Ski.service, Ski.preis, Ski.bindung_check, Ski.bindung_preis, SkiServicePreise.Service.label("leistung"),
                 SkiServicePreise.KeinService, Auftrag.id.label("auftrag_id"), Auftrag.zu, Auftrag.start_date, Auftrag.wie,
                 Ski.status, Ski.fertig_date, Ski.bindung_status, Ski.gepueft,
                 Auftrag.fertig_date.label("auftrag_fertig"), Auftrag.abgeholt_am,
                 Auftrag.bezahlt, Auftrag.bezahlt_fremdkasse, Quittung.ID.label("quittung_id"), *_ZAHLUNG, *_KUNDE)
        .join(Ski.auftrag)
        .outerjoin(SkiServicePreise, SkiServicePreise.id == Ski.dienstleistung_id)
        .outerjoin(Quittung, Quittung.ID == Auftrag.quittung_id)
        .outerjoin(SkiKunde, SkiKunde.ID == Auftrag.kunden_id)
        .outerjoin(Ort, Ort.Postlz == SkiKunde.Plz)
    )
    if saison_ids is not None:
        abfrage = abfrage.filter(Auftrag.zu.in_([str(i) for i in saison_ids]))
    return abfrage.all()


def verleih_zeilen(db: Session, saison_ids: list[int] | None) -> list:
    """Jede Materialzeile mit ihrem Verleih."""
    abfrage = (
        db.query(SaisonVerleihMaterial.Preis, SaisonVerleihMaterial.PreisBezeichnung, SaisonVerleihMaterial.skinr,
                 SkiSaisonverleihPreise.Bezeichnung.label("leistung"), SkiArt.Art.label("skiart"),
                 VerleihSkiHersteller.Name.label("hersteller"), VerleihSkiModell.Modell.label("modell"),
                 SaisonVerleih.ID.label("verleih_id"), SaisonVerleih.Saison_ID, SaisonVerleih.Start_Am, SaisonVerleih.Art,
                 SaisonVerleih.Status, SaisonVerleih.Bezahlt, SaisonVerleih.Bezahlt_Fremdkasse,
                 Quittung.ID.label("quittung_id"), *_ZAHLUNG, *_KUNDE)
        .join(SaisonVerleihMaterial.saisonverleih)
        .outerjoin(SkiSaisonverleihPreise, SkiSaisonverleihPreise.ID == SaisonVerleihMaterial.Preis_ID)
        .outerjoin(EigenSki, EigenSki.SkiNr == SaisonVerleihMaterial.skinr)
        .outerjoin(VerleihSkiModell, VerleihSkiModell.ID == EigenSki.Modell_ID)
        .outerjoin(SkiArt, SkiArt.ID == VerleihSkiModell.Art_ID)
        .outerjoin(VerleihSkiHersteller, VerleihSkiHersteller.ID == VerleihSkiModell.Hersteller_ID)
        .outerjoin(Quittung, Quittung.ID == SaisonVerleih.QuittungID)
        .outerjoin(SkiKunde, SkiKunde.ID == SaisonVerleih.Kunde_ID)
        .outerjoin(Ort, Ort.Postlz == SkiKunde.Plz)
    )
    if saison_ids is not None:
        abfrage = abfrage.filter(SaisonVerleih.Saison_ID.in_(saison_ids))
    return abfrage.all()


def leihski_service_zeilen(db: Session) -> list:
    """Services an eigenen Leihski. Sie gehören zu keiner Saison, die ergibt sich erst aus dem Datum."""
    return (
        db.query(VerleihSkiService.ID, VerleihSkiService.Datum, VerleihSkiService.Bezeichnung, SkiArt.Art.label("skiart"),
                 VerleihSkiHersteller.Name.label("hersteller"), VerleihSkiModell.Modell.label("modell"))
        .join(EigenSki, EigenSki.ID == VerleihSkiService.EigenSki_ID)
        .outerjoin(VerleihSkiModell, VerleihSkiModell.ID == EigenSki.Modell_ID)
        .outerjoin(SkiArt, SkiArt.ID == VerleihSkiModell.Art_ID)
        .outerjoin(VerleihSkiHersteller, VerleihSkiHersteller.ID == VerleihSkiModell.Hersteller_ID)
        .all()
    )


def handware_zeilen(db: Session, saison_ids: list[int] | None) -> list:
    """Verkaufte Handware ohne stornierte Quittungen."""
    abfrage = (
        db.query(QuittungArtikel.Bezeichnung, QuittungArtikel.Preis, QuittungArtikel.Menge,
                 Quittung.ID.label("quittung_id"), Quittung.Saison_ID, Quittung.Erstellt_Am,
                 Quittung.Bezahlt, Quittung.Bezahlt_Am, *_ZAHLUNG)
        .join(QuittungArtikel.quittung)
        .filter(QuittungArtikel.Artikel_Kategorie == "Handware", Quittung.Storniert.is_(False))
    )
    if saison_ids is not None:
        abfrage = abfrage.filter(Quittung.Saison_ID.in_(saison_ids))
    return abfrage.all()


def kunden_saisons(db: Session) -> list[tuple[int, str]]:
    """(Kunde, Saison-ID als Text) aus Aufträgen und Verleihen aller Saisons."""
    auftraege = db.query(Auftrag.kunden_id, Auftrag.zu).distinct().all()
    verleihe = db.query(SaisonVerleih.Kunde_ID, SaisonVerleih.Saison_ID).distinct().all()
    return [(k, str(s)) for k, s in [*auftraege, *verleihe] if k is not None and s is not None]


def gespeicherte(db: Session) -> list[Analyse]:
    return db.query(Analyse).order_by(Analyse.Name, Analyse.ID).all()


def speichern(db: Session, name: str, konfiguration: str, benutzer_id: int | None) -> Analyse:
    analyse = Analyse(Name=name, Konfiguration=konfiguration, Angelegt_Von=benutzer_id, Angelegt_Am=datetime.now())
    db.add(analyse)
    db.commit()
    db.refresh(analyse)
    return analyse


def aendern(db: Session, analyse_id: int, name: str | None, konfiguration: str | None) -> Analyse | None:
    analyse = db.get(Analyse, analyse_id)
    if analyse is None:
        return None
    if name is not None:
        analyse.Name = name
    if konfiguration is not None:
        analyse.Konfiguration = konfiguration
    analyse.Geaendert_Am = datetime.now()
    db.commit()
    db.refresh(analyse)
    return analyse


def loeschen(db: Session, analyse_id: int) -> bool:
    geloescht = db.query(Analyse).filter(Analyse.ID == analyse_id).delete()
    db.commit()
    return geloescht > 0
