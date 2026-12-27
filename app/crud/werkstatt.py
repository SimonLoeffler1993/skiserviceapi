"""
Abfragen für das Werkstatt-Dashboard: offene Arbeit, kleine Auswertung und Verleih-Zahlen.
Die Datumsfelder im Skiservice sind teils Text ("TT.MM.JJJJ"), deshalb wird in Python gezählt.
"""
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.kunde import SkiKunde
from app.models.saisonverleih import SaisonVerleih, SaisonVerleihMaterial
from app.models.skiservice import Auftrag, Ski
from app.models.skiservicepreise import SkiServicePreise
from app.schemas.werkstatt import (VerleihStatusZahlen, WerkstattAuswertung, WerkstattSki, WerkstattVerleih,
                                   WerkstattVerleihZahlen, Zeitraum)

VERLEIH_STATUS = ("vorbereitung", "vorbereitet", "unterwegs", "zurueck")


# Es kommen immer wieder dieselben Tage vor, strptime ist bei tausenden Ski der teuerste Schritt
@lru_cache(maxsize=2048)
def _text_datum(text: Optional[str]) -> Optional[date]:
    """ "TT.MM.JJJJ" als Datum, None bei leerem oder ungültigem Text."""
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def _kunde_name(kunde) -> str:
    if kunde is None:
        return "Ohne Kunde"
    return ", ".join(t for t in (kunde.Nachname, kunde.Vorname) if t) or "Ohne Kunde"


def _zaehle(zeitraum: Zeitraum, am: Optional[date], heute: date) -> None:
    """Ein erledigtes Teil in heute / woche / saison einsortieren."""
    zeitraum.saison += 1
    if am is None:
        return
    if am == heute:
        zeitraum.heute += 1
    if heute - timedelta(days=6) <= am <= heute:
        zeitraum.woche += 1


def offene_ski(db: Session, saison_id: int) -> list[WerkstattSki]:
    """Ski der Saison, deren Leistung oder Bindungscheck noch offen ist. Dringendste zuerst."""
    # „Kein Service“ (nur Bindungscheck) hat keine offene Leistung, nur die Bindung
    nur_bindung = SkiServicePreise.KeinService.is_(True)
    service_offen = and_(or_(Ski.status.is_(None), Ski.status != 1), or_(SkiServicePreise.id.is_(None), ~nur_bindung))
    bindung_offen = and_(Ski.bindung_check.is_(True), or_(Ski.bindung_status.is_(None), Ski.bindung_status.is_(False)))
    # Nur die nötigen Spalten: ganze Objekte aufzubauen dauert bei vielen offenen Ski ein Mehrfaches
    zeilen = (
        db.query(Ski.id, Ski.name, Ski.service, Ski.komentar, Ski.status, Ski.bindung_check, Ski.bindung_status,
                 Auftrag.id.label("auftrag_id"), Auftrag.name.label("auftrag_name"), Auftrag.abhol_date,
                 SkiKunde.Nachname, SkiKunde.Vorname, SkiServicePreise.KeinService)
        .join(Ski.auftrag)
        .outerjoin(Auftrag.kunde)
        .outerjoin(SkiServicePreise, SkiServicePreise.id == Ski.dienstleistung_id)
        .filter(Auftrag.zu == str(saison_id))
        # Abgeholte Aufträge sind erledigt
        .filter(or_(Auftrag.wie.is_(None), Auftrag.wie != "2"))
        .filter(or_(service_offen, bindung_offen))
        .all()
    )

    ergebnis = [
        WerkstattSki(
            ski_id=z.id,
            ski_name=z.name,
            auftrag_id=z.auftrag_id,
            auftrag_name=z.auftrag_name,
            kunde_name=_kunde_name(z),
            service=z.service,
            komentar=z.komentar,
            service_offen=z.status != 1 and not z.KeinService,
            bindung_offen=bool(z.bindung_check) and not z.bindung_status,
            abhol_date=z.abhol_date,
        )
        for z in zeilen
    ]

    # Nach Fertig-bis-Datum, ohne Datum ans Ende, dann nach Auftrag und Ski
    ergebnis.sort(key=lambda e: (_text_datum(e.abhol_date) or date.max, e.auftrag_id, e.ski_id))
    return ergebnis


def offene_verleihe(db: Session, saison_id: int) -> list[WerkstattVerleih]:
    """Verleihe in Vorbereitung (Bindungen noch nicht alle geprüft), früheste zuerst."""
    verleihe = (
        db.query(SaisonVerleih)
        .filter(SaisonVerleih.Saison_ID == saison_id, SaisonVerleih.Status == "vorbereitung")
        .options(selectinload(SaisonVerleih.Material), joinedload(SaisonVerleih.Kunde))
        .order_by(SaisonVerleih.Start_Am, SaisonVerleih.ID)
        .all()
    )
    return [
        WerkstattVerleih(
            ID=verleih.ID,
            Name=verleih.Name,
            Art=verleih.Art,
            kunde_name=_kunde_name(verleih.Kunde),
            Start_Am=verleih.Start_Am,
            Ende_Am=verleih.Ende_Am,
            material_gesamt=len(verleih.Material),
            material_geprueft=sum(1 for m in verleih.Material if m.BindungGeprueft),
        )
        for verleih in verleihe
    ]


