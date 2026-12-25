import asyncio

from fastapi import WebSocket, WebSocketDisconnect

from app.schemas.scanner import ScannerWebSocketMessage

# Ein hängendes Tablet darf die Anfrage, die den Broadcast auslöst, nicht aufhalten
SENDEN_SEKUNDEN = 5

class SkiScannerGUIManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def verbinden(self, websocket: WebSocket):
        await websocket.accept()
        self.active.append(websocket)

    async def trennen(self, websocket: WebSocket):
        if websocket in self.active:
            self.active.remove(websocket)

    async def sende_nachricht_broadcast(self, message: str):
        await asyncio.gather(*[self._sende(ws, ws.send_text(message)) for ws in list(self.active)])

    async def sende_data_broadcast(self, data: ScannerWebSocketMessage):
        inhalt = data.model_dump(mode="json")
        await asyncio.gather(*[self._sende(ws, ws.send_json(inhalt)) for ws in list(self.active)])

    async def _sende(self, websocket: WebSocket, senden):
        try:
            async with asyncio.timeout(SENDEN_SEKUNDEN):
                await senden
        except (WebSocketDisconnect, RuntimeError):
            # Verbindung bereits geschlossen
            await self.trennen(websocket)
        except TimeoutError:
            # Hängt: schließen, damit das Center die Verbindung neu aufbaut
            await self.trennen(websocket)
            try:
                async with asyncio.timeout(1):
                    await websocket.close(code=1011)
            except (TimeoutError, WebSocketDisconnect, RuntimeError):
                pass


# Globale Instanz erstellen
scanner_gui_manager = SkiScannerGUIManager()