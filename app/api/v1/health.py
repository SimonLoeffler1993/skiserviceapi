import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.core.version import COMMIT, VERSION
from app.schemas.health import HealthAntwort, VersionAntwort

router = APIRouter(
    prefix="/health",
    tags=["health"],
)

logger = logging.getLogger(__name__)


def datenbank_ok(db: Session) -> bool:
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Healthcheck: Datenbank nicht erreichbar")
        return False
    return True


def health_antwort(db: Session) -> HealthAntwort | JSONResponse:
    """{"status": "ok", "datenbank": true}, bei nicht erreichbarer Datenbank 503."""
    if not datenbank_ok(db):
        return JSONResponse(status_code=503, content=HealthAntwort(status="fehler", datenbank=False).model_dump())
    return HealthAntwort(status="ok", datenbank=True)


@router.get("", response_model=HealthAntwort, responses={503: {"model": HealthAntwort}})
def health(db: Session = Depends(get_db)):
    """
    Healthcheck für Skiscanner und Monitoring: API läuft und die Datenbank antwortet.
    Bei nicht erreichbarer Datenbank 503.
    """
    return health_antwort(db)


@router.get("/version", response_model=VersionAntwort)
def version():
    """Installierte Version der API (für die Seite „Über“ im Center), ohne Datenbank und ohne Anmeldung."""
    return VersionAntwort(version=VERSION, commit=COMMIT)
