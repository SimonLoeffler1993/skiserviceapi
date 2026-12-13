"""
POS-Connector für Fremdkassen, siehe app/services/posconnector.py.

/aufloesen und /uebergeben nur für im Center registrierte Connectoren (X-Posconnector-Token, siehe
app/services/posconnectorregistrierung.py), immer und ohne Benutzer-Weg: /uebergeben kann Vorgänge
bezahlt setzen. Ein Geräteschlüssel muss zum Bereich "posconnector" gehören (ein Scanner-Schlüssel reicht nicht).
/melden geht auch ohne Registrierung, damit der Connector im Center zum Registrieren auftaucht.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.v1.health import health_antwort
from app.core.zugriff import Zugriff, angemeldet, geraet_oder_angemeldet, recht
from app.db.deps import get_db
from app.schemas.antwort import Erfolg, Meldung
from app.schemas.health import HealthAntwort
from app.schemas.posconnector import (
    PosAufloesenAnfrage, PosAufloesung, PosConnectorGeraet, PosConnectorMeldung, PosMeldenAntwort,
    PosRegistrierungAendern, PosUebergabe,
)
from app.services import posconnector
from app.services import posconnectorregistrierung as registrierung
from app.services.posconnectorregistrierung import PosConnectorInfo, registrierter_posconnector
from app.utils.posconnectorregister import PosConnectorUnbekannt, UpdateNichtMoeglich, posconnector_register

router = APIRouter(
    prefix="/posconnector",
    tags=["posconnector"],
)

VERWALTEN = [Depends(recht("geraete.verwalten"))]


@router.post("/aufloesen", response_model=PosAufloesung, response_model_exclude_none=True)
def aufloesen(anfrage: PosAufloesenAnfrage, db: Session = Depends(get_db),
              _: PosConnectorInfo = Depends(registrierter_posconnector)):
    """
    Positionen mit Artikelnummern der Fremdkasse zu einem gescannten Code: ganzer Auftrag bzw. Verleih.
    art = "fremd" bei Codes, die kein Etikett der Skiservice-App sind. Schreibt nichts.
    """
    return posconnector.aufloesen(db, anfrage.code)


@router.post("/uebergeben", response_model=Meldung)
def uebergeben(daten: PosUebergabe, db: Session = Depends(get_db),
               connector: PosConnectorInfo = Depends(registrierter_posconnector)):
    """
    Nach dem Eingeben in der Fremdkasse: vermerkt es im Verlauf und setzt je nach Einstellung des Connectors
    (keine, verlauf, abgeholt, bezahlt_abgeholt) den Vorgang abgeholt bzw. bezahlt (ohne Quittung).
    """
    try:
        return Meldung(success=True, message=posconnector.uebergeben(
            db, daten, connector.name, connector.rueckmeldung))
    except posconnector.VorgangNichtGefunden as fehler:
        raise HTTPException(status_code=404, detail=str(fehler))


@router.post("/melden", response_model=PosMeldenAntwort, response_model_exclude_none=True,
             responses={503: {"model": HealthAntwort}})
def melden(meldung: PosConnectorMeldung, request: Request, db: Session = Depends(get_db),
           zugriff: Zugriff = Depends(geraet_oder_angemeldet("posconnector"))):
    """
    Health-Check des Lesers (alle 30 s): trägt ihn als verbunden ein und prüft die Datenbank, sonst 503.
    Wurde im Center ein Firmware-Update angestoßen, steht einmalig "update": true in der Antwort.
    registriert = Stand der Registrierung, registrierung = einmalig das Token nach dem Registrieren im Center.
    """
    antwort = health_antwort(db)
    # Bei einem Datenbankfehler (503) bleibt die Update-Anforderung für die nächste Meldung stehen
    datenbank_ok = isinstance(antwort, HealthAntwort)
    quelle = request.client.host if request.client else None
    update = posconnector_register.melden(
        meldung, health_check=datenbank_ok, schluessel=zugriff.schluessel.name if zugriff.schluessel else None,
        quelle=quelle,
    )
    if not datenbank_ok:
        return antwort
    stand, token, rueckmeldung = registrierung.bei_meldung(db, meldung, request.headers.get(registrierung.TOKEN_KOPF), quelle)
    return PosMeldenAntwort(status="ok", datenbank=True, update=True if update else None,
                            registriert=stand, registrierung=token, rueckmeldung=rueckmeldung)


@router.get("/geraete", response_model=list[PosConnectorGeraet], dependencies=[Depends(angemeldet)])
def geraete(db: Session = Depends(get_db)):
    """
    Alle POS-Connectoren der letzten 24 h und alle registrierten, verbunden = Meldung in den letzten 75 s.
    """
    return registrierung.liste(db)


@router.post("/geraete/{kennung}/update", response_model=PosConnectorGeraet, dependencies=VERWALTEN)
def update_anstossen(kennung: str):
    """
    Stößt das Firmware-Update von Leser und Tipper an (auch ohne Registrierung).
    Der Leser erfährt es bei seiner nächsten Meldung (spätestens nach 30 s).
    """
    try:
        return posconnector_register.update_anfordern(kennung)
    except PosConnectorUnbekannt:
        raise HTTPException(status_code=404, detail="POS-Connector nicht gefunden.")
    except UpdateNichtMoeglich as fehler:
        raise HTTPException(status_code=409, detail=str(fehler))


@router.post("/geraete/{kennung}/registrieren", response_model=PosConnectorGeraet, dependencies=VERWALTEN)
def registrieren(kennung: str, db: Session = Depends(get_db)):
    """
    Registriert (koppelt) einen gerade verbundenen POS-Connector. Das Token geht mit seiner nächsten
    Meldung an ihn, erst danach bekommt er Daten.
    """
    try:
        return registrierung.registrieren(db, kennung)
    except registrierung.RegistrierungFehler as fehler:
        raise HTTPException(status_code=fehler.status, detail=str(fehler))


# :path, weil die Kennung älterer Firmware der frei gewählte Name ist und "/" enthalten kann
@router.delete("/geraete/{kennung:path}", response_model=Erfolg, dependencies=VERWALTEN)
def geraet_loeschen(kennung: str, db: Session = Depends(get_db)):
    """
    Löscht einen getrennten POS-Connector aus der Liste, registriert oder nicht, samt Registrierung.
    409, solange er verbunden ist.
    """
    try:
        registrierung.loeschen(db, kennung)
    except registrierung.RegistrierungFehler as fehler:
        raise HTTPException(status_code=fehler.status, detail=str(fehler))
    return Erfolg(success=True)


@router.patch("/registrierung/{registrierung_id}", response_model=PosConnectorGeraet, dependencies=VERWALTEN)
def registrierung_aendern(registrierung_id: int, daten: PosRegistrierungAendern, db: Session = Depends(get_db)):
    """
    Sperrt bzw. entsperrt einen registrierten POS-Connector (das Token bleibt beim Leser) oder stellt ein, was nach
    dem Eingeben in der Fremdkasse mit dem Vorgang passiert. Das gilt sofort, der Leser zeigt es nach seiner nächsten Meldung.
    """
    try:
        return registrierung.aendern(db, registrierung_id, daten.aktiv, daten.rueckmeldung)
    except registrierung.RegistrierungFehler as fehler:
        raise HTTPException(status_code=fehler.status, detail=str(fehler))


@router.delete("/registrierung/{registrierung_id}", response_model=Erfolg, dependencies=VERWALTEN)
def registrierung_entfernen(registrierung_id: int, db: Session = Depends(get_db)):
    """Entfernt die Registrierung. Der Leser verwirft sein Token bei der nächsten Meldung."""
    try:
        registrierung.entfernen(db, registrierung_id)
    except registrierung.RegistrierungFehler as fehler:
        raise HTTPException(status_code=fehler.status, detail=str(fehler))
    return Erfolg(success=True)
