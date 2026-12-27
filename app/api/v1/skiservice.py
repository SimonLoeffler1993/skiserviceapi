from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from app.core.zugriff import pruefe_recht, recht
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from typing import Literal, Optional

from app.db.deps import get_db
from app.crud import skiservice as crud_skiservice
from app.crud import skiservicepreis as crud_skiservicepreis

from app.schemas.skiservice import AuftragMitMail, AuftragSchema, BindungFertigAntwort, AuftragSkiFertigSchema, AuftragCreateSchema, SkiBindungFertigSchema, AuftragUpdateSchema, AuftragAbgeholtSetzen, SkiCreateSchema, SkiUpdateSchema
from app.schemas.scanner import ScannerRead, TriggerStatus, ScannerWebSocketMessage
from app.schemas.mailstatus import MailStatus
from app.schemas.skiservicepreise import SkiServicePreiseBase, SkiServicePreiseSchema, SkiServicePreisUpdate, SkiServicePreisArchivieren, SkiServicePreisVerwendung

from app.utils.skiscannerguimanager import scanner_gui_manager as scanner_manager
from app.utils.mail import sendeFertigMail, skizusammenfassen

from app.services import skiserviceauftrag
from app.services.bezahlstatus import FremdkasseMitQuittung, auftrag_bezahlt_setzen
from app.schemas.quittung import BezahltSetzen
from app.schemas.antwort import Erfolg

router = APIRouter(
    prefix="/skiservice",
    tags=["Skiservice"],
    responses={404: {"beschreibung": "Aufruf kann nicht gefunden wernde!"}},
)

@router.get("/", response_model=list[AuftragSchema])
def skiauftragListe(
    saisonID: Optional[int] = Query(default=None, description="ID der Saison für die Filterung der Service-Einträge, keine ist die aktelle Saison"),
    limit: int = Query(default=15, le=100), 
    last_id: Optional[int] = Query(default=None, description="ID des letzten Eintrags der vorherigen Seite für die Pagination"),
    alle: bool = Query(default=False, description="Alle Einträge ohne Pagination zurückgeben"),
    sortierung: Literal["neueste", "aelteste"] = Query(default="neueste", description="Zuletzt oder zuerst erfasste oben"),
    suche: Optional[str] = Query(default=None, max_length=100, description="Teil von Vor- und/oder Nachname des Kunden"),
    status: Optional[Literal["bearbeitung", "fertig", "abgeholt"]] = Query(default=None, description="Nur Aufträge mit diesem Status"),
    bezahlt: Optional[Literal["ja", "nein", "fremdkasse"]] = Query(default=None, description="Nur bezahlte, offene bzw. über eine Fremdkasse bezahlte Aufträge"),
    benachrichtigt: Optional[Literal["ja", "nein"]] = Query(default=None, description="Nur benachrichtigte bzw. nicht benachrichtigte Aufträge"),
    erledigte: bool = Query(default=True, description="false blendet erledigte Aufträge aus (abgeholt und bezahlt)"),
    db: Session = Depends(get_db)
):
    """
    Listet alle Skiservice auf
    """
    return crud_skiservice.get_skiservice_liste(db, limit, last_id, saisonID, alle, sortierung, suche, status, bezahlt, benachrichtigt, erledigte)

@router.get("/auftrag/{skiservice_auftrag_id}", response_model=AuftragSchema)
def get_auftrag(skiservice_auftrag_id: int, db: Session = Depends(get_db)):
    """
    Gibt die Details eines Skiservice-Auftrags zurück.
    """
    auftrag = crud_skiservice.getSkiserviceAuftrag(db, skiservice_auftrag_id)
    if not auftrag:
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")
    return auftrag


