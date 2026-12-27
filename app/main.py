from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DataError, OperationalError
from fastapi import Depends
import logging
from contextlib import asynccontextmanager

from app.api.v1 import kunden, orte, event, saisonverleih, ettiket, saison, quittungen
from app.api.v1.material import nummer, ski, schuh, stock
from app.api.v1.scanner import skiscanner
from app.api.v1 import skiservice
from app.api.v1 import kasse
from app.api.v1 import einstellungen
from app.api.v1 import bindungsdaten
from app.api.v1 import handware
from app.api.v1 import health
from app.core.version import VERSION
from app.api.v1 import posconnector
from app.api.v1 import checkin
from app.api.v1 import mailvorlagen
from app.api.v1 import mailprotokoll
from app.api.v1 import werkstatt
from app.api.v1 import analysen
from app.api.v1 import auth, benutzer, geraete, ereignisse, rollen, gruppen
from app.core.auslastung import AuslastungBegrenzen
from app.core.cors import EinstellungsCors
from app.core.zugriff import angemeldet, angemeldet_ausser, recht, schreibrecht
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.services import checkin_schluessel
from app.services import einstellungen as einstellungen_service
from app.services import mailvorlagen as mailvorlagen_service
from app.services import anmeldung as anmeldung_service
from app.services import nachvollziehbarkeit

# angelegt_von / geaendert_von bei jedem Flush setzen
nachvollziehbarkeit.registrieren()

# TODO: #10 Logging einstellungen
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s | %(levelname)-8s | %(name)s - %(message)s",
    datefmt="%d.%m.%Y %H:%M:%S",
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    # Base.metadata.create_all(bind=engine)
    try:
        # Alte Umgebungsvariablen einmalig in die Einstellungen übernehmen
        einstellungen_service.aus_umgebung_uebernehmen()
    except Exception:
        logging.getLogger(__name__).exception("Einstellungen konnten nicht aus der Umgebung übernommen werden")
    try:
        # Public Key für die Check-in-App bereitstellen, siehe CHECKIN_PUBLIC_KEY_ORDNER
        with SessionLocal() as db:
            checkin_schluessel.beim_start(db)
    except Exception:
        logging.getLogger(__name__).exception("Check-in-Schlüssel konnte nicht bereitgestellt werden")
    try:
        # Fehlende Mail-Vorlagen mit dem Originaltext anlegen
        with SessionLocal() as db:
            mailvorlagen_service.beim_start(db)
    except Exception:
        logging.getLogger(__name__).exception("Mail-Vorlagen konnten nicht angelegt werden")
    try:
        # Abgelaufene Sitzungen aufräumen, ggf. ersten Admin aus ADMIN_BENUTZER / ADMIN_PASSWORT anlegen
        with SessionLocal() as db:
            anmeldung_service.beim_start(db)
    except Exception:
        logging.getLogger(__name__).exception("Benutzerverwaltung konnte nicht vorbereitet werden")
    yield

app = FastAPI(title="SkiApp API", version=VERSION, lifespan=lifespan)
logger = logging.getLogger(__name__)


@app.exception_handler(RequestValidationError)
async def eingabe_ungueltig(request: Request, fehler: RequestValidationError):
    """Wie FastAPIs Standard (422, detail als Liste), nur zu lange Texte mit deutscher Meldung."""
    fehlerliste = []
    for eintrag in fehler.errors():
        if eintrag.get("type") == "string_too_long":
            feld = eintrag["loc"][-1] if eintrag.get("loc") else "Eingabe"
            grenze = (eintrag.get("ctx") or {}).get("max_length")
            eintrag = {**eintrag, "msg": f"{feld}: höchstens {grenze} Zeichen erlaubt."}
        fehlerliste.append(eintrag)
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(fehlerliste)})


@app.exception_handler(DataError)
async def zu_lange_eingabe(request: Request, fehler: DataError):
    """
    Sicherheitsnetz: passt ein Wert nicht in seine Spalte (z.B. Text zu lang),
    meldet die Datenbank DataError. Statt 500 eine verständliche 422 zurückgeben.
    Die Eingabe-Schemas sollten das vorher schon mit max_length abfangen.
    """
    logger.warning("Ungültige Eingabe für die Datenbank bei %s %s: %s", request.method, request.url.path, fehler.orig)
    return JSONResponse(status_code=422, content={"detail": "Eine Eingabe ist zu lang oder ungültig."})


# 1020: Zeile seit dem Lesen geändert (MariaDB ab 11.6), 1205: Sperre abgelaufen, 1213: Deadlock
_GLEICHZEITIG_GEAENDERT = {1020, 1205, 1213}


