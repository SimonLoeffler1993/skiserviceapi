from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from app.core.zugriff import pruefe_recht, recht
from sqlalchemy.orm import Session
from typing import Literal, Optional
from datetime import date

from app.db.deps import get_db
from app.crud import saisonverleih as crud_saisonverleih
from app.schemas.saisonverleih import VerleihBelegung, SaisonVerleihPreisBase, SaisonVerleihPreisRead, SaisonVerleihPreisUpdate, SaisonVerleihPreiseListe, SaisonVerleihRead, SaisonVerleihMitMail, SaisonVerleihCreate, VerleihAnlegenErgebnis, SaisonVerleihUpdate, SaisonVerleihMaterialBase, SaisonVerleihMaterialUpdate, VerleihStatusAenderung, BindungGeprueftAnfrage, VerleihBenachrichtigtAenderung, VerleihBenachrichtigenAnfrage
from app.utils import skipdf
from app.utils.mail import sendeVerleihMail
from app.services.bezahlstatus import FremdkasseMitQuittung, verleih_bezahlt_setzen
from app.services.verleih_benachrichtigung import abhol_mail_mit_status, abhol_mail_nach_wechsel as _abhol_mail_nach_wechsel, status_vor_aenderung as _status
from app.schemas.quittung import BezahltSetzen
from app.schemas.scanner import ScannerWebSocketMessage
from app.utils.skiscannerguimanager import scanner_gui_manager
from app.schemas.antwort import Erfolg, Meldung

router = APIRouter(
    prefix="/saisonverleih",
    tags=["saisonverleih"],
    responses={404: {"description": "Not found"}},
)

@router.get("/preise", response_model=SaisonVerleihPreiseListe)
async def get_saisonverleihpreise(db: Session = Depends(get_db)):
    """
    Zeigt alle Saisonverleihpreise an inklusieve der Gültigkeit und Historische.
    """
    preise = crud_saisonverleih.get_saisonverleihpreise(db)
    return SaisonVerleihPreiseListe(preise=preise)

@router.post("/preise", response_model=SaisonVerleihPreisRead, dependencies=[Depends(recht("preise.verwalten"))])
async def erstelle_saisonverleihpreis(preis: SaisonVerleihPreisBase, db: Session = Depends(get_db)):
    """
    Erstellt einen neuen Saisonverleihpreis.
    """
    ergebnis = crud_saisonverleih.create_saisonverleihpreis(db, preis)
    return ergebnis

@router.patch("/preise/{preis_id}", response_model=SaisonVerleihPreisRead, dependencies=[Depends(recht("preise.verwalten"))])
async def aendere_saisonverleihpreis(preis_id: int, daten: SaisonVerleihPreisUpdate, db: Session = Depends(get_db)):
    """
    Ändert die Artikelnummer der Fremdkasse (POS-Connector). Bezeichnung und Preis bleiben,
    weil bestehende Verleihe auf den Preis verweisen.
    """
    preis = crud_saisonverleih.aendere_saisonverleihpreis(db, preis_id, daten)
    if preis is None:
        raise HTTPException(status_code=404, detail="Preis nicht gefunden")
    return preis

@router.post("/neu", response_model=VerleihAnlegenErgebnis, dependencies=[Depends(recht("verleih.anlegen"))])
async def erstelle_saisonverleih(saisonverleih: SaisonVerleihCreate, db: Session = Depends(get_db)):
    """
    Erstellt einen neuen Saisonverleih.
    """

    return crud_saisonverleih.create_saisonverleih(db, saisonverleih)

