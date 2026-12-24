from pydantic import BaseModel, Field, ConfigDict
from typing import Optional

from app.schemas.posconnector import Artikelnummer

class SkiServicePreiseBase(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    service: str = Field(alias="Service", max_length=100)
    preis: int = Field(alias="Preis")
    bindung: Optional[bool] = Field(default=None, alias="Bindung")
    # Artikelnummer in der Fremdkasse (POS-Connector)
    artikelnummer: Artikelnummer = Field(default=None, alias="Artikelnummer")
    # Kein Service (nur Bindungscheck): Preis ist immer 0
    kein_service: bool = Field(default=False, alias="KeinService")


class SkiServicePreiseSchema(SkiServicePreiseBase):
    id: int
    archiviert: bool = Field(default=False, alias="Archiviert")
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

class SkiServicePreisUpdate(BaseModel):
    """Nachträgliches Ändern eines Service. Bindung wird nur über /bindungsservice gesetzt."""
    model_config = ConfigDict(populate_by_name=True)

    service: Optional[str] = Field(default=None, alias="Service", min_length=1, max_length=100)
    preis: Optional[int] = Field(default=None, alias="Preis", ge=0)
    # Leer bzw. null entfernt die Zuordnung
    artikelnummer: Artikelnummer = Field(default=None, alias="Artikelnummer")
    # Kein Service (nur Bindungscheck): setzt den Preis auf 0
    kein_service: Optional[bool] = Field(default=None, alias="KeinService")


class SkiServicePreisArchivieren(BaseModel):
    """Archivieren oder wiederherstellen."""
    Archiviert: bool


class SkiServicePreisVerwendung(BaseModel):
    """Wie viele Ski mit der Leistung verknüpft sind: als Service und als Bindungscheck."""
    Skis: int
    Bindungen: int