def auswertung(db: Session, saison_id: int) -> WerkstattAuswertung:
    """Wie viele Ski eingestellt wurden und wie viele einen Service bekommen haben."""
    heute = date.today()

    eingestellt_service = Zeitraum()
    service_fertig = Zeitraum()
    ski_gesamt = bindung_gesamt = service_offen = bindung_offen = 0

    zeilen = (
        db.query(Ski.status, Ski.fertig_date, Ski.bindung_check, Ski.bindung_status, Ski.gepueft, Auftrag.wie,
                 SkiServicePreise.KeinService)
        .join(Ski.auftrag)
        .outerjoin(SkiServicePreise, SkiServicePreise.id == Ski.dienstleistung_id)
        .filter(Auftrag.zu == str(saison_id))
        .all()
    )
    for status, fertig_date, bindung_check, bindung_status, gepueft, wie, kein_service in zeilen:
        ski_gesamt += 1
        abgeholt = wie == "2"
        if kein_service:
            pass  # nur Bindungscheck: zählt nicht als Service
        elif status == 1:
            _zaehle(service_fertig, _text_datum(fertig_date), heute)
        elif not abgeholt:
            service_offen += 1
        if bindung_check:
            bindung_gesamt += 1
            if bindung_status:
                _zaehle(eingestellt_service, gepueft, heute)
            elif not abgeholt:
                bindung_offen += 1

    eingestellt_verleih = Zeitraum()
    verleih_material_gesamt = verleih_bindung_offen = 0
    material = (
        db.query(SaisonVerleihMaterial.BindungGeprueft, SaisonVerleihMaterial.BindungGeprueft_Am, SaisonVerleih.Status)
        .join(SaisonVerleihMaterial.saisonverleih)
        .filter(SaisonVerleih.Saison_ID == saison_id)
        .all()
    )
    for geprueft, geprueft_am, status in material:
        verleih_material_gesamt += 1
        if geprueft:
            _zaehle(eingestellt_verleih, geprueft_am, heute)
        elif status == "vorbereitung":
            verleih_bindung_offen += 1

    return WerkstattAuswertung(
        eingestellt_service=eingestellt_service,
        eingestellt_verleih=eingestellt_verleih,
        service_fertig=service_fertig,
        ski_gesamt=ski_gesamt,
        bindung_gesamt=bindung_gesamt,
        service_offen=service_offen,
        bindung_offen=bindung_offen,
        verleih_material_gesamt=verleih_material_gesamt,
        verleih_bindung_offen=verleih_bindung_offen,
    )


def verleih_zahlen(db: Session, saison_id: int) -> WerkstattVerleihZahlen:
    """Anzahl der Verleihe je Art und Status, dazu unbezahlte und fällige Rückgaben."""
    zahlen = {"saison": VerleihStatusZahlen(), "tag": VerleihStatusZahlen()}

    je_status = (
        db.query(SaisonVerleih.Art, SaisonVerleih.Status, func.count(SaisonVerleih.ID))
        .filter(SaisonVerleih.Saison_ID == saison_id)
        .group_by(SaisonVerleih.Art, SaisonVerleih.Status)
        .all()
    )
    for art, status, anzahl in je_status:
        if art not in zahlen:
            continue
        zahlen[art].gesamt += anzahl
        if status in VERLEIH_STATUS:
            setattr(zahlen[art], status, getattr(zahlen[art], status) + anzahl)

    unbezahlt = (
        db.query(SaisonVerleih.Art, func.count(SaisonVerleih.ID))
        .filter(SaisonVerleih.Saison_ID == saison_id)
        .filter(or_(SaisonVerleih.Bezahlt.is_(None), SaisonVerleih.Bezahlt.is_(False)))
        .group_by(SaisonVerleih.Art)
        .all()
    )
    for art, anzahl in unbezahlt:
        if art in zahlen:
            zahlen[art].unbezahlt = anzahl

    zahlen["tag"].rueckgabe_faellig = (
        db.query(func.count(SaisonVerleih.ID))
        .filter(
            SaisonVerleih.Saison_ID == saison_id,
            SaisonVerleih.Art == "tag",
            SaisonVerleih.Status == "unterwegs",
            SaisonVerleih.Ende_Am <= date.today(),
        )
        .scalar()
    ) or 0

    return WerkstattVerleihZahlen(**zahlen)
