from datetime import datetime, date
from typing import Optional

from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy import update, desc, func, or_
from sqlalchemy.engine import CursorResult

from app.models.benutzer import Benutzer
from app.models.kunde import SkiKunde
from app.models.skiservice import Auftrag, Ski, AuftragNummer
from app.models.skiservicepreise import SkiServicePreise
from app.crud import saison as crud_saison
from app.crud.kunde import kunde_name_bedingungen
from app.schemas.skiservice import AuftragCreateSchema, AuftragUpdateSchema, SkiCreateSchema, SkiUpdateSchema
from app.services import einstellungen
from app.services import ereignisse
from app.crud.bindungsdaten import setze_bindungsdaten
from app.db.sperre import sperre

def auftrag_ladeoptionen() -> list:
    """Alles für AuftragSchema gesammelt laden, sonst kommen je Auftrag und Ski mehrere einzelne Abfragen dazu."""
    return [
        joinedload(Auftrag.kunde).joinedload(SkiKunde.Ort),
        selectinload(Auftrag.skis).options(joinedload(Ski.dienstleistung), selectinload(Ski.bindungsdaten)),
        # Nur der Anzeigename wird gebraucht, nicht die Gruppen des Benutzers
        joinedload(Auftrag.angelegt_von_benutzer).lazyload(Benutzer.mitgliedschaften),
        joinedload(Auftrag.geaendert_von_benutzer).lazyload(Benutzer.mitgliedschaften),
    ]

def getSkiserviceAuftrag(db: Session, skiservice_auftrag_id: int, mitski: bool = True):
    if mitski:
        return db.query(Auftrag).filter(Auftrag.id == skiservice_auftrag_id).options(*auftrag_ladeoptionen()).first()
    return db.query(Auftrag).filter(Auftrag.id == skiservice_auftrag_id).first()

def setzeSkiFertig(db: Session, skiservice_auftrag_id: int, ski_ids: list[int]):
    sperre(db, Auftrag.id, [skiservice_auftrag_id])
    auftrag = db.query(Auftrag).filter(Auftrag.id == skiservice_auftrag_id).options(selectinload(Auftrag.skis)).first()
    if not auftrag:
        return None, False
    
    alleFertig = True

    for ski in auftrag.skis:
        if ski.id in ski_ids:
            if ski.status != 1:
                ereignisse.erfasse(db, "ski_fertig", auftrag_id=auftrag.id, kunde_id=auftrag.kunden_id, text=ski.name or "")
            ski.status = 1  # Status auf "fertig" setzen
            ski.fertig_date = datetime.now().strftime("%d.%m.%Y")  # Fertigstellungsdatum setzen

        if ski.status != 1: # Wenn ein Ski nicht fertig ist, alleFertig auf False setzen
            alleFertig = False

    if alleFertig:
        auftrag.fertig_date = datetime.now().strftime("%d.%m.%Y")  # Auftragsfertigstellungsdatum setzen
        # Auftrag als fertig markieren, ein schon abgeholter bleibt abgeholt
        if auftrag.wie != "2":
            auftrag.wie = "1"
    

    db.commit()
    db.refresh(auftrag)
    return auftrag, alleFertig

def reserviere_benachrichtigung(db: Session, auftrag_id: int) -> bool:
    """
    Setzt den Auftrag vor dem Senden der Mail auf benachrichtigt. False, wenn er es schon ist: dann sendet
    gerade eine andere Anfrage. Schlägt das Senden fehl, mit setzeBenachrichtigt(…, False) zurücknehmen.
    """
    db.rollback()  # neue Transaktion, siehe sperre()
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = db.get(Auftrag, auftrag_id)
    if auftrag is None or (auftrag.benachrichtigt or "").lower() != "nein":
        db.rollback()
        return False
    auftrag.benachrichtigt = "Ja"
    db.commit()
    return True