# TODO Route für alle Daten aufeinmal abrufen
@router.get("/", response_model=list[SaisonVerleihRead])
async def list_saisonverleih(
        saisonID: Optional[int] = Query(default=None, description="ID der Saison für die Filterung der Verleih-Einträge, keine ist die aktelle Saison"),
        limit: int = Query(default=15, le=100), 
        last_id: Optional[int] = Query(default=None, description="ID des letzten Eintrags der vorherigen Seite für die Pagination"),
        alle: bool = Query(default=False, description="Alle Einträge ohne Pagination zurückgeben"),
        art: Optional[Literal["saison", "tag"]] = Query(default=None, description="Nur Saison- oder Tagesverleih"),
        sortierung: Literal["neueste", "aelteste"] = Query(default="aelteste", description="Zuletzt oder zuerst erfasste oben"),
        suche: Optional[str] = Query(default=None, max_length=100, description="Teil von Vor- und/oder Nachname des Kunden"),
        status: Optional[Literal["vorbereitung", "vorbereitet", "unterwegs", "zurueck"]] = Query(default=None, description="Nur Verleihe mit diesem Status"),
        bezahlt: Optional[Literal["ja", "nein", "fremdkasse"]] = Query(default=None, description="Nur bezahlte, offene bzw. über eine Fremdkasse bezahlte Verleihe"),
        benachrichtigt: Optional[Literal["nein", "abholung", "rueckgabe"]] = Query(default=None, description="Nur Verleihe mit dieser Benachrichtigung"),
        db: Session = Depends(get_db)
    ):
    """
    Listet alle Saisonverleih-Einträge auf.
    """
    saisonverleih_liste = crud_saisonverleih.get_saisonverleih_liste(db, limit, last_id, saisonID, alle, art, sortierung, suche, status, bezahlt, benachrichtigt)
    return saisonverleih_liste

@router.get("/belegung", response_model=list[VerleihBelegung])
def get_belegung(
        von: date,
        bis: date,
        skinr: Optional[str] = Query(default=None),
        schuhnr: Optional[int] = Query(default=None),
        ausser_id: Optional[int] = Query(default=None, description="Diesen Verleih nicht berücksichtigen"),
        db: Session = Depends(get_db),
    ):
    """
    Prüft, ob Ski und/oder Schuh im Zeitraum von-bis bereits verliehen sind.
    Leere Liste = verfügbar.
    """
    if bis < von:
        raise HTTPException(status_code=400, detail="Das Enddatum darf nicht vor dem Startdatum liegen.")
    return crud_saisonverleih.finde_belegungen(db, von, bis, skinr, schuhnr, ausser_id)


@router.get("/{saisonverleih_id}" , response_model=SaisonVerleihRead)
async def get_saisonverleih(saisonverleih_id: int, db: Session = Depends(get_db)):
    """
    Holt einen Saisonverleih anhand der ID.
    """
    saisonverleih = crud_saisonverleih.get_saisonverleih(db, saisonverleih_id)
    if not saisonverleih:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    return saisonverleih

@router.get("/pdf/{saisonverleih_id}")
def get_saisonverleih_pdf(saisonverleih_id: int, db: Session = Depends(get_db)):
    """
    Generiert ein PDF für den Saisonverleih.
    Ohne async, damit FastAPI das Rendern in einem Thread ausführt und andere Anfragen nicht blockiert.
    """
    saisonverleih = crud_saisonverleih.get_saisonverleih(db, saisonverleih_id)
    if not saisonverleih:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    
    pdf_bytes = skipdf.generate_Saisonbericht(saisonverleih)

    return Response(content=pdf_bytes, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename=saisonverleih_{saisonverleih_id}.pdf"
    })

@router.post("/zurueckgeben/{saisonverleih_id}", response_model=Meldung, dependencies=[Depends(recht("verleih.status"))])
async def saisonverleih_zurueckgeben(saisonverleih_id: int, db: Session = Depends(get_db), zurueck: bool = True):
    """
    Markiert einen Saisonverleih als zurückgegeben.
    """
    result = crud_saisonverleih.set_Saisonverleih_Zurueck(db, saisonverleih_id, zurueck)
    if not result:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    return Meldung(success=True, message=f"Saisonverleih {saisonverleih_id} wurde als zurückgegeben markiert")

