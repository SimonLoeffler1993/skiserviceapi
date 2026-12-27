from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.zugriff import aktueller_benutzer_id
from app.crud import analysen as crud_analysen
from app.db.deps import get_db
from app.schemas.analysebericht import AnalyseBericht
from app.schemas.analysen import (MAX_VERGLEICH, AnalyseCreate, AnalyseKatalog, AnalyseRead, AnalyseUpdate, Feld,
                                  PivotAnfrage, PivotErgebnis, SaisonVergleich, Teil)
from app.schemas.antwort import Erfolg
from app.services import analysebericht, analysen

# Das Recht analysen.ansehen steht für den ganzen Router in main.py
router = APIRouter(
    prefix="/analysen",
    tags=["analysen"],
    responses={404: {"description": "Not found"}},
)

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/katalog", response_model=AnalyseKatalog)
def get_katalog():
    """Felder und Kennzahlen für den Expertenmodus."""
    return analysen.katalog()


@router.get("/werte", response_model=list[str])
def get_werte(feld: Feld, db: Session = Depends(get_db)):
    """Vorkommende Werte eines Feldes für die Filterauswahl."""
    return analysen.feld_werte(db, feld)


def _vergleich(db: Session, saisons: list[int], stichtag: bool, teil: Teil) -> SaisonVergleich:
    try:
        return analysen.vergleich(db, saisons, stichtag, teil)
    except analysen.AnalyseFehler as fehler:
        raise HTTPException(status_code=422, detail=str(fehler))


@router.get("/vergleich", response_model=SaisonVergleich)
def get_vergleich(
    saison: list[int] = Query([], max_length=MAX_VERGLEICH, description="Leer: die aktuelle und die Vorsaison"),
    stichtag: bool = Query(False, description="Vorsaisons nur bis zum selben Kalendertag wie heute"),
    teil: Teil = Query(Teil.skiservice, description="Skiservice (mit Bindungschecks und Leihski-Services) oder Verleih"),
    db: Session = Depends(get_db),
):
    return _vergleich(db, saison, stichtag, teil)


@router.get("/vergleich/xlsx", response_class=Response,
            responses={200: {"content": {_XLSX: {}}, "description": "Skiservice und Verleih mit allen Zahlen als Excel-Datei"}})
def get_vergleich_xlsx(
    saison: list[int] = Query([], max_length=MAX_VERGLEICH, description="In dieser Reihenfolge stehen die Saisons in der Datei"),
    stichtag: bool = Query(False, description="Vorsaisons nur bis zum selben Kalendertag wie heute"),
    db: Session = Depends(get_db),
):
    teile = [_vergleich(db, saison, stichtag, teil) for teil in Teil]
    inhalt = analysen.vergleich_als_xlsx(teile, saison, stichtag)
    namen = [s.Name for s in sorted(teile[0].saisons, key=lambda s: saison.index(s.ID) if saison else 0)]
    return Response(content=inhalt, media_type=_XLSX, headers={
        "Content-Disposition": f'attachment; filename="{analysebericht.dateiname("saisonvergleich", namen, "xlsx")}"'})


@router.post("/pdf", response_class=Response,
             responses={200: {"content": {"application/pdf": {}}, "description": "Die im Center gezeigte Analyse als PDF"}})
def post_pdf(bericht: AnalyseBericht):
    """Zeichnet, was das Center zeigt. Liest keine Auswertungen, POST wegen des Inhalts."""
    try:
        inhalt = analysebericht.als_pdf(bericht)
    except analysebericht.BerichtFehler as fehler:
        raise HTTPException(status_code=422, detail=str(fehler))
    return Response(content=inhalt, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{analysebericht.dateiname(bericht.art, bericht.saisons, "pdf")}"'})


def _pivot(db: Session, anfrage: PivotAnfrage) -> PivotErgebnis:
    try:
        return analysen.pivot(db, anfrage)
    except analysen.AnalyseFehler as fehler:
        raise HTTPException(status_code=422, detail=str(fehler))


@router.post("/pivot", response_model=PivotErgebnis)
def post_pivot(anfrage: PivotAnfrage, db: Session = Depends(get_db)):
    """Frei zusammengestellte Auswertung. Liest nur, POST wegen der umfangreichen Anfrage."""
    return _pivot(db, anfrage)


@router.post("/pivot/xlsx", response_class=Response,
             responses={200: {"content": {_XLSX: {}}, "description": "Auswertung als Excel-Datei"}})
def post_pivot_xlsx(anfrage: PivotAnfrage, db: Session = Depends(get_db)):
    inhalt = analysen.als_xlsx(anfrage, _pivot(db, anfrage))
    return Response(content=inhalt, media_type=_XLSX, headers={
        "Content-Disposition": f'attachment; filename="analyse_{date.today().isoformat()}.xlsx"'})


@router.get("/gespeichert", response_model=list[AnalyseRead])
def get_gespeicherte(db: Session = Depends(get_db)):
    """Gespeicherte Auswertungen aller Benutzer. Nicht mehr lesbare werden ausgelassen."""
    return [a for a in map(analysen.als_read, crud_analysen.gespeicherte(db)) if a is not None]


@router.post("/gespeichert", response_model=AnalyseRead)
def speichere(daten: AnalyseCreate, db: Session = Depends(get_db)):
    return analysen.als_read(crud_analysen.speichern(
        db, daten.Name, daten.Konfiguration.model_dump_json(), aktueller_benutzer_id()))


@router.patch("/gespeichert/{analyse_id}", response_model=AnalyseRead)
def aendere(analyse_id: int, daten: AnalyseUpdate, db: Session = Depends(get_db)):
    analyse = crud_analysen.aendern(
        db, analyse_id, daten.Name, daten.Konfiguration.model_dump_json() if daten.Konfiguration else None)
    gelesen = analysen.als_read(analyse) if analyse is not None else None
    if gelesen is None:
        raise HTTPException(status_code=404, detail="Auswertung nicht gefunden")
    return gelesen


@router.delete("/gespeichert/{analyse_id}", response_model=Erfolg)
def loesche(analyse_id: int, db: Session = Depends(get_db)):
    if not crud_analysen.loeschen(db, analyse_id):
        raise HTTPException(status_code=404, detail="Auswertung nicht gefunden")
    return Erfolg()
