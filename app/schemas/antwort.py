"""Gemeinsame Antwortmodelle, die viele Routen verwenden."""
from typing import Optional

from pydantic import BaseModel


class Erfolg(BaseModel):
    """Antwort von Lösch- und Aktionsrouten ohne weitere Daten."""
    success: bool = True


class Meldung(BaseModel):
    """Ergebnis mit Text für die Anzeige, z.B. beim Drucken oder Testen."""
    success: bool
    message: str


class ZuweisungErgebnis(BaseModel):
    """Ergebnis beim Anlegen oder Aufheben einer Quittungszuweisung."""
    erfolgreich: bool
    quittung_id: Optional[int] = None