@router.patch("/{saisonverleih_id}/status", response_model=SaisonVerleihRead, dependencies=[Depends(recht("verleih.status"))])
def setze_verleih_status(saisonverleih_id: int, daten: VerleihStatusAenderung, db: Session = Depends(get_db)):
    """
    Setzt den Status: vorbereitung -> vorbereitet -> unterwegs (abgeholt) -> zurueck. Auch rückwärts zum Korrigieren.
    """
    status_vorher = _status(db, saisonverleih_id)
    verleih = crud_saisonverleih.setze_status(db, saisonverleih_id, daten.Status)
    if verleih is None:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    return _abhol_mail_nach_wechsel(db, verleih, status_vorher)


@router.patch("/{saisonverleih_id}/bezahlt", response_model=SaisonVerleihRead)
def setze_verleih_bezahlt(saisonverleih_id: int, daten: BezahltSetzen, db: Session = Depends(get_db)):
    """
    Setzt den Verleih von Hand auf bezahlt oder nicht bezahlt.
    Mit mit_quittung werden die Quittung und alle Positionen darauf ebenfalls geändert.
    Mit fremdkasse (nur ohne Quittung) gilt er als in einer Fremdkasse bezahlt.
    Mit quittung_entfernen wird bei "nicht bezahlt" nur dieser Verleih von der Quittung genommen.
    """
    if daten.quittung_entfernen:
        pruefe_recht("quittungen.verwalten")
    try:
        ergebnis = verleih_bezahlt_setzen(db, saisonverleih_id, daten.bezahlt, daten.mit_quittung, daten.quittung_entfernen,
                                daten.fremdkasse)
    except FremdkasseMitQuittung as fehler:
        raise HTTPException(status_code=422, detail=str(fehler))
    if ergebnis is None:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    return crud_saisonverleih.get_saisonverleih(db, saisonverleih_id)

@router.post("/{saisonverleih_id}/benachrichtigen", response_model=SaisonVerleihRead, dependencies=[Depends(recht("verleih.status"))])
def benachrichtige_kunde(saisonverleih_id: int, anfrage: VerleihBenachrichtigenAnfrage, db: Session = Depends(get_db)):
    """
    Versendet die Abhol- bzw. Rückgabe-Mail (auch erneut) und setzt danach die Benachrichtigung.
    """
    verleih = crud_saisonverleih.get_saisonverleih(db, saisonverleih_id)
    if verleih is None:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    if not verleih.Kunde or not verleih.Kunde.Email:
        raise HTTPException(status_code=400, detail="Beim Kunden ist keine E-Mail Adresse hinterlegt.")
    if not sendeVerleihMail(SaisonVerleihRead.model_validate(verleih), anfrage.art):
        raise HTTPException(status_code=502, detail="Die E-Mail konnte nicht versendet werden.")
    return crud_saisonverleih.setze_benachrichtigt(db, saisonverleih_id, anfrage.art)


@router.patch("/{saisonverleih_id}/benachrichtigt", response_model=SaisonVerleihRead, dependencies=[Depends(recht("verleih.status"))])
def setze_benachrichtigt(saisonverleih_id: int, daten: VerleihBenachrichtigtAenderung, db: Session = Depends(get_db)):
    """
    Setzt die Benachrichtigung von Hand ohne Mail, z.B. nach einem Anruf. Jederzeit änderbar.
    """
    verleih = crud_saisonverleih.setze_benachrichtigt(db, saisonverleih_id, daten.Benachrichtigt)
    if verleih is None:
        raise HTTPException(status_code=404, detail="Saisonverleih not found")
    return verleih

# --- Bearbeiten / Löschen ---

def _verleih_oder_404(saisonverleih):
    if saisonverleih is None:
        raise HTTPException(status_code=404, detail="Verleih oder Material nicht gefunden")
    return saisonverleih


