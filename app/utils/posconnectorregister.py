"""
Merkt sich, wann sich jeder POS-Connector („Leser“) zuletzt gemeldet hat (alle 30 s).
Liegt nur im Arbeitsspeicher, die API muss daher mit einem Worker laufen.
"""
from datetime import datetime, timedelta, timezone
from threading import Lock

from app.schemas.posconnector import PosConnectorGeraet, PosConnectorMeldung

VERBUNDEN_ZEITRAUM = timedelta(seconds=75)
VERGESSEN_NACH = timedelta(hours=24)


class PosConnectorRegister:
    def __init__(self):
        self._geraete: dict[str, PosConnectorGeraet] = {}
        self._sperre = Lock()

    def melden(self, meldung: PosConnectorMeldung, schluessel: str | None = None) -> None:
        with self._sperre:
            self._geraete[meldung.name] = PosConnectorGeraet(
                **meldung.model_dump(), zuletzt=datetime.now(timezone.utc), verbunden=True, schluessel=schluessel,
            )

    def liste(self) -> list[PosConnectorGeraet]:
        jetzt = datetime.now(timezone.utc)
        with self._sperre:
            for name in [n for n, g in self._geraete.items() if jetzt - g.zuletzt >= VERGESSEN_NACH]:
                del self._geraete[name]
            return [
                g.model_copy(update={"verbunden": jetzt - g.zuletzt < VERBUNDEN_ZEITRAUM})
                for g in sorted(self._geraete.values(), key=lambda g: g.name.casefold())
            ]


posconnector_register = PosConnectorRegister()