def _fertig_mail(db: Session, auftragSchema: AuftragSchema) -> tuple[MailStatus, str]:
    """
    Sendet die Fertig-Mail, wenn der Kunde noch nicht benachrichtigt wurde.
    Gibt den Mail-Status für den Hinweis auf der Scanner-Seite und einen Text für die Meldung zurück.
    """
    if (auftragSchema.benachrichtigt or "").lower() != "nein":
        return None, " Kunde wurde bereits benachrichtigt."
    if not auftragSchema.kunde or not auftragSchema.kunde.Email:
        # Ohne Adresse ist nichts fehlgeschlagen, dafür hat das Center einen eigenen Hinweis
        return None, ""
    # Vor dem Senden vormerken: stellen zwei Tablets gleichzeitig fertig, geht nur eine Mail raus
    if not crud_skiservice.reserviere_benachrichtigung(db, auftragSchema.id):
        return None, " Kunde wurde bereits benachrichtigt."
    if sendeFertigMail(auftragSchema):
        return "gesendet", " und Kunde benachrichtigt."
    crud_skiservice.setzeBenachrichtigt(db, auftragSchema.id, benachrichtigt=False)
    return "fehlgeschlagen", " E-Mail an den Kunden konnte nicht gesendet werden."


def _skifertig(db: Session, daten: AuftragSkiFertigSchema) -> tuple[AuftragSchema, MailStatus, str]:
    """Datenbank und Mail zu /skifertig, läuft im Threadpool."""
    auftrag, alleSkiFertig = crud_skiservice.setzeSkiFertig(db, daten.id, daten.ski_ids)

    # Wen kein Auftrag gefunden wurde, wird eine 404-Fehlermeldung zurückgegeben
    if not auftrag:
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")

    nachricht = "Ski fertig bearbeitet: Ski IDs {}".format(daten.ski_ids)
    auftragSchema = AuftragSchema.model_validate(auftrag)
    # Ergebnis der Fertig-Mail, für den Hinweis auf der Scanner-Seite
    mail: MailStatus = None

    if alleSkiFertig:
        nachricht = " Alle Ski sind fertig bearbeitet."
        if not daten.mail:
            nachricht = " Alle Ski sind fertig bearbeitet (ohne Mail)."
        elif not crud_skiservice.fertig_mail_faellig(auftrag):
            # Einstellung "Service + Bindung": die Mail geht erst nach der letzten Bindungsprüfung raus
            nachricht += " Fertig-Mail folgt nach der Bindungsprüfung."
        else:
            mail, text = _fertig_mail(db, auftragSchema)
            nachricht += text
    return auftragSchema, mail, nachricht


@router.post("/skifertig", response_model=AuftragMitMail, dependencies=[Depends(recht("skiservice.status"))])
async def skifertig(AuftragSkiFertig: AuftragSkiFertigSchema, db: Session = Depends(get_db)):
    """
    Endpoint, der aufgerufen wird, wenn ein Ski fertig bearbeitet ist.
    """
    # async wegen des Broadcasts: alles mit Datenbank muss in den Threadpool, sonst blockiert es die ganze API
    auftragSchema, mail, nachricht = await run_in_threadpool(_skifertig, db, AuftragSkiFertig)

    await scanner_manager.sende_data_broadcast(ScannerWebSocketMessage(
        message=nachricht,
        success=True,
        scannername=None,
        ski_id=None,
        service_id=AuftragSkiFertig.id,
        data=auftragSchema,
        mail=mail,
    ))

    # Auftrag, ergänzt um das Ergebnis der Mail
    return AuftragMitMail(**dict(auftragSchema), mail=mail)


def _bindungfertig(db: Session, ski_ids: list[int]) -> list[tuple[int, MailStatus, str]]:
    """Datenbank und Mails zu /bindungfertig, läuft im Threadpool. Je Auftrag ID, Mail-Status und Meldung."""
    ergebnis = []
    for auftrag_id in crud_skiservice.setzeBindungGeprueft(db, ski_ids):
        nachricht = "Bindung geprüft"
        mail: MailStatus = None
        auftrag = crud_skiservice.getSkiserviceAuftrag(db, auftrag_id)
        # Bei Einstellung "Service + Bindung" geht die Fertig-Mail nach der letzten Bindungsprüfung raus,
        # sonst wurde sie schon beim Fertigstellen gesendet (benachrichtigt) und hier passiert nichts
        if auftrag is not None and crud_skiservice.fertig_mail_faellig(auftrag):
            mail, text = _fertig_mail(db, AuftragSchema.model_validate(auftrag))
            if mail is not None:
                nachricht += "." + text
        ergebnis.append((auftrag_id, mail, nachricht))
    return ergebnis


