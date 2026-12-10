from typing import Literal

from sqlalchemy.orm import Session

from app.models.skiservicepreise import SkiServicePreise
from app.schemas.skiservicepreise import SkiServicePreiseBase, SkiServicePreisUpdate

def get_ski_service_preise(db: Session):
    return db.query(SkiServicePreise).all()

def create_ski_service_preis(db: Session, preis_data: SkiServicePreiseBase):
    # db_service_preis = SkiServicePreiseBase(**preis_data.model_dump())
    new_preis = SkiServicePreise(
        Service=preis_data.service,
        Preis=str(preis_data.preis),
        Bindung=preis_data.bindung,
        Artikelnummer=preis_data.artikelnummer,
    )
    db.add(new_preis)
    db.commit()
    db.refresh(new_preis)
    return new_preis

def setze_bindungsservice(db: Session, bindungsserviceid: int):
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
    """Ändert Name, Preis und/oder Artikelnummer der Fremdkasse. Bestehende Skis behalten ihre Kopie von Name und Preis."""
    preis = hole_ski_service_preis(db, preis_id)
    if not preis:
        return None
    werte = daten.model_dump(exclude_unset=True)
    if werte.get("service") is not None:
        preis.Service = werte["service"].strip()
    if werte.get("preis") is not None:
        preis.Preis = str(werte["preis"])
    if "artikelnummer" in werte:
        preis.Artikelnummer = werte["artikelnummer"]
    db.commit()
    db.refresh(preis)
    return preis


def loesche_ski_service_preis(db: Session, preis_id: int) -> Literal["nicht_gefunden", "bindung"] | None:
    """Löscht einen Service. Der aktuelle Bindungsservice bleibt, sonst fehlt der Bindungspreis."""
    preis = hole_ski_service_preis(db, preis_id)
    if not preis:
        return "nicht_gefunden"
    if preis.Bindung:
        return "bindung"
    db.delete(preis)
    db.commit()
    return None