def setzeBenachrichtigt(db: Session, skiservice_auftrag_id: int, benachrichtigt: bool = True):
    db.rollback()  # neue Transaktion: seit der letzten Abfrage lief evtl. minutenlang der Mailversand
    sperre(db, Auftrag.id, [skiservice_auftrag_id])
    auftrag = db.query(Auftrag).filter(Auftrag.id == skiservice_auftrag_id).first()
    if not auftrag:
        return False
    
    if benachrichtigt:
        auftrag.benachrichtigt = "Ja"
    else:
        auftrag.benachrichtigt = "Nein"

    db.commit()
    db.refresh(auftrag)
    return True

def neuAuftragNummer(db: Session):
    neu = AuftragNummer(
        Jahr=datetime.now().year
    )
    db.add(neu)
    db.commit()
    db.refresh(neu)
    return neu

def createSkiserviceAuftrag(db: Session, auftrag_data: AuftragCreateSchema):

    aktuelle_saison = crud_saison.get_AktuelleSaison(db)
    if aktuelle_saison is None:
        return None
    
    auftragNummer = neuAuftragNummer(db)
    name = aktuelle_saison.Name + einstellungen.hole("KUERZEL_SKISERVICE") + str(auftragNummer.NeuNr)

    new_auftrag = Auftrag(
        kunden_id=auftrag_data.kunden_id,
        abhol_date=auftrag_data.abhol_date,
        zu= str(aktuelle_saison.ID),
        name=name,
        skis=[Ski(
            name=f"{name}-{i+1}",
            service=ski.service,
            preis=ski.preis,
            komentar=ski.komentar,
            bindung_preis=ski.bindung_preis,
            bindung_check=ski.bindung_check
        ) for i, ski in enumerate(auftrag_data.skis)]
    )
    for ski, ski_daten in zip(new_auftrag.skis, auftrag_data.skis):
        _leistung_anwenden(db, ski, ski_daten.dienstleistung_id)
        _kein_service_anwenden(db, ski)
        _bindung_leistung_anwenden(db, ski)
        setze_bindungsdaten(db, ski, auftrag_data.kunden_id, ski_daten.bindungsdaten, ski_daten.vorlage_id)
    db.add(new_auftrag)
    db.flush()
    ereignisse.erfasse(db, "auftrag_angelegt", auftrag_id=new_auftrag.id, kunde_id=new_auftrag.kunden_id,
                       text=f"{name}, {len(new_auftrag.skis)} Ski")
    db.commit()
    db.refresh(new_auftrag)
    return new_auftrag

def setzeBindungGeprueft(db: Session, ski_ids: list[int]) -> list[int]:
    """Markiert die Bindungen als geprüft. Gibt die IDs der betroffenen Aufträge zurück, leer = keine Ski gefunden."""
    betroffen = [a for a, in db.query(Ski.auftrag_id).filter(Ski.id.in_(ski_ids)).distinct()]
    if not betroffen:
        return []
    # Neue Transaktion, damit die Sperre deren erste Abfrage ist (siehe sperre())
    db.rollback()
    sperre(db, Auftrag.id, betroffen)
    skis = db.query(Ski).filter(Ski.id.in_(ski_ids)).all()

    for ski in skis:
        if not ski.bindung_status:
            ereignisse.erfasse(db, "bindung_geprueft", auftrag_id=ski.auftrag_id,
                               kunde_id=ski.auftrag.kunden_id if ski.auftrag else None, text=ski.name or "")
        ski.bindung_status = True
        ski.gepueft = date.today()
        # Nur Bindungscheck („Kein Service“): mit der Prüfung ist der Ski fertig
        if ski.nur_bindung and ski.status != 1:
            ereignisse.erfasse(db, "ski_fertig", auftrag_id=ski.auftrag_id,
                               kunde_id=ski.auftrag.kunden_id if ski.auftrag else None, text=ski.name or "")
            ski.status = 1
            ski.fertig_date = datetime.now().strftime("%d.%m.%Y")
    auftrag_ids = sorted({ski.auftrag_id for ski in skis if ski.auftrag_id is not None})
    for auftrag in {ski.auftrag for ski in skis if ski.auftrag is not None}:
        _fertig_status_aktualisieren(auftrag)

    db.commit()
    return auftrag_ids

