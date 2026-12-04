from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from app.core.zugriff import angemeldet, geraet_oder_angemeldet
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.db.deps import get_db
from app.schemas.kunde import KundeErfasstErgebnis, KundeGespeichertErgebnis, KundenListe, SkiKundeOut, SkiKundeSpeichern
from app.schemas.kundehistorie import KundeHistorie
from app.crud import kunde as crud_kunde
from app.crud import saisonverleih as crud_saisonverleih
from app.crud import skiservice as crud_skiservice
from app.services import einstellungen
from app.services import kundenbericht
from app.services.quittung import quittungen_nach_ids

router = APIRouter(
    prefix="/kunden",
    tags=["kunden"],
    responses={404: {"description": "Not found"}},
)

# def get_db():
#     db = SessionLocal()
#     try:
#         yield db
#     finally:
#         db.close()

@router.get("/suchen", response_model=list[SkiKundeOut], dependencies=[Depends(angemeldet)])
def search_kunde(
    vorname: str | None = Query(None, max_length=50),
    nachname: str | None = Query(None, max_length=50),
    db: Session = Depends(get_db),
):
    vorname = (vorname or "").strip()
    nachname = (nachname or "").strip()
    if not vorname and not nachname:
        raise HTTPException(status_code=400, detail="Mindestens ein Name muss angegeben werden")
    return crud_kunde.search_kunde(db, vorname, nachname)

# Muss vor /{kunde_id} stehen, sonst wird "liste" als ID gelesen
@router.get("/liste", response_model=KundenListe, dependencies=[Depends(angemeldet)])
def kunden_liste(
    seite: int = Query(1, ge=1),
    pro_seite: int = Query(25, ge=1, le=100),
    suche: str | None = Query(None, max_length=100, description="Wörter aus Vor- oder Nachname"),
    sortierung: Literal["name", "neueste"] = Query("name"),
    db: Session = Depends(get_db),
):
    """Alle Kunden seitenweise, die Suche grenzt die Liste optional ein."""
    suche = (suche or "").strip() or None
    eintraege, gesamt = crud_kunde.kunden_liste(db, seite, pro_seite, suche, sortierung)
    return KundenListe(eintraege=eintraege, gesamt=gesamt, seite=seite, pro_seite=pro_seite)

# Muss vor /{kunde_id} stehen, sonst wird "letzte" als ID gelesen
@router.get("/letzte", response_model=list[SkiKundeOut], dependencies=[Depends(angemeldet)])
def letzte_kunden(db: Session = Depends(get_db)):
    """
    Zuletzt angelegte Kunden, die Anzahl kommt aus der Einstellung KUNDEN_LETZTE_ANZAHL.
    """
    wert = einstellungen.hole("KUNDEN_LETZTE_ANZAHL")
    anzahl = min(max(5 if wert is None else int(wert), 1), 50)
    return crud_kunde.letzte_kunden(db, anzahl)

@router.get("/{kunde_id}", response_model=SkiKundeOut, dependencies=[Depends(geraet_oder_angemeldet("terminal"))])
async def get_kunde(kunde_id: int, db: Session = Depends(get_db)):
    kunde = crud_kunde.get_kunde(db, kunde_id)
    if kunde is None:
        raise HTTPException(status_code=404, detail="Kunde nicht gefunden")
    return kunde

@router.get("/{kunde_id}/historie", response_model=KundeHistorie, dependencies=[Depends(angemeldet)])
def get_historie(kunde_id: int, db: Session = Depends(get_db)):
    """Aufträge, Verleihe und die zugehörigen Quittungen eines Kunden über alle Saisons."""
    if crud_kunde.get_kunde(db, kunde_id) is None:
        raise HTTPException(status_code=404, detail="Kunde nicht gefunden")
    auftraege = crud_skiservice.auftraege_kunde(db, kunde_id)
    verleihe = crud_saisonverleih.verleihe_kunde(db, kunde_id)
    # Quittungen haben keinen Kunden, sie hängen am Auftrag bzw. Verleih
    quittung_ids = {a.quittung_id for a in auftraege if a.quittung_id} | {v.QuittungID for v in verleihe if v.QuittungID}
    return KundeHistorie(auftraege=auftraege, verleihe=verleihe, quittungen=quittungen_nach_ids(db, quittung_ids))

_BERICHT_TYPEN = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

@router.get(
    "/{kunde_id}/bericht",
    dependencies=[Depends(angemeldet)],
    response_class=Response,
    responses={200: {"content": {t: {} for t in _BERICHT_TYPEN.values()}, "description": "Bericht als Datei"}},
)
def get_bericht(
    kunde_id: int,
    format: Literal["pdf", "xlsx"] = Query("pdf"),
    von: date | None = Query(None, description="Erledigt bzw. angenommen ab (inklusive)"),
    bis: date | None = Query(None, description="Erledigt bzw. angenommen bis (inklusive)"),
    db: Session = Depends(get_db),
):
    """Alle Skiservice-Aufträge des Kunden mit Leistungen und Anzahl je Service, als PDF oder Excel."""
    kunde = crud_kunde.get_kunde(db, kunde_id)
    if kunde is None:
        raise HTTPException(status_code=404, detail="Kunde nicht gefunden")
    if von and bis and von > bis:
        raise HTTPException(status_code=422, detail="Das Von-Datum liegt nach dem Bis-Datum")
    bericht = kundenbericht.erstelle(db, kunde, von, bis)
    inhalt = kundenbericht.als_pdf(bericht) if format == "pdf" else kundenbericht.als_xlsx(bericht)
    return Response(
        content=inhalt,
        media_type=_BERICHT_TYPEN[format],
        headers={"Content-Disposition": f'attachment; filename="{kundenbericht.dateiname(bericht, format)}"'},
    )

@router.put("/{kunde_id}", response_model=KundeGespeichertErgebnis, dependencies=[Depends(geraet_oder_angemeldet("terminal", "kunden.bearbeiten"))])
async def update_kunde(kunde_id: int, kunde: SkiKundeSpeichern, db: Session = Depends(get_db)):
    existing_kunde = crud_kunde.get_kunde(db, kunde_id)
    if not existing_kunde:
        raise HTTPException(status_code=404, detail="Kunde nicht gefunden")
    try:
        return crud_kunde.update_kunde(db, kunde_id, kunde)
    except IntegrityError:
        # Die PLZ ist ein Fremdschlüssel auf die Postleitzahlen
        db.rollback()
        raise HTTPException(status_code=400, detail="PLZ nicht gefunden")

@router.post("/erfassen", response_model=KundeErfasstErgebnis, dependencies=[Depends(geraet_oder_angemeldet("terminal", "kunden.anlegen"))])
async def erfassen_kunde(kunde: SkiKundeSpeichern, db: Session = Depends(get_db)):
    return crud_kunde.erfassen_kunde(db, kunde)



# @router.get("/{kunde_id}", response_model=SkiKundeOut)
# async def get_kunde(kunde_id: int, db: Session = Depends(get_db)):
#     return kunde.get_kunde(db, kunde_id)