@router.post("/bindungfertig", response_model=BindungFertigAntwort, dependencies=[Depends(recht("skiservice.status"))])
async def bindungfertig(SkisChecked: SkiBindungFertigSchema, db: Session = Depends(get_db)):
    """
    Endpunkt der eine Bindung auf geprüft setzt
    """
    ergebnis = await run_in_threadpool(_bindungfertig, db, SkisChecked.ski_ids)

    if not ergebnis:
        raise HTTPException(status_code=404, detail="Keine Skis gefunden")

    # Wie beim Fertigstellen: Statusmeldung ohne Scannername, damit andere Tablets
    # und das Werkstatt-Dashboard gleich neu laden
    for auftrag_id, mail, nachricht in ergebnis:
        await scanner_manager.sende_data_broadcast(ScannerWebSocketMessage(
            message=nachricht,
            success=True,
            service_id=auftrag_id,
            mail=mail,
        ))

    # Ergebnis der Fertig-Mail, für den Hinweis auf der Scanner-Seite (bei mehreren Aufträgen das erste)
    return BindungFertigAntwort(mail=next((mail for _, mail, _ in ergebnis if mail), None))

@router.get("/preise", response_model=list[SkiServicePreiseSchema])
def get_preise(db: Session = Depends(get_db)):
    preise = crud_skiservicepreis.get_ski_service_preise(db)
    return preise

@router.post("/preise", response_model=SkiServicePreiseSchema, dependencies=[Depends(recht("preise.verwalten"))])
def create_preis(preis: SkiServicePreiseBase, db: Session = Depends(get_db)):
    try:
        return crud_skiservicepreis.create_ski_service_preis(db, preis)
    except crud_skiservicepreis.KeinServiceKonflikt as e:
        raise HTTPException(status_code=422, detail=str(e))
    except crud_skiservicepreis.KeinServiceVergeben as e:
        raise HTTPException(status_code=409, detail=str(e))

@router.patch("/preise/{preis_id}", response_model=SkiServicePreiseSchema, dependencies=[Depends(recht("preise.verwalten"))])
def aendere_preis(preis_id: int, daten: SkiServicePreisUpdate, db: Session = Depends(get_db)):
    """
    Ändert Name und/oder Preis eines Service. Bestehende Aufträge behalten Name und Preis.
    """
    try:
        preis = crud_skiservicepreis.aendere_ski_service_preis(db, preis_id, daten)
    except crud_skiservicepreis.KeinServiceKonflikt as e:
        raise HTTPException(status_code=422, detail=str(e))
    except crud_skiservicepreis.KeinServiceVergeben as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not preis:
        raise HTTPException(status_code=404, detail="Service nicht gefunden")
    return preis

@router.get("/preise/{preis_id}/verwendung", response_model=SkiServicePreisVerwendung)
def preis_verwendung(preis_id: int, db: Session = Depends(get_db)):
    """
    Wie viele Ski den Service verknüpfen. Nur ein unbenutzter Service kann gelöscht werden.
    """
    if not crud_skiservicepreis.hole_ski_service_preis(db, preis_id):
        raise HTTPException(status_code=404, detail="Service nicht gefunden")
    return crud_skiservicepreis.verwendung(db, preis_id)

@router.patch("/preise/{preis_id}/archiviert", response_model=SkiServicePreiseSchema, dependencies=[Depends(recht("preise.verwalten"))])
def archiviere_preis(preis_id: int, daten: SkiServicePreisArchivieren, db: Session = Depends(get_db)):
    """
    Archiviert einen Service oder stellt ihn wieder her. Archiviert ist er nicht mehr wählbar,
    bestehende Ski bleiben mit ihm verknüpft.
    """
    ergebnis = crud_skiservicepreis.setze_archiviert(db, preis_id, daten.Archiviert)
    if ergebnis == "nicht_gefunden":
        raise HTTPException(status_code=404, detail="Service nicht gefunden")
    if ergebnis == "bindung":
        raise HTTPException(status_code=409, detail="Der Bindungsservice kann nicht archiviert werden. Erst einen anderen Service als Bindungsservice festlegen.")
    if ergebnis == "kein_service":
        raise HTTPException(status_code=409, detail="„Kein Service“ hat schon eine andere aktive Leistung. Dort erst den Haken entfernen.")
    return ergebnis

