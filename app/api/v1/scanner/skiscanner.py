from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from app.core.zugriff import (ANONYM, Zugriff, angemeldet, anmeldung_erzwungen, darf_anonym_lesen, geraet_oder_angemeldet,
                              recht, zugriff_aus_ticket)
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.v1.health import health_antwort
from app.schemas.antwort import Erfolg
from app.schemas.health import HealthAntwort, MeldenAntwort
from app.schemas.scanner import ScanAntwort, ScannerGeraet, ScannerMeldung, ScannerRead
from app.services.scanner import scan_auswerten
from app.utils.scannerregister import NochVerbunden, ScannerUnbekannt, UpdateNichtMoeglich, scanner_register
from app.utils.skiscannerguimanager import scanner_gui_manager as scanner_manager
from app.db.deps import get_db

router = APIRouter(
    prefix="/scanner/skiscanner",
    tags=["Scanner"],
    responses={404: {"description": "Not found"}},
)

@router.post("/scan", response_model=ScanAntwort)
async def scan(scanner_data: ScannerRead, db: Session = Depends(get_db),
               zugriff: Zugriff = Depends(geraet_oder_angemeldet("scanner"))):
    """
    Wertet einen Scan vom Skiscanner aus, je nach Modus (trigger):
    1 = Fertigstellen (nur Service-Etiketten), 2 = Bindung geprüft (Service- und Verleih-Etiketten).
    """
    scanner_register.melden(ScannerMeldung(name=scanner_data.name, modus=scanner_data.trigger),
                            schluessel=zugriff.schluessel.name if zugriff.schluessel else None)
    # async wegen des Broadcasts: alles mit Datenbank muss in den Threadpool, sonst blockiert es die ganze API
    antwort, meldung = await run_in_threadpool(scan_auswerten, db, scanner_data)
    if meldung is not None:
        await scanner_manager.sende_data_broadcast(meldung)
    return antwort


@router.post("/melden", response_model=MeldenAntwort, response_model_exclude_none=True, responses={503: {"model": HealthAntwort}})
def melden(meldung: ScannerMeldung, db: Session = Depends(get_db),
           zugriff: Zugriff = Depends(geraet_oder_angemeldet("scanner"))):
    """
    Health-Check des Scanners (alle 30 s): trägt ihn als verbunden ein und prüft wie /health die Datenbank.
    Bei nicht erreichbarer Datenbank 503.
    Wurde im Center ein Firmware-Update angestoßen, steht einmalig "update": true in der Antwort:
    der Scanner prüft dann selbst auf eine neue Firmware und installiert sie.
    """
    antwort = health_antwort(db)
    # Bei einem Datenbankfehler (503) bleibt die Anforderung für die nächste Meldung stehen
    datenbank_ok = isinstance(antwort, HealthAntwort)
    update = scanner_register.melden(meldung, health_check=datenbank_ok,
                                     schluessel=zugriff.schluessel.name if zugriff.schluessel else None)
    if not datenbank_ok:
        return antwort
    return MeldenAntwort(**dict(antwort), update=True if update else None)


@router.get("/geraete", response_model=list[ScannerGeraet], dependencies=[Depends(angemeldet)])
def geraete():
    """Alle Scanner, die sich in den letzten 24 h gemeldet haben, mit verbunden = Meldung in den letzten 75 s."""
    return scanner_register.liste()


@router.post("/geraete/{name}/update", response_model=ScannerGeraet, dependencies=[Depends(recht("geraete.verwalten"))])
def update_anstossen(name: str):
    """
    Stößt das Firmware-Update eines Scanners an. Er erfährt es bei seiner nächsten Meldung (spätestens nach 30 s).
    """
    try:
        return scanner_register.update_anfordern(name)
    except ScannerUnbekannt:
        raise HTTPException(status_code=404, detail="Scanner nicht gefunden.")
    except UpdateNichtMoeglich as fehler:
        raise HTTPException(status_code=409, detail=str(fehler))


# :path, weil der frei gewählte Name "/" enthalten kann
@router.delete("/geraete/{name:path}", response_model=Erfolg, dependencies=[Depends(recht("geraete.verwalten"))])
def geraet_loeschen(name: str):
    """Löscht einen getrennten Scanner aus der Liste, 409 solange er verbunden ist. Meldet er sich wieder, erscheint er neu."""
    try:
        scanner_register.entfernen(name)
    except ScannerUnbekannt:
        raise HTTPException(status_code=404, detail="Scanner nicht gefunden.")
    except NochVerbunden as fehler:
        raise HTTPException(status_code=409, detail=str(fehler))
    return Erfolg(success=True)


@router.websocket("/data")
async def websocket_endpoint(websocket: WebSocket):
    # Kein Header möglich: angemeldet über ?ticket= (POST /auth/ticket), ohne Ticket nur im Übergang
    ticket = websocket.query_params.get("ticket")
    try:
        zugriff = zugriff_aus_ticket(ticket, websocket.url.path) if ticket else ANONYM
    except HTTPException:
        zugriff = None
    erlaubt = zugriff is not None and (
        zugriff.benutzer is not None
        # Ohne Anmeldung: Übergang (auch Gerät ohne Bediener) bzw. Gruppe "Ohne Anmeldung" mit "Alles ansehen"
        or ((zugriff.geraet is None or not anmeldung_erzwungen()) and zugriff.schluessel is None and darf_anonym_lesen())
    )
    if not erlaubt:
        # Erst annehmen, dann schließen: so sieht der Browser den Code 4401 und holt ein neues Ticket
        await websocket.accept()
        await websocket.close(code=4401)
        return
    await scanner_manager.verbinden(websocket)
    try:
        while True:
            # Warte auf eine Nachricht von der GUI
            data = await websocket.receive_text()
            await scanner_manager.sende_nachricht_broadcast("Nachricht von GUI:")
            print(f"Nachricht von GUI erhalten: {data}")
    except WebSocketDisconnect:
        await scanner_manager.trennen(websocket)
    except Exception as e:
        print(f"WebSocket error: {e}")
        await scanner_manager.trennen(websocket)