def auftraege_kunde(db: Session, kunde_id: int) -> list[Auftrag]:
    """Alle Aufträge eines Kunden über alle Saisons, neueste zuerst."""
    return (
        db.query(Auftrag)
        .filter(Auftrag.kunden_id == kunde_id)
        .options(*auftrag_ladeoptionen())
        .order_by(desc(Auftrag.id))
        .all()
    )

def get_skiservice_liste(
    db: Session,
    limit: int = 15,
    last_id: Optional[int] = None,
    saisonID: Optional[int] = None,
    alle: Optional[bool] = False,
    sortierung: str = "neueste",
    suche: Optional[str] = None,
    status: Optional[str] = None,
    bezahlt: Optional[str] = None,
    benachrichtigt: Optional[str] = None,
    erledigte: bool = True,
):
    # Falls keine Saison ID angegebn ist, wird die aktuelle Saison verwendet
    if saisonID is None:
        SkiSaison = crud_saison.get_AktuelleSaison(db)
        if SkiSaison is not None:
            saisonID = SkiSaison.ID

    # ZU ist eine Textspalte: mit einer Zahl verglichen könnte kein Index benutzt werden
    query = db.query(Auftrag).filter(Auftrag.zu == str(saisonID)).options(*auftrag_ladeoptionen())
    if suche and suche.strip():
        query = query.join(Auftrag.kunde).filter(*kunde_name_bedingungen(suche))

    # Wie: "1" fertig, "2" abgeholt, alles andere (auch NULL) gilt als in Bearbeitung
    if status == "fertig":
        query = query.filter(Auftrag.wie == "1")
    elif status == "abgeholt":
        query = query.filter(Auftrag.wie == "2")
    elif status == "bearbeitung":
        query = query.filter(or_(Auftrag.wie.is_(None), Auftrag.wie.notin_(["1", "2"])))

    # In alten Daten steht "ja" in unterschiedlicher Schreibweise, leer gilt als nein
    if bezahlt == "ja":
        query = query.filter(func.lower(Auftrag.bezahlt) == "ja")
    elif bezahlt == "fremdkasse":
        query = query.filter(func.lower(Auftrag.bezahlt) == "ja", Auftrag.bezahlt_fremdkasse.is_(True))
    elif bezahlt == "nein":
        query = query.filter(or_(Auftrag.bezahlt.is_(None), func.lower(Auftrag.bezahlt) != "ja"))

    # Erledigt = abgeholt und bezahlt
    if not erledigte:
        query = query.filter(or_(
            Auftrag.wie.is_(None), Auftrag.wie != "2",
            Auftrag.bezahlt.is_(None), func.lower(Auftrag.bezahlt) != "ja",
        ))

    if benachrichtigt == "ja":
        query = query.filter(func.lower(Auftrag.benachrichtigt) == "ja")
    elif benachrichtigt == "nein":
        query = query.filter(or_(Auftrag.benachrichtigt.is_(None), func.lower(Auftrag.benachrichtigt) != "ja"))

    if alle:
        return query.order_by(Auftrag.id).all()

    neueste = sortierung == "neueste"
    # Pagination anwenden, der Cursor folgt der Sortierung
    if last_id is not None:
        query = query.filter(Auftrag.id < last_id if neueste else Auftrag.id > last_id)

    return query.order_by(desc(Auftrag.id) if neueste else Auftrag.id).limit(limit).all()

def get_auftragid_from_skiid(db: Session, ski_id: int) -> Optional[int]:
    ski = db.query(Ski).filter(Ski.id == ski_id).first()
    if ski:
        return ski.auftrag_id
    return None

