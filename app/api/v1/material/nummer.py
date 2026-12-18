from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.crud import materialschuh as crud_materialschuh
from app.crud import materialski as crud_materialski
from app.db.deps import get_db
from app.schemas.materialdetails import MaterialTreffer

router = APIRouter(
    prefix="/material",
    tags=["Material"],
)


@router.get("/nummer", response_model=list[MaterialTreffer])
def material_nach_nummer(code: str = Query(..., max_length=100), db: Session = Depends(get_db)):
    """
    Ski und Schuh mit genau dieser Nummer (Ski-Nr. bzw. Schuh-Nr., Groß-/Kleinschreibung egal),
    z.B. vom USB-Scanner im Center. Leere Liste, wenn nichts passt; beide, wenn die Nummer doppelt vergeben ist.
    """
    treffer: list[MaterialTreffer] = []
    ski = crud_materialski.get_eigen_ski_nach_nummer(db, code)
    if ski is not None:
        treffer.append(MaterialTreffer(art="ski", id=ski.ID, nummer=ski.SkiNr or "", bezeichnung=crud_materialski.ski_text(ski),
                                       ausgemustert=bool(ski.Ausgemustert)))
    schuh = crud_materialschuh.get_eigen_schuhe(db, code)
    if schuh is not None:
        treffer.append(MaterialTreffer(art="schuh", id=schuh.ID, nummer=schuh.SchuhNr, bezeichnung=crud_materialschuh.schuh_text(schuh),
                                       ausgemustert=bool(schuh.Ausgemustert)))
    return treffer
