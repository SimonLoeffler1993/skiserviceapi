"""
POS-Connector für Fremdkassen (Firmware im Repo pos-conector).

Der „Leser“ schickt jeden gescannten Code an aufloesen(). Ein Skiservice- oder Verleih-Etikett wird zu den
Positionen des ganzen Auftrags bzw. Verleihs mit den Artikelnummern der Fremdkasse, die der „Tipper“ dort
wie ein Handscanner eingibt. Nach dem Eingeben meldet der Leser uebergeben(), was je nach seiner Einstellung
nur im Verlauf vermerkt oder den Vorgang auch abgeholt bzw. bezahlt setzt.

Zuordnung:
- Skiservice: über die feste Verknüpfung Ski.dienstleistung_id (1 Leistung : n Ski), ein beauftragter
  Bindungscheck über Ski.bindung_dienstleistung_id (die beim Beauftragen gültige Bindungs-Leistung).
  Kein Abgleich über den Namen.
- Verleih: über SaisonVerleihMaterial.Preis_ID zum Saisonverleihpreis.
Ohne Zuordnung gilt POSCONNECTOR_ARTIKEL_UNBEKANNT, ist das leer, landet die Position in „fehlend“: der Leser
überspringt sie und gibt den Rest ein, ein Vorgang ganz ohne Artikelnummer wird nicht eingegeben.
"""
import logging
from datetime import date

from sqlalchemy.orm import Session

from app.crud import saisonverleih as crud_saisonverleih
from app.crud import skiservice as crud_skiservice
from app.crud.saisonverleih import status_anwenden
from app.crud.skiservice import auftrag_abgeholt_anwenden
from app.models.saisonverleih import SaisonVerleih, SkiSaisonverleihPreise
from app.models.skiservice import Auftrag
from app.db.sperre import sperre
from app.core.zugriff import aktueller_benutzer
from app.schemas.posconnector import PosAufloesung, PosPosition, PosUebergabe
from app.services import einstellungen, ereignisse, posconnectorregistrierung
from app.services.bezahlstatus import auftrag_bezahlt_anwenden, verleih_bezahlt_anwenden
from app.services.quittung import material_bezeichnung
from app.services.etikettcode import etikett_lesen
from app.utils.posconnectorauftraege import AuftragLaeuft, SendeAuftrag, posconnector_auftraege

logger = logging.getLogger(__name__)


class VorgangNichtGefunden(Exception):
    pass


def _sperre() -> int:
    return max(0, int(einstellungen.hole("POSCONNECTOR_SPERRE_SEKUNDEN") or 0))


def _ersatz() -> str | None:
    return (einstellungen.hole("POSCONNECTOR_ARTIKEL_UNBEKANNT") or "").strip() or None


def _kundenname(kunde) -> str | None:
    if kunde is None:
        return None
    return ", ".join(teil for teil in (kunde.Nachname, kunde.Vorname) if teil) or None


class _Sammler:
    """Zählt gleiche Artikelnummern zusammen und merkt sich Positionen ohne Zuordnung."""

    def __init__(self):
        self.ersatz = _ersatz()
        self.positionen: dict[str, PosPosition] = {}
        self.fehlend: list[str] = []

    def hinzu(self, artikelnummer: str | None, bezeichnung: str, preis: float | None):
        nummer = artikelnummer or self.ersatz
        if nummer is None:
            if bezeichnung not in self.fehlend:
                self.fehlend.append(bezeichnung)
            return
        bisher = self.positionen.get(nummer)
        if bisher is None:
            self.positionen[nummer] = PosPosition(artikelnummer=nummer, bezeichnung=bezeichnung, menge=1, preis=preis)
        else:
            bisher.menge += 1
            if bisher.preis is not None and preis is not None:
                bisher.preis += preis

    def ergebnis(self, **werte) -> PosAufloesung:
        return PosAufloesung(positionen=list(self.positionen.values()), fehlend=self.fehlend,
                             sperre_sekunden=_sperre(), **werte)


def _zahl(wert) -> float | None:
    try:
        return float(wert) if wert is not None else None
    except (TypeError, ValueError):
        return None


