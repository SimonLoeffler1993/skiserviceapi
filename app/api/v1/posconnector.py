"""
POS-Connector für Fremdkassen, siehe app/services/posconnector.py.

/aufloesen und /uebergeben nur für im Center registrierte Connectoren (X-Posconnector-Token, siehe
app/services/posconnectorregistrierung.py), immer und ohne Benutzer-Weg: /uebergeben kann Vorgänge
bezahlt setzen. Ein Geräteschlüssel muss zum Bereich "posconnector" gehören (ein Scanner-Schlüssel reicht nicht).
/melden geht auch ohne Registrierung, damit der Connector im Center zum Registrieren auftaucht.

Aus dem Center senden: /geraete/{kennung}/senden legt den Vorgang ab, der Leser holt ihn über /warten (Long-Poll)
und meldet /ergebnis, siehe app/utils/posconnectorauftraege.py.
"""
import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.v1.health import health_antwort
from app.core.zugriff import Zugriff, angemeldet, geraet_oder_angemeldet, recht
from app.db.deps import get_db
from app.schemas.antwort import Erfolg, Meldung
from app.schemas.health import HealthAntwort
from app.schemas.posconnector import (
    PosAufloesenAnfrage, PosAufloesung, PosConnectorGeraet, PosConnectorMeldung, PosMeldenAntwort,
    PosErgebnis, PosRegistrierungAendern, PosSenden, PosSendeStand, PosUebergabe, PosWartenAntwort,
)
from app.services import posconnector
from app.services import posconnectorregistrierung as registrierung
from app.services.posconnectorregistrierung import PosConnectorInfo, registrierter_posconnector
from app.utils.posconnectorauftraege import SendeAuftrag, posconnector_auftraege
from app.utils.posconnectorregister import PosConnectorUnbekannt, UpdateNichtMoeglich, posconnector_register

router = APIRouter(
    prefix="/posconnector",
    tags=["posconnector"],
)

VERWALTEN = [Depends(recht("geraete.verwalten"))]
# Senden kann den Vorgang je nach Einstellung bezahlt setzen
KASSIEREN = [Depends(recht("kasse.kassieren"))]

# So lange hält /warten die Anfrage des Lesers offen. Muss unter seinem Timeout liegen (fernauftrag.cpp)
WARTEN_SEKUNDEN = 20
WARTEN_TAKT_SEKUNDEN = 0.25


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
    auftrag = posconnector_auftraege.hole(daten.auftrag_id) if daten.auftrag_id else None
    # Nur der eigene Auftrag zu genau diesem Vorgang zählt, sonst wie gescannt
    if auftrag and (auftrag.chip_id, auftrag.art, auftrag.vorgang_id) != (connector.chip_id, daten.art, daten.vorgang_id):
        auftrag = None
    try:
        return Meldung(success=True, message=posconnector.uebergeben(
            db, daten, connector.name, connector.rueckmeldung, auftrag))
    except posconnector.VorgangNichtGefunden as fehler:
        raise HTTPException(status_code=404, detail=str(fehler))


@router.post("/warten", response_model=PosWartenAntwort, response_model_exclude_none=True)
async def warten(request: Request, connector: PosConnectorInfo = Depends(registrierter_posconnector)):
    """
    Long-Poll des Lesers: antwortet, sobald im Center ein Vorgang für ihn gesendet wird, sonst nach 20 s leer.
    Jeder Auftrag wird höchstens einmal ausgeliefert. Hält bewusst keine Datenbankverbindung.
    """
    nummer = posconnector_auftraege.warten_beginnen(connector.chip_id)
    ende = asyncio.get_running_loop().time() + WARTEN_SEKUNDEN
    while asyncio.get_running_loop().time() < ende and posconnector_auftraege.ist_aktuell(connector.chip_id, nummer):
        # Vor dem Abholen: an eine getrennte Verbindung ausgeliefert wäre der Auftrag verloren
        if await request.is_disconnected():
            break
        auftrag = posconnector_auftraege.abholen(connector.chip_id, nummer)
        if auftrag:
            return PosWartenAntwort(auftrag_id=auftrag.id, code=posconnector.code_fuer(auftrag.art, auftrag.vorgang_id))
        await asyncio.sleep(WARTEN_TAKT_SEKUNDEN)
    return PosWartenAntwort()


@router.post("/ergebnis", response_model=Erfolg)
def ergebnis(daten: PosErgebnis, connector: PosConnectorInfo = Depends(registrierter_posconnector)):
    """Ergebnis eines aus dem Center gesendeten Vorgangs, darf wiederholt ankommen."""
    if not posconnector_auftraege.ergebnis(connector.chip_id, daten.auftrag_id, daten.ok, daten.meldung):
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden.")
    return Erfolg(success=True)


def _sende_stand(auftrag: SendeAuftrag) -> PosSendeStand:
    return PosSendeStand(id=auftrag.id, stand=auftrag.stand, meldung=auftrag.meldung)


@router.get("/vorschau", response_model=PosAufloesung, response_model_exclude_none=True, dependencies=KASSIEREN)
def vorschau(art: Literal["service", "verleih"], vorgang_id: int, db: Session = Depends(get_db)):
    """Center: was beim Senden in die Fremdkasse eingegeben würde. Schreibt nichts."""
    return posconnector.aufloesen(db, posconnector.code_fuer(art, vorgang_id))


@router.post("/geraete/{kennung}/senden", response_model=PosSendeStand, dependencies=KASSIEREN)
def senden(kennung: str, daten: PosSenden, db: Session = Depends(get_db)):
    """
    Sendet einen Auftrag bzw. Verleih an die Fremdkasse. 409 mit Grund, wenn der Connector nicht bereit ist,
    gerade schon ein Vorgang läuft oder es nichts einzugeben gibt. Danach den Stand über /senden/{id} abfragen.
    """
    try:
        return _sende_stand(posconnector.senden(db, kennung, daten.art, daten.vorgang_id))
    except posconnector.VorgangNichtGefunden as fehler:
        raise HTTPException(status_code=404, detail=str(fehler))
    except posconnector.SendenNichtMoeglich as fehler:
        raise HTTPException(status_code=409, detail=str(fehler))


@router.get("/senden/{auftrag_id}", response_model=PosSendeStand, dependencies=KASSIEREN)
def sende_stand(auftrag_id: str):
    auftrag = posconnector_auftraege.hole(auftrag_id)
    if auftrag is None:
        raise HTTPException(status_code=404, detail="Der gesendete Vorgang ist nicht mehr bekannt. "
                                                    "Bitte an der Fremdkasse prüfen, was eingegeben wurde.")
    return _sende_stand(auftrag)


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
    abgleich = registrierung.bei_meldung(db, meldung, request.headers.get(registrierung.TOKEN_KOPF), quelle)
    return PosMeldenAntwort(status="ok", datenbank=True, update=True if update else None,
                            registriert=abgleich.registriert, registrierung=abgleich.token,
                            rueckmeldung=abgleich.rueckmeldung, ohne_handscanner=abgleich.ohne_handscanner)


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
    dem Eingeben in der Fremdkasse mit dem Vorgang passiert bzw. ob er ohne Handscanner betrieben wird. Das gilt sofort, der Leser zeigt es nach seiner nächsten Meldung.
    """
    try:
        return registrierung.aendern(db, registrierung_id, daten.aktiv, daten.rueckmeldung, daten.ohne_handscanner)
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
