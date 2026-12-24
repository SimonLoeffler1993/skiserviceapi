from typing import Literal, Optional

from pydantic import BaseModel


class HealthAntwort(BaseModel):
    status: Literal["ok", "fehler"]
    datenbank: bool


class VersionAntwort(BaseModel):
    """Installierte Version der API, commit nur bei Images aus GitHub Actions."""
    version: str
    commit: Optional[str] = None


class MeldenAntwort(HealthAntwort):
    """Antwort an den Scanner auf /melden. update steht nur drin (true), wenn im Center ein Update angestoßen wurde."""
    update: Optional[bool] = None
