"""
Merkt sich, wann sich jeder POS-Connector („Leser“) zuletzt gemeldet hat (alle 30 s), ob im Center ein
Firmware-Update für ihn angestoßen wurde und welche Registrierungs-Tokens noch zu übergeben sind.
Liegt nur im Arbeitsspeicher, die API muss daher mit einem Worker laufen.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock

from app.schemas.posconnector import PosConnectorGeraet, PosConnectorMeldung

VERBUNDEN_ZEITRAUM = timedelta(seconds=75)
VERGESSEN_NACH = timedelta(hours=24)
# So lange wartet ein Registrierungs-Token auf die nächste Meldung des Lesers
UEBERGABE_FRIST = timedelta(minutes=10)


class PosConnectorUnbekannt(Exception):
    pass


class UpdateNichtMoeglich(Exception):
    pass


class NochVerbunden(Exception):
    pass


def kennung_von(meldung: PosConnectorMeldung) -> str:
    """Eindeutig je Gerät: die Chip-ID, bei älterer Firmware ohne Chip-ID der Name."""
    return meldung.chip_id.upper() if meldung.chip_id else f"name:{meldung.name}"


@dataclass
class _Uebergabe:
    token: str
    # Absender der Meldung, die im Center registriert wurde: nur von dort wird das Token übergeben
    quelle: str | None
    bis: datetime
    ausgeliefert: bool = False


class PosConnectorRegister:
    def __init__(self):
        self._geraete: dict[str, PosConnectorGeraet] = {}
        # Absender-Adresse (request.client.host) der letzten Meldung je Kennung
        self._quellen: dict[str, str | None] = {}
        self._update_offen: set[str] = set()
        # Chip-ID -> noch zu übergebendes bzw. noch nicht bestätigtes Token
        self._uebergaben: dict[str, _Uebergabe] = {}
        self._sperre = Lock()

    def melden(self, meldung: PosConnectorMeldung, health_check: bool = False, schluessel: str | None = None,
               quelle: str | None = None) -> bool:
        """Trägt die Meldung ein. True = der Leser soll jetzt ein Update starten (einmal je Anforderung)."""
        kennung = kennung_von(meldung)
        with self._sperre:
            bisher = self._geraete.get(kennung)
            angefordert = bisher.update_angefordert if bisher else None
            update_starten = False
            if health_check:
                if kennung in self._update_offen:
                    self._update_offen.discard(kennung)
                    update_starten = True
                elif angefordert is not None and (
                    meldung.update_status
                    or (bisher is not None and (meldung.firmware != bisher.firmware
                                                or meldung.tipper_firmware != bisher.tipper_firmware))
                ):
                    # Der Leser hat reagiert: ab jetzt zählt sein eigener Stand
                    angefordert = None
            self._geraete[kennung] = PosConnectorGeraet(
                **meldung.model_dump(), kennung=kennung, zuletzt=datetime.now(timezone.utc), verbunden=True,
                schluessel=schluessel, update_angefordert=angefordert,
            )
            self._quellen[kennung] = quelle
            return update_starten

    def update_anfordern(self, kennung: str) -> PosConnectorGeraet:
        with self._sperre:
            jetzt = datetime.now(timezone.utc)
            geraet = self._geraete.get(kennung)
            if geraet is None:
                raise PosConnectorUnbekannt(kennung)
            if jetzt - geraet.zuletzt >= VERBUNDEN_ZEITRAUM:
                raise UpdateNichtMoeglich("Der POS-Connector ist nicht verbunden.")
            if not geraet.update_faehig:
                raise UpdateNichtMoeglich(
                    "Die Firmware dieses POS-Connectors kann sich noch nicht selbst aktualisieren. "
                    "Bitte einmalig über die Web-Oberfläche des Lesers aktualisieren."
                )
            if not geraet.tipper:
                raise UpdateNichtMoeglich(
                    "Der Tipper ist nicht bereit. Leser und Tipper werden zusammen aktualisiert, "
                    "bitte zuerst die Verbindung zur Fremdkasse prüfen."
                )
            geraet = geraet.model_copy(update={"update_angefordert": jetzt})
            self._geraete[kennung] = geraet
            self._update_offen.add(kennung)
            return geraet

    def gemeldet(self, kennung: str) -> PosConnectorGeraet | None:
        """Das Gerät, wenn es gerade verbunden ist."""
        with self._sperre:
            geraet = self._geraete.get(kennung)
            if geraet is None or datetime.now(timezone.utc) - geraet.zuletzt >= VERBUNDEN_ZEITRAUM:
                return None
            return geraet

    def entfernen(self, kennung: str) -> bool:
        """
        Vergisst ein getrenntes Gerät samt offenem Update und offener Token-Übergabe. False = war nicht bekannt.
        Verbundene Geräte nicht: sie wären mit der nächsten Meldung wieder da.
        """
        with self._sperre:
            geraet = self._geraete.get(kennung)
            if geraet is not None and datetime.now(timezone.utc) - geraet.zuletzt < VERBUNDEN_ZEITRAUM:
                raise NochVerbunden("Der POS-Connector ist noch verbunden. Bitte zuerst ausschalten.")
            self._geraete.pop(kennung, None)
            self._quellen.pop(kennung, None)
            self._update_offen.discard(kennung)
            self._uebergaben.pop(kennung, None)
            return geraet is not None

    # --- Registrierung -------------------------------------------------------

    def uebergabe_vormerken(self, chip_id: str, token: str) -> None:
        """Nach dem Registrieren im Center: das Token geht mit der nächsten Meldung von derselben Quelle an den Leser."""
        with self._sperre:
            self._uebergaben[chip_id] = _Uebergabe(
                token=token, quelle=self._quellen.get(chip_id), bis=datetime.now(timezone.utc) + UEBERGABE_FRIST,
            )

    def uebergabe_abholen(self, chip_id: str, quelle: str | None) -> str | None:
        """Token für den Leser, genau einmal und nur von der Quelle, deren Meldung registriert wurde."""
        with self._sperre:
            uebergabe = self._uebergaben.get(chip_id)
            if (uebergabe is None or uebergabe.ausgeliefert or uebergabe.quelle != quelle
                    or datetime.now(timezone.utc) > uebergabe.bis):
                return None
            uebergabe.ausgeliefert = True
            return uebergabe.token

    def uebergabe_offen(self, chip_id: str) -> bool:
        """
        Token wartet noch auf den Leser oder ist ausgeliefert, aber noch nicht bestätigt. Die Frist gilt für beides:
        ging die Antwort mit dem Token verloren, muss im Center erneut registriert werden können.
        """
        with self._sperre:
            uebergabe = self._uebergaben.get(chip_id)
            return uebergabe is not None and datetime.now(timezone.utc) <= uebergabe.bis

    def uebergabe_erledigt(self, chip_id: str) -> None:
        with self._sperre:
            self._uebergaben.pop(chip_id, None)

    def liste(self) -> list[PosConnectorGeraet]:
        jetzt = datetime.now(timezone.utc)
        with self._sperre:
            for kennung in [k for k, g in self._geraete.items() if jetzt - g.zuletzt >= VERGESSEN_NACH]:
                del self._geraete[kennung]
                self._quellen.pop(kennung, None)
                self._update_offen.discard(kennung)
            return [
                g.model_copy(update={"verbunden": jetzt - g.zuletzt < VERBUNDEN_ZEITRAUM})
                for g in self._geraete.values()
            ]


posconnector_register = PosConnectorRegister()