# --- Bearbeiten / Löschen ---

class AuftragGesperrt(Exception):
    """Bezahlte Aufträge dürfen nicht mehr geändert oder gelöscht werden."""


class LeistungUngueltig(Exception):
    """Die gewählte Leistung gibt es nicht, sie ist archiviert oder die Bindungs-Leistung."""


def _leistung_anwenden(db: Session, ski: Ski, dienstleistung_id: int | None) -> None:
    """Verknüpft den Ski mit der gewählten Leistung. None lässt die bisherige Zuordnung stehen."""
    if dienstleistung_id is None:
        return
    leistung = db.get(SkiServicePreise, dienstleistung_id)
    if leistung is None:
        raise LeistungUngueltig(f"Leistung {dienstleistung_id} nicht gefunden.")
    if leistung.Bindung:
        raise LeistungUngueltig("Die Bindungs-Leistung kann nicht als Service gewählt werden.")
    # Archiviert: nicht mehr neu wählbar, ein Ski, der sie schon hat, behält sie
    if leistung.Archiviert and ski.dienstleistung_id != leistung.id:
        raise LeistungUngueltig(f"Der Service „{leistung.Service}“ ist archiviert und kann nicht mehr gewählt werden.")
    ski.dienstleistung_id = leistung.id
    if not ski.service:
        ski.service = leistung.Service


def _kein_service_anwenden(db: Session, ski: Ski) -> None:
    """
    Leistung „Kein Service“: der Service-Preis ist immer 0. Der Bindungscheck ist im Center vorbelegt,
    lässt sich aber abwählen. Nach dem Setzen aller Felder aufrufen.
    Über die ID gelesen, die Relation ist nach dem Ändern der ID noch nicht neu geladen.
    """
    leistung = db.get(SkiServicePreise, ski.dienstleistung_id) if ski.dienstleistung_id else None
    if leistung is not None and leistung.KeinService:
        ski.preis = 0


def _bindung_leistung_anwenden(db: Session, ski: Ski) -> None:
    """Bindungscheck: hält die beim Beauftragen gültige Bindungs-Leistung fest, ohne Bindungscheck keine."""
    if not ski.bindung_check:
        ski.bindung_dienstleistung_id = None
    elif ski.bindung_dienstleistung_id is None:
        bindung = db.query(SkiServicePreise).filter(SkiServicePreise.Bindung == True).first()  # noqa: E712
        ski.bindung_dienstleistung_id = bindung.id if bindung else None


def _ist_bezahlt(auftrag: Auftrag) -> bool:
    return auftrag.bezahlt == "ja" or auftrag.quittung_id is not None


def _alle_ski_fertig(auftrag: Auftrag) -> bool:
    return bool(auftrag.skis) and all(ski.status == 1 for ski in auftrag.skis)


def fertig_mail_faellig(auftrag: Auftrag) -> bool:
    """
    Ob die Fertig-Mail jetzt fällig ist: alle Ski fertig und, je nach Einstellung
    SKISERVICE_FERTIG_MAIL_WANN, auch alle beauftragten Bindungschecks geprüft.
    Ski ohne Bindungscheck zählen als erledigt.
    """
    if not _alle_ski_fertig(auftrag):
        return False
    if einstellungen.hole("SKISERVICE_FERTIG_MAIL_WANN") != "service_bindung":
        return True
    return all(ski.bindung_status for ski in auftrag.skis if ski.bindung_check)


def _fertig_status_aktualisieren(auftrag: Auftrag):
    """
    Setzt den Auftrag auf fertig, wenn alle Ski fertig sind, sonst wieder auf offen.
    Ein abgeholter Auftrag bleibt abgeholt, nur sein Fertig-Datum wird mitgeführt.
    """
    if _alle_ski_fertig(auftrag):
        if auftrag.fertig_date is None or auftrag.wie not in ("1", "2"):
            auftrag.fertig_date = datetime.now().strftime("%d.%m.%Y")
        if auftrag.wie != "2":
            auftrag.wie = "1"
    else:
        auftrag.fertig_date = None
        if auftrag.wie != "2":
            auftrag.wie = None


