"""
Registrierung (Koppeln) der POS-Connectoren.

Ein POS-Connector tippt in eine Fremdkasse und kann Vorgänge bezahlt setzen. Deshalb bekommen nur im
Center registrierte Connectoren Daten (/posconnector/aufloesen, /uebergeben), immer und unabhängig von
GERAETESCHLUESSEL_ERZWINGEN; ein Benutzer-Login reicht dafür nicht.

Ablauf: Der Leser meldet sich mit seiner Chip-ID und erscheint im Center als „nicht registriert“.
Nach „Registrieren“ steht das neue Token pk_… einmalig in der Antwort auf seine nächste Meldung
(nur von derselben Absender-Adresse, höchstens 10 min lang, siehe utils/posconnectorregister.py).
In der Datenbank steht nur der Hash. Die erste Meldung mit dem Token bestätigt die Registrierung.
"""
import logging
from dataclasses import dataclass
from datetime import datetime

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core import sicherheit
from app.core.zugriff import Zugriff, _fehler, aktueller_benutzer_id, geraeteschluessel_erzwungen, hole_zugriff
from app.db.session import SessionLocal
from app.models.benutzer import Benutzer
from app.models.posconnector import PosConnector
from app.schemas.posconnector import PosConnectorGeraet, PosConnectorMeldung
from app.services import ereignisse
from app.utils.posconnectorregister import NochVerbunden, kennung_von, posconnector_register

logger = logging.getLogger(__name__)

TOKEN_KOPF = "x-posconnector-token"