def _service(auftrag: Auftrag) -> PosAufloesung:
    sammler = _Sammler()
    for ski in auftrag.skis:
        leistung = ski.dienstleistung
        if leistung is not None and leistung.KeinService:
            pass  # nur Bindungscheck, keine Service-Position
        elif leistung is not None:
            sammler.hinzu(leistung.Artikelnummer, leistung.Service, _zahl(ski.preis))
        else:
            sammler.hinzu(None, f"{ski.service or 'Ski ' + str(ski.id)} (keine Leistung zugeordnet)", _zahl(ski.preis))
        if ski.bindung_check:
            bindung = ski.bindung_dienstleistung
            sammler.hinzu(bindung.Artikelnummer if bindung else None,
                          bindung.Service if bindung else "Bindungscheck (keine Leistung zugeordnet)",
                          _zahl(ski.bindung_preis))
    return sammler.ergebnis(
        art="service", vorgang_id=auftrag.id, name=auftrag.name, kunde=_kundenname(auftrag.kunde),
        bezahlt=auftrag.bezahlt == "ja" or auftrag.quittung_id is not None,
    )


def _verleih(db: Session, verleih: SaisonVerleih) -> PosAufloesung:
    preis_ids = {m.Preis_ID for m in verleih.Material if m.Preis_ID is not None}
    nummern = {
        p.ID: p.Artikelnummer
        for p in db.query(SkiSaisonverleihPreise).filter(SkiSaisonverleihPreise.ID.in_(preis_ids))
    } if preis_ids else {}
    sammler = _Sammler()
    for material in verleih.Material:
        sammler.hinzu(nummern.get(material.Preis_ID), material_bezeichnung(material), _zahl(material.Preis))
    return sammler.ergebnis(
        art="verleih", vorgang_id=verleih.ID, name=verleih.Name, kunde=_kundenname(verleih.Kunde),
        bezahlt=bool(verleih.Bezahlt) or verleih.QuittungID is not None,
    )


def aufloesen(db: Session, code: str) -> PosAufloesung:
    """Positionen zu einem gescannten Code. Schreibt nichts."""
    etikett = etikett_lesen(code)
    if etikett is None:
        return PosAufloesung(art="fremd", sperre_sekunden=_sperre())
    if etikett.art == "service":
        auftrag = crud_skiservice.getSkiserviceAuftrag(db, etikett.id)
        if auftrag is None:
            return PosAufloesung(art="service", vorgang_id=etikett.id, fehler=f"Auftrag {etikett.id} nicht gefunden")
        ergebnis = _service(auftrag)
    else:
        verleih = crud_saisonverleih.get_saisonverleih(db, etikett.id)
        if verleih is None:
            return PosAufloesung(art="verleih", vorgang_id=etikett.id, fehler=f"Verleih {etikett.id} nicht gefunden")
        ergebnis = _verleih(db, verleih)
    if not ergebnis.positionen and not ergebnis.fehlend:
        ergebnis.fehler = "Keine Positionen"
    logger.info("POS-Connector: %s %s aufgelöst, %d Positionen, %d ohne Artikelnummer%s",
                ergebnis.art, ergebnis.vorgang_id, len(ergebnis.positionen), len(ergebnis.fehlend),
                ", schon bezahlt" if ergebnis.bezahlt else "")
    return ergebnis


# Wie auf den QR-Etiketten (etikett_lesen), der Host spielt keine Rolle.
# Bewusst nicht der Kurzcode: ältere Leser-Firmware erkennt nur die URL
CODE_PFAD = {"service": "/skiservice/anzeigen/{id}", "verleih": "/saisonverleih/anzeigen/{id}"}


def code_fuer(art: str, vorgang_id: int) -> str:
    """Code eines Vorgangs, so wie ihn der Handscanner vom Etikett lesen würde."""
    return CODE_PFAD[art].format(id=vorgang_id)


class SendenNichtMoeglich(Exception):
    pass


def senden(db: Session, kennung: str, art: str, vorgang_id: int) -> SendeAuftrag:
    """
    Center: Vorgang an einen registrierten, bereiten POS-Connector senden. Der Leser löst ihn danach selbst auf
    (wie einen Scan), hier wird vorab geprüft, damit der Grund gleich im Center steht.
    """
    geraet = next((g for g in posconnectorregistrierung.liste(db) if g.kennung == kennung), None)
    if geraet is None:
        raise VorgangNichtGefunden("POS-Connector nicht gefunden.")
    if not geraet.verbunden:
        raise SendenNichtMoeglich("Der POS-Connector ist nicht verbunden.")
    if geraet.registriert != "ja":
        raise SendenNichtMoeglich("Der POS-Connector ist nicht registriert oder gesperrt.")
    if not geraet.senden_faehig:
        raise SendenNichtMoeglich("Die Firmware dieses POS-Connectors ist dafür zu alt. Bitte aktualisieren.")
    if geraet.update_status in ("pruefe", "laedt"):
        raise SendenNichtMoeglich("Der POS-Connector aktualisiert gerade seine Firmware.")
    if not geraet.tipper:
        raise SendenNichtMoeglich("Die Fremdkasse ist nicht bereit (Tipper nicht verbunden).")

    vorgang = aufloesen(db, code_fuer(art, vorgang_id))
    if vorgang.fehler:
        raise SendenNichtMoeglich(vorgang.fehler)
    if vorgang.bezahlt:
        raise SendenNichtMoeglich("Der Vorgang ist schon bezahlt.")
    if not vorgang.positionen:
        raise SendenNichtMoeglich("Keine Position hat eine Artikelnummer (Verwalten → Preise).")

    benutzer = aktueller_benutzer()
    try:
        auftrag = posconnector_auftraege.senden(SendeAuftrag(
            chip_id=kennung, art=art, vorgang_id=vorgang_id,
            benutzer_id=benutzer.id if benutzer else None, benutzer_name=benutzer.anzeigename if benutzer else None,
        ))
    except AuftragLaeuft as fehler:
        raise SendenNichtMoeglich(str(fehler))
    logger.info("POS-Connector %s: %s %s aus dem Center gesendet", geraet.name, art, vorgang_id)
    return auftrag