@router.delete("/preise/{preis_id}", response_model=Erfolg, dependencies=[Depends(recht("preise.verwalten"))])
def loesche_preis(preis_id: int, db: Session = Depends(get_db)):
    """
    Löscht einen Service endgültig. Geht nur, wenn kein Ski ihn verknüpft, sonst archivieren.
    Der aktuelle Bindungsservice kann nicht gelöscht werden.
    """
    fehler = crud_skiservicepreis.loesche_ski_service_preis(db, preis_id)
    if fehler == "nicht_gefunden":
        raise HTTPException(status_code=404, detail="Service nicht gefunden")
    if fehler == "bindung":
        raise HTTPException(status_code=409, detail="Der Bindungsservice kann nicht gelöscht werden. Erst einen anderen Service als Bindungsservice festlegen.")
    if fehler == "verwendet":
        benutzt = crud_skiservicepreis.verwendung(db, preis_id)
        anzahl = benutzt.Skis + benutzt.Bindungen
        raise HTTPException(status_code=409, detail=f"Der Service ist mit {anzahl} {'Ski' if anzahl == 1 else 'Skis'} verknüpft und kann nicht gelöscht werden. Bitte archivieren.")
    return Erfolg(success=True)

@router.post("/neu", response_model=AuftragSchema, dependencies=[Depends(recht("skiservice.anlegen"))])
def erstelle_auftrag(auftrag: AuftragCreateSchema, hintergrundProzess: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Erstellt einen neuen Skiservice-Auftrag.
    """
    try:
        new_auftrag = crud_skiservice.createSkiserviceAuftrag(db, auftrag)
    except crud_skiservice.LeistungUngueltig as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not new_auftrag:
        raise HTTPException(status_code=400, detail="Auftrag konnte nicht angelegt werden.")

    # SQLAlchemy zu Pydantic
    skiauftrag = AuftragSchema.model_validate(new_auftrag)

    # Drucken im Hintergrund
    hintergrundProzess.add_task(skiserviceauftrag.skiServiceEttiketDrucken, skiauftrag)

    return skiauftrag

@router.post("/bindungsservice", response_model=SkiServicePreiseSchema, dependencies=[Depends(recht("preise.verwalten"))])
def set_bindungsservice(bindungsserviceid: int, db: Session = Depends(get_db)):
    """
    Setzt den Bindungsservice für einen Skiservice-Auftrag.
    """
    try:
        updated_preis = crud_skiservicepreis.setze_bindungsservice(db, bindungsserviceid)
    except crud_skiservicepreis.LeistungArchiviert as e:
        raise HTTPException(status_code=409, detail=str(e))
    except crud_skiservicepreis.KeinServiceKonflikt as e:
        raise HTTPException(status_code=422, detail=str(e))
    except crud_skiservicepreis.KeinServiceVergeben as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not updated_preis:
        raise HTTPException(status_code=404, detail="Bindungsservice nicht gefunden")
    return updated_preis

# --- Bearbeiten / Löschen ---

def _auftrag_oder_404(auftrag):
    if auftrag is None:
        raise HTTPException(status_code=404, detail="Auftrag oder Ski nicht gefunden")
    return auftrag


@router.patch("/auftrag/{skiservice_auftrag_id}", response_model=AuftragSchema)
def aendere_auftrag(skiservice_auftrag_id: int, daten: AuftragUpdateSchema, db: Session = Depends(get_db)):
    """
    Ändert Kunde, Abholdatum oder den Benachrichtigt-Status eines Auftrags
    (z.B. wenn der Kunde angerufen statt per Mail informiert wurde).
    """
    return _auftrag_oder_404(crud_skiservice.aendereAuftrag(db, skiservice_auftrag_id, daten))


@router.patch("/auftrag/{skiservice_auftrag_id}/bezahlt", response_model=AuftragSchema)
def setze_auftrag_bezahlt(skiservice_auftrag_id: int, daten: BezahltSetzen, db: Session = Depends(get_db)):
    """
    Setzt den Auftrag von Hand auf bezahlt oder nicht bezahlt.
    Mit mit_quittung werden die Quittung und alle Positionen darauf ebenfalls geändert.
    Mit fremdkasse (nur ohne Quittung) gilt er als in einer Fremdkasse bezahlt.
    Mit quittung_entfernen wird bei "nicht bezahlt" nur dieser Auftrag von der Quittung genommen.
    """
    if daten.quittung_entfernen:
        pruefe_recht("quittungen.verwalten")
    try:
        ergebnis = auftrag_bezahlt_setzen(db, skiservice_auftrag_id, daten.bezahlt, daten.mit_quittung, daten.quittung_entfernen,
                                daten.fremdkasse)
    except FremdkasseMitQuittung as fehler:
        raise HTTPException(status_code=422, detail=str(fehler))
    if ergebnis is None:
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")
    return crud_skiservice.getSkiserviceAuftrag(db, skiservice_auftrag_id)

@router.patch("/auftrag/{skiservice_auftrag_id}/abgeholt", response_model=AuftragSchema, dependencies=[Depends(recht("skiservice.status"))])
def setze_auftrag_abgeholt(skiservice_auftrag_id: int, daten: AuftragAbgeholtSetzen, db: Session = Depends(get_db)):
    """
    Setzt den Auftrag auf abgeholt (mit Datum) oder nimmt die Abholung zurück, auch bei bezahlten Aufträgen.
    """
    return _auftrag_oder_404(crud_skiservice.setzeAbgeholt(db, skiservice_auftrag_id, daten.abgeholt))


@router.post("/auftrag/{skiservice_auftrag_id}/benachrichtigen", response_model=AuftragSchema, dependencies=[Depends(recht("skiservice.status"))])
def benachrichtige_kunde(skiservice_auftrag_id: int, db: Session = Depends(get_db)):
    """
    Versendet die Fertig-Mail von Hand (auch erneut) und setzt den Auftrag auf benachrichtigt.
    """
    auftrag = _auftrag_oder_404(crud_skiservice.getSkiserviceAuftrag(db, skiservice_auftrag_id))
    if not auftrag.kunde or not auftrag.kunde.Email:
        raise HTTPException(status_code=400, detail="Beim Kunden ist keine E-Mail Adresse hinterlegt.")
    if not sendeFertigMail(AuftragSchema.model_validate(auftrag)):
        raise HTTPException(status_code=502, detail="Die E-Mail konnte nicht versendet werden.")
    crud_skiservice.setzeBenachrichtigt(db, skiservice_auftrag_id, benachrichtigt=True)
    return crud_skiservice.getSkiserviceAuftrag(db, skiservice_auftrag_id)


@router.delete("/auftrag/{skiservice_auftrag_id}", response_model=Erfolg, dependencies=[Depends(recht("skiservice.loeschen"))])
def loesche_auftrag(skiservice_auftrag_id: int, db: Session = Depends(get_db)):
    """
    Löscht einen Auftrag mit allen Ski. Bezahlte Aufträge können nicht gelöscht werden.
    """
    try:
        if not crud_skiservice.loescheAuftrag(db, skiservice_auftrag_id):
            raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")
    except crud_skiservice.AuftragGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Erfolg()


@router.post("/auftrag/{skiservice_auftrag_id}/ski", response_model=AuftragSchema)
def fuege_ski_hinzu(skiservice_auftrag_id: int, ski: SkiCreateSchema, db: Session = Depends(get_db)):
    try:
        return _auftrag_oder_404(crud_skiservice.fuegeSkiHinzu(db, skiservice_auftrag_id, ski))
    except crud_skiservice.AuftragGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
    except crud_skiservice.LeistungUngueltig as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.patch("/auftrag/{skiservice_auftrag_id}/ski/{ski_id}", response_model=AuftragSchema)
def aendere_ski(skiservice_auftrag_id: int, ski_id: int, daten: SkiUpdateSchema, db: Session = Depends(get_db)):
    """
    Ändert Service, Preis, Kommentar, Bindung oder den Fertig-Status eines Ski.
    Bei bezahlten Aufträgen können nur Kommentar und Status geändert werden.
    """
    try:
        return _auftrag_oder_404(crud_skiservice.aendereSki(db, skiservice_auftrag_id, ski_id, daten))
    except crud_skiservice.AuftragGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
    except crud_skiservice.LeistungUngueltig as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/auftrag/{skiservice_auftrag_id}/ski/{ski_id}", response_model=AuftragSchema)
def entferne_ski(skiservice_auftrag_id: int, ski_id: int, db: Session = Depends(get_db)):
    try:
        return _auftrag_oder_404(crud_skiservice.entferneSki(db, skiservice_auftrag_id, ski_id))
    except crud_skiservice.AuftragGesperrt as e:
        raise HTTPException(status_code=409, detail=str(e))