class RegistrierungFehler(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


@dataclass(frozen=True)
class MeldungAbgleich:
    """Für die Antwort auf /melden. Die Einstellungen nur bei registriert = "ja"."""
    registriert: str
    # Einmalig nach dem Registrieren
    token: str | None = None
    rueckmeldung: str | None = None
    ohne_handscanner: bool | None = None


@dataclass(frozen=True)
class PosConnectorInfo:
    id: int
    name: str
    chip_id: str
    # Vermerk nach dem Eingeben, None = noch nicht abgeglichen
    rueckmeldung: str | None = None


RUECKMELDUNG_TEXTE = {
    "keine": "nichts vermerken",
    "verlauf": "nur im Verlauf vermerken",
    "abgeholt": "als abgeholt markieren",
    "bezahlt_abgeholt": "als bezahlt und abgeholt markieren",
}


def _rueckmeldung_setzen(db: Session, eintrag: PosConnector, neu: str, wo: str) -> bool:
    """Ohne Commit. Steht im Verlauf, weil der Connector damit Vorgänge bezahlt setzen kann."""
    if eintrag.Rueckmeldung == neu:
        return False
    alt = RUECKMELDUNG_TEXTE.get(eintrag.Rueckmeldung or "")
    ereignisse.erfasse(db, "posconnector_vermerk", text=f"{eintrag.Name} ({eintrag.Chip_ID}), {wo}: "
                                                        f"{alt + ' → ' if alt else ''}{RUECKMELDUNG_TEXTE[neu]}")
    eintrag.Rueckmeldung = neu
    return True


def _nach_token(db: Session, token: str | None) -> PosConnector | None:
    if not token or not token.startswith("pk_"):
        return None
    return db.scalar(select(PosConnector).where(PosConnector.Token_Hash == sicherheit.token_hash(token.strip())))


# --- Meldung des Lesers ------------------------------------------------------

def bei_meldung(db: Session, meldung: PosConnectorMeldung, token: str | None,
                quelle: str | None) -> MeldungAbgleich:
    """
    Bestätigt die Registrierung bei der ersten Meldung mit dem Token und gleicht den Vermerk nach dem Eingeben und
    den Betrieb ohne Handscanner ab: es gilt die Datenbank, außer im Leser geändert oder noch nie abgeglichen.
    """
    chip_id = meldung.chip_id.upper() if meldung.chip_id else None
    eintrag = _nach_token(db, token)
    if eintrag is not None and eintrag.Chip_ID == chip_id:
        if not eintrag.Aktiv:
            return MeldungAbgleich("gesperrt")
        geaendert = False
        if eintrag.Bestaetigt_Am is None:
            eintrag.Bestaetigt_Am = datetime.now()
            geaendert = True
            posconnector_register.uebergabe_erledigt(eintrag.Chip_ID)
            logger.info("POS-Connector %s (%s): Registrierung bestätigt", meldung.name, chip_id)
        if eintrag.Name != meldung.name:
            eintrag.Name = meldung.name
            geaendert = True
        if meldung.rueckmeldung and (meldung.rueckmeldung_geaendert or eintrag.Rueckmeldung is None):
            geaendert = _rueckmeldung_setzen(db, eintrag, meldung.rueckmeldung, "im Leser") or geaendert
        if meldung.ohne_handscanner is not None and eintrag.Ohne_Handscanner != meldung.ohne_handscanner \
                and (meldung.ohne_handscanner_geaendert or eintrag.Ohne_Handscanner is None):
            eintrag.Ohne_Handscanner = meldung.ohne_handscanner
            geaendert = True
        if geaendert:
            db.commit()
        return MeldungAbgleich("ja", rueckmeldung=eintrag.Rueckmeldung, ohne_handscanner=eintrag.Ohne_Handscanner)
    # Kein oder ein fremdes/entferntes Token: ein frisch registriertes übergeben, falls eines wartet
    neues = posconnector_register.uebergabe_abholen(chip_id, quelle) if chip_id else None
    if neues:
        logger.info("POS-Connector %s (%s): Registrierungs-Token übergeben", meldung.name, chip_id)
    return MeldungAbgleich("nein", token=neues)


# --- Zugriff für /aufloesen und /uebergeben ----------------------------------

def _pruefe_token(token: str | None) -> PosConnectorInfo | None:
    with SessionLocal() as db:
        eintrag = _nach_token(db, token)
        if eintrag is None or not eintrag.Aktiv:
            return None
        return PosConnectorInfo(id=eintrag.ID, name=eintrag.Name, chip_id=eintrag.Chip_ID,
                                rueckmeldung=eintrag.Rueckmeldung)


async def registrierter_posconnector(request: Request, zugriff: Zugriff = Depends(hole_zugriff)) -> PosConnectorInfo:
    """
    Dependency: nur registrierte, nicht gesperrte POS-Connectoren. Ein mitgeschickter Geräteschlüssel muss
    zum Bereich posconnector gehören und ist nach GERAETESCHLUESSEL_ERZWINGEN zusätzlich Pflicht.
    """
    if zugriff.schluessel is not None:
        if zugriff.schluessel.bereich != "posconnector":
            raise _fehler(403, "geraeteschluessel_nicht_erlaubt")
    elif geraeteschluessel_erzwungen():
        raise _fehler(401, "geraeteschluessel_noetig")
    info = await run_in_threadpool(_pruefe_token, request.headers.get(TOKEN_KOPF))
    if info is None:
        raise _fehler(403, "posconnector_nicht_registriert")
    return info


# --- Verwaltung im Center ----------------------------------------------------

def registrieren(db: Session, kennung: str) -> PosConnectorGeraet:
    geraet = posconnector_register.gemeldet(kennung)
    if geraet is None:
        raise RegistrierungFehler(409, "Der POS-Connector ist nicht verbunden. Er muss sich gerade melden, "
                                       "damit er das Token bekommt.")
    if not geraet.chip_id:
        raise RegistrierungFehler(409, "Die Firmware dieses POS-Connectors kann sich noch nicht registrieren. "
                                       "Bitte zuerst aktualisieren.")
    chip_id = geraet.chip_id.upper()
    eintrag = db.scalar(select(PosConnector).where(PosConnector.Chip_ID == chip_id))
    if eintrag is not None and eintrag.Aktiv and eintrag.Bestaetigt_Am is not None:
        raise RegistrierungFehler(409, "Der POS-Connector ist bereits registriert.")

    token = sicherheit.token_erzeugen("pk_")
    if eintrag is None:
        eintrag = PosConnector(Chip_ID=chip_id)
        db.add(eintrag)
    eintrag.Name = geraet.name
    eintrag.Token_Hash = sicherheit.token_hash(token)
    eintrag.Aktiv = True
    eintrag.Registriert_Am = datetime.now()
    eintrag.Registriert_Von = aktueller_benutzer_id()
    eintrag.Bestaetigt_Am = None
    ereignisse.erfasse(db, "posconnector_registriert", text=f"{geraet.name} ({chip_id})")
    db.commit()
    posconnector_register.uebergabe_vormerken(chip_id, token)
    return next(g for g in liste(db) if g.kennung == chip_id)


def aendern(db: Session, registrierung_id: int, aktiv: bool | None = None,
            rueckmeldung: str | None = None, ohne_handscanner: bool | None = None) -> PosConnectorGeraet:
    """Sperren/Entsperren, Vermerk nach dem Eingeben und Betrieb ohne Handscanner, None = unverändert."""
    eintrag = db.get(PosConnector, registrierung_id)
    if eintrag is None:
        raise RegistrierungFehler(404, "Registrierung nicht gefunden.")
    if aktiv is not None and eintrag.Aktiv != aktiv:
        eintrag.Aktiv = aktiv
        ereignisse.erfasse(db, "posconnector_entsperrt" if aktiv else "posconnector_gesperrt",
                           text=f"{eintrag.Name} ({eintrag.Chip_ID})")
    if rueckmeldung is not None:
        _rueckmeldung_setzen(db, eintrag, rueckmeldung, "im Center")
    if ohne_handscanner is not None:
        eintrag.Ohne_Handscanner = ohne_handscanner
    db.commit()
    return next(g for g in liste(db) if g.kennung == eintrag.Chip_ID)


def entfernen(db: Session, registrierung_id: int) -> None:
    eintrag = db.get(PosConnector, registrierung_id)
    if eintrag is None:
        raise RegistrierungFehler(404, "Registrierung nicht gefunden.")
    _registrierung_loeschen(db, eintrag)


def _registrierung_loeschen(db: Session, eintrag: PosConnector) -> None:
    ereignisse.erfasse(db, "posconnector_entfernt", text=f"{eintrag.Name} ({eintrag.Chip_ID})")
    posconnector_register.uebergabe_erledigt(eintrag.Chip_ID)
    db.delete(eintrag)
    db.commit()


def loeschen(db: Session, kennung: str) -> None:
    """
    Nimmt ein getrenntes Gerät ganz aus der Liste, auch nie registrierte, samt Registrierung, falls vorhanden.
    Meldet es sich wieder, erscheint es neu und muss neu registriert werden.
    """
    try:
        gemeldet = posconnector_register.entfernen(kennung)
    except NochVerbunden as fehler:
        raise RegistrierungFehler(409, str(fehler))
    eintrag = db.scalar(select(PosConnector).where(PosConnector.Chip_ID == kennung))
    if eintrag is not None:
        _registrierung_loeschen(db, eintrag)
    elif not gemeldet:
        raise RegistrierungFehler(404, "POS-Connector nicht gefunden.")


def _status(eintrag: PosConnector) -> str:
    if not eintrag.Aktiv:
        return "gesperrt"
    if eintrag.Bestaetigt_Am is not None:
        return "ja"
    return "uebertragung" if posconnector_register.uebergabe_offen(eintrag.Chip_ID) else "abgelaufen"


def liste(db: Session) -> list[PosConnectorGeraet]:
    """Gemeldete Connectoren (24 h) und alle registrierten, auch wenn sie sich länger nicht gemeldet haben."""
    geraete = {g.kennung: g for g in posconnector_register.liste()}
    zeilen = db.execute(
        select(PosConnector, Benutzer.Anzeigename).outerjoin(Benutzer, Benutzer.ID == PosConnector.Registriert_Von)
    ).all()
    for eintrag, von in zeilen:
        angaben = {
            "registriert": _status(eintrag), "registrierung_id": eintrag.ID,
            "registriert_am": eintrag.Registriert_Am, "registriert_von": von,
        }
        geraet = geraete.get(eintrag.Chip_ID)
        if geraet is not None:
            # Die gemeldeten Einstellungen können älter sein als eine Änderung im Center
            angaben["rueckmeldung"] = eintrag.Rueckmeldung or geraet.rueckmeldung
            if eintrag.Ohne_Handscanner is not None:
                angaben["ohne_handscanner"] = eintrag.Ohne_Handscanner
            geraete[eintrag.Chip_ID] = geraet.model_copy(update=angaben)
        else:
            geraete[eintrag.Chip_ID] = PosConnectorGeraet(
                name=eintrag.Name, chip_id=eintrag.Chip_ID, kennung=eintrag.Chip_ID, verbunden=False,
                rueckmeldung=eintrag.Rueckmeldung, ohne_handscanner=eintrag.Ohne_Handscanner, **angaben,
            )
    return sorted(geraete.values(), key=lambda g: g.name.casefold())


__all__ = ["kennung_von", "registrierter_posconnector", "PosConnectorInfo", "RegistrierungFehler"]