def uebergeben(db: Session, daten: PosUebergabe, connector: str = "", rueckmeldung: str | None = None,
               auftrag: SendeAuftrag | None = None) -> str:
    """
    Vermerkt die Eingabe in der Fremdkasse und setzt je nach Rückmeldung abgeholt bzw. bezahlt,
    alles in einer Transaktion. Gibt den Text für die Antwort zurück.
    rueckmeldung = für den Connector eingestellter Wert, ohne ihn gilt der vom Leser mitgeschickte.
    auftrag = aus dem Center gesendet: die Ereignisse laufen auf den Benutzer, der gesendet hat.
    """
    rueckmeldung = rueckmeldung or daten.rueckmeldung
    heute = date.today()
    abholen = rueckmeldung in ("abgeholt", "bezahlt_abgeholt")
    bezahlen = rueckmeldung == "bezahlt_abgeholt"
    schritte: list[str] = []
    absender = {"benutzer_id": auftrag.benutzer_id, "benutzer_name": auftrag.benutzer_name} if auftrag else {}

    if daten.art == "service":
        sperre(db, Auftrag.id, [daten.vorgang_id])
        service = crud_skiservice.getSkiserviceAuftrag(db, daten.vorgang_id)
        if service is None:
            raise VorgangNichtGefunden(f"Auftrag {daten.vorgang_id} nicht gefunden")
        bezug = {"auftrag_id": service.id, "kunde_id": service.kunden_id, **absender}
        if bezahlen and auftrag_bezahlt_anwenden(service, True, heute, fremdkasse=True):
            ereignisse.erfasse(db, "bezahlt", text="Fremdkasse", **bezug)
            schritte.append("bezahlt")
        if abholen and service.wie != "2":
            auftrag_abgeholt_anwenden(service, True)
            ereignisse.erfasse(db, "auftrag_abgeholt", text="Fremdkasse", **bezug)
            schritte.append("abgeholt")
    else:
        sperre(db, SaisonVerleih.ID, [daten.vorgang_id])
        verleih = crud_saisonverleih.get_saisonverleih(db, daten.vorgang_id)
        if verleih is None:
            raise VorgangNichtGefunden(f"Verleih {daten.vorgang_id} nicht gefunden")
        bezug = {"verleih_id": verleih.ID, "kunde_id": verleih.Kunde_ID, **absender}
        if bezahlen and verleih_bezahlt_anwenden(verleih, True, heute, fremdkasse=True):
            ereignisse.erfasse(db, "bezahlt", text="Fremdkasse", **bezug)
            schritte.append("bezahlt")
        # Wie an der Kasse: schon abgeholte oder zurückgegebene Verleihe behalten ihren Status
        if abholen and verleih.Status in ("vorbereitung", "vorbereitet"):
            status_anwenden(verleih, "unterwegs")
            ereignisse.erfasse(db, "verleih_status", text="unterwegs (Fremdkasse)", **bezug)
            schritte.append("abgeholt")

    hinweise = list(schritte)
    if daten.uebersprungen:
        hinweise.append("übersprungen ohne Artikelnummer: " + ", ".join(daten.uebersprungen))
    if rueckmeldung != "keine":
        verlauf = ([f"POS-Connector {connector}"] if connector else []) \
            + (["vom Center gesendet"] if auftrag else []) + hinweise
        ereignisse.erfasse(db, "fremdkasse_uebergeben", text="; ".join(verlauf)[:500], **bezug)
    db.commit()
    text = f"An die Fremdkasse übergeben{': ' + '; '.join(hinweise) if hinweise else ''}"
    logger.info("POS-Connector: %s %s %s", daten.art, daten.vorgang_id, text)
    return text
