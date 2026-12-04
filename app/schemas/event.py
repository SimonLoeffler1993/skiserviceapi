from typing import Optional

from pydantic import BaseModel


class TerminalListe(BaseModel):
    terminals: list[str]
    # Verbundene Terminals ohne Geräteschlüssel (nur während der Übergangszeit möglich)
    ohne_schluessel: list[str]


class TerminalSendeStatus(BaseModel):
    """Ergebnis beim Senden an ein Kundenterminal; terminal / kunde_id nur, wenn es um sie geht."""
    status: str
    terminal: Optional[str] = None
    kunde_id: Optional[int] = None