def auftrag_abgeholt_anwenden(auftrag: Auftrag, abgeholt: bool):
    """
    Setzt den Auftrag auf abgeholt bzw. nimmt das zurück, ohne Commit (auch für die Kasse).
    Zurückgenommen ergibt sich der Status wieder aus den Ski.
    """
    if abgeholt:
        auftrag.wie = "2"
        auftrag.abgeholt_am = auftrag.abgeholt_am or date.today()
        return
    auftrag.abgeholt_am = None
    if auftrag.wie == "2":
        auftrag.wie = "1" if _alle_ski_fertig(auftrag) else None


def setzeAbgeholt(db: Session, auftrag_id: int, abgeholt: bool):
    """Auch bei bezahlten Aufträgen erlaubt: abgeholt wird oft erst nach dem Bezahlen."""
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return None
    war_abgeholt = auftrag.wie == "2"
    auftrag_abgeholt_anwenden(auftrag, abgeholt)
    if abgeholt != war_abgeholt:
        ereignisse.erfasse(db, "auftrag_abgeholt" if abgeholt else "auftrag_abgeholt_zurueck",
                           auftrag_id=auftrag.id, kunde_id=auftrag.kunden_id)
    db.commit()
    db.refresh(auftrag)
    return auftrag


def aendereAuftrag(db: Session, auftrag_id: int, daten: AuftragUpdateSchema):
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return None
    aenderungen = daten.model_dump(exclude_unset=True)
    if "kunden_id" in aenderungen and aenderungen["kunden_id"] is not None:
        auftrag.kunden_id = aenderungen["kunden_id"]
        # Bindungsdaten gehören zum Kunden des Auftrags
        for ski in auftrag.skis:
            if ski.bindungsdaten is not None:
                ski.bindungsdaten.Kunde_ID = auftrag.kunden_id
    if "abhol_date" in aenderungen:
        auftrag.abhol_date = aenderungen["abhol_date"] or None
    # Gleiche Werte wie setzeBenachrichtigt, jederzeit änderbar (auch nach dem Bezahlen)
    if aenderungen.get("benachrichtigt") is not None:
        auftrag.benachrichtigt = "Ja" if aenderungen["benachrichtigt"] else "Nein"
    db.commit()
    db.refresh(auftrag)
    return auftrag


def fuegeSkiHinzu(db: Session, auftrag_id: int, ski_daten: SkiCreateSchema):
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return None
    if _ist_bezahlt(auftrag):
        raise AuftragGesperrt("Der Auftrag ist bezahlt und kann nicht mehr erweitert werden.")

    # Laufende Nummer aus den vorhandenen Ski-Namen ermitteln (z.B. 25/26S12-3)
    nummern = [int(s.name.rsplit("-", 1)[1]) for s in auftrag.skis if s.name and s.name.rsplit("-", 1)[-1].isdigit()]
    naechste = max(nummern, default=0) + 1

    neuer_ski = Ski(
        name=f"{auftrag.name}-{naechste}",
        service=ski_daten.service,
        preis=ski_daten.preis,
        komentar=ski_daten.komentar,
        bindung_preis=ski_daten.bindung_preis,
        bindung_check=ski_daten.bindung_check,
    )
    _leistung_anwenden(db, neuer_ski, ski_daten.dienstleistung_id)
    _kein_service_anwenden(db, neuer_ski)
    _bindung_leistung_anwenden(db, neuer_ski)
    auftrag.skis.append(neuer_ski)
    setze_bindungsdaten(db, neuer_ski, auftrag.kunden_id, ski_daten.bindungsdaten, ski_daten.vorlage_id)
    _fertig_status_aktualisieren(auftrag)
    db.commit()
    db.refresh(auftrag)
    return auftrag


