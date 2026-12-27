"""
Begrenzt, wie viele Anfragen gleichzeitig bearbeitet werden. Alle weiteren warten der Reihe nach.

Ohne Grenze kann die API unter Last ganz stehen bleiben: Alle Threads warten auf eine Datenbankverbindung,
während die Anfragen, die eine haben, auf einen Thread warten, um sie zurückzugeben.
Deshalb muss gelten (siehe auch app/db/session.py):
- GLEICHZEITIG < 40 (Threads im Pool von Starlette)
- 2 * GLEICHZEITIG <= Verbindungen im Pool, denn eine Anfrage braucht höchstens zwei zur selben Zeit
  (die eigene Sitzung und kurz eine zweite, z.B. für Einstellungen oder das Mail-Protokoll)
"""
import asyncio
import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

GLEICHZEITIG = 30
# So lange wartet eine Anfrage auf einen freien Platz, danach 503
WARTEZEIT_SEKUNDEN = 15

# Lange offene Verbindungen, die keine Datenbankverbindung halten, und die reine Lebenszeichen-Route.
# Sie dürfen keinen Platz belegen
_OHNE_GRENZE = ("/api/v1/event/connect/", "/api/v1/posconnector/warten", "/api/v1/health/version")


class AuslastungBegrenzen:
    def __init__(self, app: ASGIApp, gleichzeitig: int = GLEICHZEITIG, wartezeit: float = WARTEZEIT_SEKUNDEN):
        self.app = app
        self.wartezeit = wartezeit
        self._plaetze = asyncio.Semaphore(gleichzeitig)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(_OHNE_GRENZE):
            await self.app(scope, receive, send)
            return
        try:
            async with asyncio.timeout(self.wartezeit):
                await self._plaetze.acquire()
        except TimeoutError:
            logger.warning("Überlastet: %s %s nach %s s abgewiesen", scope["method"], scope["path"], self.wartezeit)
            antwort = JSONResponse(status_code=503, headers={"Retry-After": "5"},
                                   content={"detail": "Der Server ist gerade überlastet. Bitte gleich noch einmal versuchen."})
            await antwort(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self._plaetze.release()
