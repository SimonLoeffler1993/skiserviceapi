"""
Auswertung der Scans vom Hardware-Skiscanner.
Die Art des Etiketts steht im Code (URL im QR-Code oder Kurzcode im Barcode), siehe services/etikettcode.py.
"""
import logging
from typing import Literal

from sqlalchemy.orm import Session

from app.crud import saisonverleih as crud_saisonverleih
from app.crud import skiservice as crud_skiservice
from app.models.skiservice import Ski
from app.schemas.scanner import ScanAntwort, ScannerRead, ScannerWebSocketMessage, TriggerStatus
from app.schemas.skiservice import AuftragSchema
from app.services import einstellungen
from app.services.etikettcode import Etikett, etikett_lesen

logger = logging.getLogger(__name__)

# Antwort an den Scanner und die Meldung an das Center (None = nichts senden)
Ergebnis = tuple[ScanAntwort, ScannerWebSocketMessage | None]


def _countdown(aktion: Literal["fertig", "bindung"]) -> int:
    """Sekunden bis zum Speichern im Center, aus den Einstellungen."""
    wert = einstellungen.hole(f"SCANNER_COUNTDOWN_{aktion.upper()}")
    return max(0, min(int(wert), einstellungen.SCANNER_COUNTDOWN_MAX))


def _antwort(success: bool, message: str, art=None) -> ScanAntwort:
    (logger.info if success else logger.warning)("Scan: %s", message)
    return ScanAntwort(success=success, message=message, art=art)


def _fertigstellen(db: Session, scan: ScannerRead, etikett: Etikett) -> Ergebnis:
    if etikett.art != "service":
        return _antwort(False, "Kein Service-Etikett", etikett.art), None
    auftrag = crud_skiservice.getSkiserviceAuftrag(db, etikett.id)
    if auftrag is None:
        return _antwort(False, f"Auftrag {etikett.id} nicht gefunden", "service"), None
    # Mit Scannername: das Center wählt den Ski aus und stellt ihn nach dem Countdown fertig
    meldung = ScannerWebSocketMessage(
        message="Scan abgeschlossen",
        success=True,
        scannername=scan.name,
        aktion="fertig",
        countdown=_countdown("fertig"),
        ski_id=etikett.position_id,
        service_id=auftrag.id,
        data=AuftragSchema.model_validate(auftrag),
    )
    return _antwort(True, f"Auftrag {auftrag.name or auftrag.id} an das Center gesendet", "service"), meldung


def _bindung_service(db: Session, scan: ScannerRead, etikett: Etikett) -> Ergebnis:
    if etikett.position_id is None:
        return _antwort(False, "Etikett ohne Ski", "service"), None
    ski = db.get(Ski, etikett.position_id)
    if ski is None or ski.auftrag_id != etikett.id:
        return _antwort(False, f"Ski {etikett.position_id} nicht im Auftrag {etikett.id} gefunden", "service"), None
    auftrag = crud_skiservice.getSkiserviceAuftrag(db, etikett.id)
    if auftrag is None:
        return _antwort(False, f"Auftrag {etikett.id} nicht gefunden", "service"), None
    # Wie beim Fertigstellen: gespeichert wird erst im Center nach dem Countdown.
    # Bereits geprüft oder kein Bindungscheck beauftragt: das Center zeigt den Ski trotzdem,
    # mit Hinweis und ohne Countdown
    meldung = ScannerWebSocketMessage(
        message="Scan abgeschlossen",
        success=True,
        scannername=scan.name,
        aktion="bindung",
        countdown=_countdown("bindung"),
        ski_id=ski.id,
        service_id=auftrag.id,
        data=AuftragSchema.model_validate(auftrag),
    )
    if not ski.bindung_check:
        # Der Scanner meldet weiter einen Fehler (rote LED)
        return _antwort(False, "Kein Bindungscheck beauftragt", "service"), meldung
    if ski.bindung_status:
        return _antwort(True, "Bindung war bereits geprüft", "service"), meldung
    return _antwort(True, f"Bindung von Ski {ski.id} an das Center gesendet", "service"), meldung


def _bindung_verleih(db: Session, scan: ScannerRead, etikett: Etikett) -> Ergebnis:
    if etikett.position_id is None:
        return _antwort(False, "Etikett ohne Materialzeile", "verleih"), None
    verleih = crud_saisonverleih.get_saisonverleih(db, etikett.id)
    material = next((m for m in verleih.Material if m.ID == etikett.position_id), None) if verleih else None
    if material is None:
        return _antwort(False, f"Material {etikett.position_id} nicht im Verleih {etikett.id} gefunden", "verleih"), None
    kunde = verleih.Kunde
    name = ", ".join(teil for teil in (kunde.Nachname, kunde.Vorname) if teil) if kunde else ""
    # Gespeichert (und ggf. die Abhol-Mail gesendet) wird erst im Center nach dem Countdown
    meldung = ScannerWebSocketMessage(
        message="Scan abgeschlossen",
        success=True,
        scannername=scan.name,
        art="verleih",
        aktion="bindung",
        countdown=_countdown("bindung"),
        verleih_id=verleih.ID,
        material_id=material.ID,
        verleih_name=verleih.Name,
        kunde=name or None,
    )
    if material.BindungGeprueft:
        return _antwort(True, "Bindung war bereits geprüft", "verleih"), meldung
    return _antwort(True, f"Bindung von Material {material.ID} im Verleih {verleih.Name} an das Center gesendet", "verleih"), meldung


def scan_auswerten(db: Session, scan: ScannerRead) -> Ergebnis:
    """
    Fragt die Datenbank ab und läuft deshalb im Threadpool. Die Meldung an das Center sendet die Route,
    weil die WebSockets nur in der Event-Loop benutzt werden dürfen.
    """
    if scan.trigger == TriggerStatus.bearbeitung:
        # Noch ohne Funktion
        return ScanAntwort(success=True, message="Scan empfangen"), None
    etikett = etikett_lesen(scan.code)
    if etikett is None:
        return _antwort(False, f"Unbekanntes Etikett: {scan.code}"), None
    if scan.trigger == TriggerStatus.fertig:
        return _fertigstellen(db, scan, etikett)
    if etikett.art == "service":
        return _bindung_service(db, scan, etikett)
    return _bindung_verleih(db, scan, etikett)
