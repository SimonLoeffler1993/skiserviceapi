from typing import Literal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.skiservice import Ski
from app.models.skiservicepreise import SkiServicePreise
from app.schemas.skiservicepreise import SkiServicePreiseBase, SkiServicePreisUpdate, SkiServicePreisVerwendung

def get_ski_service_preise(db: Session):
    return db.query(SkiServicePreise).order_by(SkiServicePreise.id).all()

class KeinServiceKonflikt(Exception):
    """„Kein Service“ und Bindungsservice schließen sich aus."""


KEIN_SERVICE_BINDUNG = "Der Bindungsservice kann nicht „Kein Service“ sein."


def create_ski_service_preis(db: Session, preis_data: SkiServicePreiseBase):
    if preis_data.kein_service and preis_data.bindung:
        raise KeinServiceKonflikt(KEIN_SERVICE_BINDUNG)
    new_preis = SkiServicePreise(
        Service=preis_data.service,
        # Kein Service kostet nie etwas
        Preis="0" if preis_data.kein_service else str(preis_data.preis),
        Bindung=preis_data.bindung,
        Artikelnummer=preis_data.artikelnummer,
        KeinService=preis_data.kein_service,
    )
    db.add(new_preis)
    db.commit()
    db.refresh(new_preis)
    return new_preis

class LeistungArchiviert(Exception):
    """Eine archivierte Leistung kann nicht Bindungsservice werden."""


def setze_bindungsservice(db: Session, bindungsserviceid: int):
    kandidat = db.get(SkiServicePreise, bindungsserviceid)
    if kandidat is not None and kandidat.Archiviert:
        raise LeistungArchiviert("Ein archivierter Service kann nicht Bindungsservice werden. Erst wiederherstellen.")
    if kandidat is not None and kandidat.KeinService:
        raise KeinServiceKonflikt(KEIN_SERVICE_BINDUNG)
    aktuellerBindungsService = db.query(SkiServicePreise).filter(SkiServicePreise.Bindung == True).first()
    if aktuellerBindungsService:
        if aktuellerBindungsService.id == bindungsserviceid:
            return aktuellerBindungsService  # bereits gesetzt

        neuerBindungsService = db.query(SkiServicePreise).filter(SkiServicePreise.id == bindungsserviceid).first()
        if not neuerBindungsService:
            return None  # keine Änderungen vorgenommen

        aktuellerBindungsService.Bindung = False
        neuerBindungsService.Bindung = True
    else:
        neuerBindungsService = db.query(SkiServicePreise).filter(SkiServicePreise.id == bindungsserviceid).first()
        if not neuerBindungsService:
            return None
        neuerBindungsService.Bindung = True

    db.commit()
    db.refresh(neuerBindungsService)
    return neuerBindungsService

def hole_ski_service_preis(db: Session, preis_id: int) -> SkiServicePreise | None:
    return db.get(SkiServicePreise, preis_id)


def aendere_ski_service_preis(db: Session, preis_id: int, daten: SkiServicePreisUpdate) -> SkiServicePreise | None:
    """
    Ändert Name, Preis, Artikelnummer der Fremdkasse und/oder „Kein Service“.
    Bestehende Skis behalten ihre Kopie von Name und Preis.
    """
    preis = hole_ski_service_preis(db, preis_id)
    if not preis:
        return None
    werte = daten.model_dump(exclude_unset=True)
    if werte.get("kein_service") is not None:
        if werte["kein_service"] and preis.Bindung:
            raise KeinServiceKonflikt(KEIN_SERVICE_BINDUNG)
        preis.KeinService = werte["kein_service"]
    if werte.get("service") is not None:
        preis.Service = werte["service"].strip()
    if werte.get("preis") is not None:
        preis.Preis = str(werte["preis"])
    if "artikelnummer" in werte:
        preis.Artikelnummer = werte["artikelnummer"]
    if preis.KeinService:
        preis.Preis = "0"
    db.commit()
    db.refresh(preis)
    return preis


def verwendung(db: Session, preis_id: int) -> SkiServicePreisVerwendung:
    """Zählt die Ski, die die Leistung als Service bzw. als Bindungscheck verknüpfen."""
    skis = db.query(func.count(Ski.id)).filter(Ski.dienstleistung_id == preis_id).scalar() or 0
    bindungen = db.query(func.count(Ski.id)).filter(Ski.bindung_dienstleistung_id == preis_id).scalar() or 0
    return SkiServicePreisVerwendung(Skis=skis, Bindungen=bindungen)


def loesche_ski_service_preis(db: Session, preis_id: int) -> Literal["nicht_gefunden", "bindung", "verwendet"] | None:
    """
    Löscht einen Service endgültig, nur wenn kein Ski ihn verknüpft (sonst verlören die Ski ihre Leistung
    und damit z.B. die Artikelnummer der Fremdkasse): dann bleibt nur Archivieren.
    Der aktuelle Bindungsservice bleibt, sonst fehlt der Bindungspreis.
    """
    preis = hole_ski_service_preis(db, preis_id)
    if not preis:
        return "nicht_gefunden"
    if preis.Bindung:
        return "bindung"
    benutzt = verwendung(db, preis_id)
    if benutzt.Skis or benutzt.Bindungen:
        return "verwendet"
    db.delete(preis)
    db.commit()
    return None


def setze_archiviert(db: Session, preis_id: int, archiviert: bool) -> SkiServicePreise | Literal["nicht_gefunden", "bindung"]:
    """Archivieren oder wiederherstellen. Der aktuelle Bindungsservice kann nicht archiviert werden."""
    preis = hole_ski_service_preis(db, preis_id)
    if not preis:
        return "nicht_gefunden"
    if archiviert and preis.Bindung:
        return "bindung"
    preis.Archiviert = archiviert
    db.commit()
    db.refresh(preis)
    return preis