@router.patch("/{saisonverleih_id}", response_model=SaisonVerleihRead)
def aendere_saisonverleih(saisonverleih_id: int, daten: SaisonVerleihUpdate, db: Session = Depends(get_db)):
    """
    Ändert Kunde, Bemerkung, Art oder Zeitraum. Die Verleihnummer bleibt erhalten.
    Bei bezahlten Verleihen kann nur noch die Bemerkung geändert werden.
    """
    try:
        return _verleih_oder_404(crud_saisonverleih.aendere_saisonverleih(db, saisonverleih_id, daten))
    except crud_saisonverleih.VerleihGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{saisonverleih_id}", response_model=Erfolg, dependencies=[Depends(recht("verleih.loeschen"))])
def loesche_saisonverleih(saisonverleih_id: int, db: Session = Depends(get_db)):
    """
    Löscht einen Verleih mit allem Material. Bezahlte Verleihe können nicht gelöscht werden.
    """
    try:
        if not crud_saisonverleih.loesche_saisonverleih(db, saisonverleih_id):
            raise HTTPException(status_code=404, detail="Saisonverleih nicht gefunden")
    except crud_saisonverleih.VerleihGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Erfolg()


@router.post("/{saisonverleih_id}/material", response_model=SaisonVerleihRead)
def fuege_material_hinzu(saisonverleih_id: int, material: SaisonVerleihMaterialBase, db: Session = Depends(get_db)):
    try:
        status_vorher = _status(db, saisonverleih_id)
        verleih = _verleih_oder_404(crud_saisonverleih.fuege_material_hinzu(db, saisonverleih_id, material))
        return _abhol_mail_nach_wechsel(db, verleih, status_vorher)
    except crud_saisonverleih.VerleihGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.patch("/{saisonverleih_id}/material/{material_id}", response_model=SaisonVerleihRead)
def aendere_material(saisonverleih_id: int, material_id: int, daten: SaisonVerleihMaterialUpdate, db: Session = Depends(get_db)):
    try:
        status_vorher = _status(db, saisonverleih_id)
        verleih = _verleih_oder_404(crud_saisonverleih.aendere_material(db, saisonverleih_id, material_id, daten))
        return _abhol_mail_nach_wechsel(db, verleih, status_vorher)
    except crud_saisonverleih.VerleihGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/{saisonverleih_id}/bindung-geprueft", response_model=SaisonVerleihMitMail, dependencies=[Depends(recht("verleih.status"))])
def bindung_geprueft(saisonverleih_id: int, anfrage: BindungGeprueftAnfrage, hintergrund: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Markiert die Bindungen der Materialzeilen als geprüft (ohne material_ids alle).
    Sind danach alle geprüft, wechselt ein Verleih in Vorbereitung auf "vorbereitet" und der Kunde bekommt die Abhol-Mail.
    mail meldet, ob sie versendet wurde.
    """
    status_vorher = _status(db, saisonverleih_id)
    verleih = _verleih_oder_404(crud_saisonverleih.pruefe_bindungen(db, saisonverleih_id, anfrage.material_ids))
    verleih, mail = abhol_mail_mit_status(db, verleih, status_vorher)
    antwort = SaisonVerleihMitMail.model_validate(verleih)
    antwort.mail = mail
    # Statusmeldung ohne Scannername, damit andere Tablets und das Werkstatt-Dashboard gleich neu laden
    hintergrund.add_task(scanner_gui_manager.sende_data_broadcast, ScannerWebSocketMessage(
        message="Bindung geprüft",
        success=True,
        art="verleih",
        verleih_id=saisonverleih_id,
    ))
    return antwort


@router.delete("/{saisonverleih_id}/material/{material_id}", response_model=SaisonVerleihRead)
def entferne_material(saisonverleih_id: int, material_id: int, db: Session = Depends(get_db)):
    try:
        status_vorher = _status(db, saisonverleih_id)
        verleih = _verleih_oder_404(crud_saisonverleih.entferne_material(db, saisonverleih_id, material_id))
        return _abhol_mail_nach_wechsel(db, verleih, status_vorher)
    except crud_saisonverleih.VerleihGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