def aendereSki(db: Session, auftrag_id: int, ski_id: int, daten: SkiUpdateSchema):
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return None
    ski = next((s for s in auftrag.skis if s.id == ski_id), None)
    if ski is None:
        return None

    aenderungen = daten.model_dump(exclude_unset=True)
    # Bindungsdaten werden getrennt behandelt
    bindung_geaendert = "bindungsdaten" in aenderungen or aenderungen.get("bindung_check") is False
    aenderungen.pop("bindungsdaten", None)
    aenderungen.pop("vorlage_id", None)
    preisrelevant = {"service", "dienstleistung_id", "preis", "bindung_check", "bindung_preis"} & aenderungen.keys()
    if preisrelevant and _ist_bezahlt(auftrag):
        raise AuftragGesperrt("Der Auftrag ist bezahlt, Service und Preise können nicht mehr geändert werden.")

    status_vorher = ski.status
    neue_leistung = aenderungen.pop("dienstleistung_id", None)
    # Anderer Service-Text ohne Leistung (älterer Client): die alte Zuordnung passt nicht mehr
    if neue_leistung is None and aenderungen.get("service") not in (None, ski.service):
        ski.dienstleistung_id = None
    _leistung_anwenden(db, ski, neue_leistung)
    for feld, wert in aenderungen.items():
        if wert is None and feld not in ("komentar",):
            continue
        setattr(ski, feld, wert)
    if preisrelevant:
        _kein_service_anwenden(db, ski)
    if "bindung_check" in aenderungen:
        _bindung_leistung_anwenden(db, ski)
    if "status" in aenderungen and (status_vorher == 1) != (ski.status == 1):
        ereignisse.erfasse(db, "ski_fertig" if ski.status == 1 else "ski_fertig_zurueck",
                           auftrag_id=auftrag.id, kunde_id=auftrag.kunden_id, text=ski.name or "")

    if "status" in aenderungen:
        ski.fertig_date = datetime.now().strftime("%d.%m.%Y") if ski.status == 1 else None
        _fertig_status_aktualisieren(auftrag)

    # Bindungsdaten sind auch nach dem Bezahlen änderbar, sie betreffen keinen Preis
    if bindung_geaendert:
        setze_bindungsdaten(db, ski, auftrag.kunden_id, daten.bindungsdaten, daten.vorlage_id)

    db.commit()
    db.refresh(auftrag)
    return auftrag


def entferneSki(db: Session, auftrag_id: int, ski_id: int):
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return None
    if _ist_bezahlt(auftrag):
        raise AuftragGesperrt("Der Auftrag ist bezahlt, es können keine Ski entfernt werden.")
    ski = next((s for s in auftrag.skis if s.id == ski_id), None)
    if ski is None:
        return None
    if len(auftrag.skis) == 1:
        raise AuftragGesperrt("Der letzte Ski kann nicht entfernt werden. Bitte stattdessen den Auftrag löschen.")

    auftrag.skis.remove(ski)
    _fertig_status_aktualisieren(auftrag)
    db.commit()
    db.refresh(auftrag)
    return auftrag


def loescheAuftrag(db: Session, auftrag_id: int) -> bool:
    sperre(db, Auftrag.id, [auftrag_id])
    auftrag = getSkiserviceAuftrag(db, auftrag_id)
    if auftrag is None:
        return False
    if _ist_bezahlt(auftrag):
        raise AuftragGesperrt("Der Auftrag ist bezahlt und kann nicht gelöscht werden.")
    # Ohne Auftrag_ID: die Zeile verschwindet, das Ereignis bleibt beim Kunden
    ereignisse.erfasse(db, "auftrag_geloescht", kunde_id=auftrag.kunden_id, text=auftrag.name or "")
    db.delete(auftrag)
    db.commit()
    return True