@app.exception_handler(OperationalError)
async def gleichzeitig_geaendert(request: Request, fehler: OperationalError):
    """Sicherheitsnetz: zwei Anfragen haben dasselbe geändert. Gespeichert ist nichts, ein neuer Versuch genügt."""
    code = fehler.orig.args[0] if fehler.orig is not None and fehler.orig.args else None
    if code not in _GLEICHZEITIG_GEAENDERT:
        raise fehler
    logger.warning("Gleichzeitige Änderung bei %s %s: %s", request.method, request.url.path, fehler.orig)
    return JSONResponse(status_code=409, content={"detail": "Der Eintrag wurde gerade geändert. Bitte erneut versuchen."})


# Vor CORS eintragen: CORS liegt dann außen und auch die 503 bei Überlast trägt seine Header
app.add_middleware(AuslastungBegrenzen)

# CORS nach ERLAUBTE_URSPRUENGE (Einstellungen → Benutzer & Anmeldung)
app.add_middleware(EinstellungsCors)

appPrefix = "/api/v1"

# Rechte, siehe app/core/rechte.py und app/core/zugriff.py. Lesen darf jeder Angemeldete, Schreiben braucht
# das Recht des Routers. Ohne Vorgabe hier (kunden, orte, event, saison, skiscanner, health, auth, benutzer,
# rollen, gruppen, geraete, ereignisse) steht der Schutz an den einzelnen Routen bzw. im Router selbst.
ANGEMELDET = [Depends(angemeldet)]


def schreiben(name: str, ausser: tuple[str, ...] = ()) -> list:
    return [Depends(schreibrecht(name, ausser))]


def ganz(name: str) -> list:
    return [Depends(recht(name))]

app.include_router(kunden.router, prefix=appPrefix)
app.include_router(orte.router, prefix=appPrefix)
app.include_router(event.router, prefix=appPrefix)
app.include_router(saisonverleih.router, prefix=appPrefix, dependencies=schreiben("verleih.bearbeiten", ausser=(
    "/preise", "/preise/{preis_id}", "/neu", "/status", "/bindung-geprueft", "/benachrichtigen", "/benachrichtigt", "/zurueckgeben/{saisonverleih_id}")))
app.include_router(ski.router, prefix=appPrefix, dependencies=schreiben("material.bearbeiten"))
app.include_router(schuh.router, prefix=appPrefix, dependencies=schreiben("material.bearbeiten"))
app.include_router(stock.router, prefix=appPrefix, dependencies=schreiben("material.bearbeiten"))
app.include_router(nummer.router, prefix=appPrefix, dependencies=schreiben("material.bearbeiten"))
app.include_router(ettiket.router, prefix=appPrefix, dependencies=ANGEMELDET)
app.include_router(saison.router, prefix=appPrefix)
app.include_router(quittungen.router, prefix=appPrefix, dependencies=[Depends(angemeldet_ausser(("/pdf",)))])
app.include_router(skiscanner.router, prefix=appPrefix)
app.include_router(posconnector.router, prefix=appPrefix)
app.include_router(skiservice.router, prefix=appPrefix, dependencies=schreiben("skiservice.bearbeiten", ausser=(
    "/preise", "/preise/{preis_id}", "/preise/{preis_id}/archiviert", "/bindungsservice", "/neu", "/skifertig", "/bindungfertig", "/abgeholt", "/benachrichtigen")))
app.include_router(kasse.router, prefix=appPrefix, dependencies=ganz("kasse.kassieren"))
app.include_router(einstellungen.router, prefix=appPrefix, dependencies=ganz("einstellungen.verwalten"))
app.include_router(bindungsdaten.router, prefix=appPrefix, dependencies=schreiben("skiservice.bearbeiten"))
app.include_router(handware.router, prefix=appPrefix, dependencies=schreiben("preise.verwalten"))
app.include_router(health.router, prefix=appPrefix)
app.include_router(checkin.router, prefix=appPrefix, dependencies=ANGEMELDET)
app.include_router(mailvorlagen.router, prefix=appPrefix, dependencies=ganz("vorlagen.verwalten"))
app.include_router(mailprotokoll.router, prefix=appPrefix, dependencies=ANGEMELDET)
app.include_router(werkstatt.router, prefix=appPrefix, dependencies=ANGEMELDET)
app.include_router(analysen.router, prefix=appPrefix, dependencies=ganz("analysen.ansehen"))
app.include_router(auth.router, prefix=appPrefix)
app.include_router(benutzer.router, prefix=appPrefix)
app.include_router(rollen.router, prefix=appPrefix)
app.include_router(gruppen.router, prefix=appPrefix)
app.include_router(geraete.router, prefix=appPrefix)
app.include_router(ereignisse.router, prefix=appPrefix)

@app.get("/")
def read_root():
    return {"Hello": "World"}





