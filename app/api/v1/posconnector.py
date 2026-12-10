"""
POS-Connector für Fremdkassen, siehe app/services/posconnector.py.
Zugriff mit einem Geräteschlüssel des Bereichs "posconnector" (oder als angemeldeter Benutzer).
Ein Scanner-Schlüssel reicht bewusst nicht: /uebergeben kann Vorgänge bezahlt setzen.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.v1.health import health_antwort
from app.core.zugriff import Zugriff, angemeldet, geraet_oder_angemeldet, pruefe_recht
from app.db.deps import get_db
from app.schemas.antwort import Meldung
from app.schemas.health import HealthAntwort
from app.schemas.posconnector import (
    PosAufloesenAnfrage, PosAufloesung, PosConnectorGeraet, PosConnectorMeldung, PosUebergabe,
)
from app.services import posconnector
from app.utils.posconnectorregister import posconnector_register

router = APIRouter(
    prefix="/posconnector",
    tags=["posconnector"],
)


@router.post("/aufloesen", response_model=PosAufloesung, response_model_exclude_none=True)
def aufloesen(anfrage: PosAufloesenAnfrage, db: Session = Depends(get_db),
              _: Zugriff = Depends(geraet_oder_angemeldet("posconnector"))):
    """
    Positionen mit Artikelnummern der Fremdkasse zu einem gescannten Code: ganzer Auftrag bzw. Verleih.
    art = "fremd" bei Codes, die kein Etikett der Skiservice-App sind. Schreibt nichts.
    """
    return posconnector.aufloesen(db, anfrage.code)


@router.post("/uebergeben", response_model=Meldung)
def uebergeben(daten: PosUebergabe, db: Session = Depends(get_db),
               zugriff: Zugriff = Depends(geraet_oder_angemeldet("posconnector"))):
    """
    Nach dem Eingeben in der Fremdkasse: vermerkt es im Verlauf und setzt je nach rueckmeldung
    (keine, verlauf, abgeholt, bezahlt_abgeholt) den Vorgang abgeholt bzw. bezahlt (ohne Quittung).
    """
    # Ein Gerät mit POS-Connector-Schlüssel darf das, Benutzer brauchen die passenden Rechte
    if zugriff.schluessel is None and daten.rueckmeldung != "keine":
        pruefe_recht("skiservice.status" if daten.art == "service" else "verleih.status", zugriff)
        if daten.rueckmeldung == "bezahlt_abgeholt":
            pruefe_recht("quittungen.verwalten", zugriff)
    try:
        return Meldung(success=True, message=posconnector.uebergeben(db, daten))
    except posconnector.VorgangNichtGefunden as fehler:
        raise HTTPException(status_code=404, detail=str(fehler))


@router.post("/melden", response_model=HealthAntwort, responses={503: {"model": HealthAntwort}})
def melden(meldung: PosConnectorMeldung, db: Session = Depends(get_db),
           zugriff: Zugriff = Depends(geraet_oder_angemeldet("posconnector"))):
    """Health-Check des Lesers (alle 30 s): trägt ihn als verbunden ein und prüft die Datenbank, sonst 503."""
    posconnector_register.melden(meldung, schluessel=zugriff.schluessel.name if zugriff.schluessel else None)
    return health_antwort(db)


@router.get("/geraete", response_model=list[PosConnectorGeraet], dependencies=[Depends(angemeldet)])
def geraete():
    """Alle POS-Connectoren der letzten 24 h, verbunden = Meldung in den letzten 75 s."""
    return posconnector_register.liste()
