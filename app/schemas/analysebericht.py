"""
PDF einer Analyse: Das Center schickt, was es gerade zeigt, die API zeichnet es nur.
So stimmen die Zahlen mit dem Bildschirm überein. Es kommen nur Zahlen und Texte an, kein HTML oder SVG.
"""
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(max_length=500)]
Wert = Annotated[float, Field(allow_inf_nan=False)]
Format = Literal["euro", "zahl", "komma", "komma1", "prozent"]
# --serie-1 … --serie-8 im Center, 0 = grau
Farbe = Annotated[int, Field(ge=0, le=8)]


class BerichtReihe(BaseModel):
    name: Text
    farbe: Farbe


class BerichtGruppe(BaseModel):
    titel: Text
    # Ein Wert je Reihe
    werte: list[Optional[Wert]] = Field(max_length=8)


class ReihenBild(BaseModel):
    art: Literal["reihen"]
    typ: Literal["saeulen", "balken", "gestapelt", "linie"]
    format: Format
    reihen: list[BerichtReihe] = Field(min_length=1, max_length=8)
    gruppen: list[BerichtGruppe] = Field(max_length=120)
    # Teilstriche der Werteachse
    skala: list[Wert] = Field(min_length=2, max_length=30)
    # Viele Wochen: nicht jede beschriften
    zeitachse: bool = False

    @model_validator(mode="after")
    def _passt_zusammen(self):
        if any(b <= a for a, b in zip(self.skala, self.skala[1:])):
            raise ValueError("Die Skala muss ansteigen")
        if any(len(g.werte) != len(self.reihen) for g in self.gruppen):
            raise ValueError("Jede Gruppe braucht einen Wert je Reihe")
        return self


class KreisStueck(BaseModel):
    name: Text
    wert: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    farbe: Farbe


class KreisBild(BaseModel):
    art: Literal["kreis"]
    format: Format
    stuecke: list[KreisStueck] = Field(max_length=8)


class BerichtZelle(BaseModel):
    text: Text
    # Zweite Zeile, z.B. die Veränderung zur Vorsaison
    zusatz: Text = ""
    # Farbe der Veränderung
    ton: Optional[Literal["gut", "schlecht"]] = None


class BerichtKachel(BerichtZelle):
    titel: Text
    veraenderung: Text = ""


class KachelnTeil(BaseModel):
    art: Literal["kacheln"]
    kacheln: list[BerichtKachel] = Field(max_length=20)


class TabellenZeile(BaseModel):
    titel: Text
    # Einzug
    ebene: int = Field(default=0, ge=0, le=3)
    fett: bool = False
    zellen: list[BerichtZelle] = Field(max_length=1000)


class TabelleTeil(BaseModel):
    art: Literal["tabelle"]
    titel: Text
    kopf: list[Text] = Field(max_length=1000)
    # Überschrift über je gleich vielen Spalten, leer = keine
    gruppen: list[Text] = Field(default=[], max_length=100)
    zeilen: list[TabellenZeile] = Field(max_length=1100)

    @model_validator(mode="after")
    def _passt_zusammen(self):
        if any(len(z.zellen) != len(self.kopf) for z in self.zeilen):
            raise ValueError("Jede Zeile braucht eine Zelle je Spalte")
        if self.gruppen and (not self.kopf or len(self.kopf) % len(self.gruppen)):
            raise ValueError("Die Gruppen passen nicht zu den Spalten")
        return self


class TextTeil(BaseModel):
    art: Literal["text"]
    text: Text


Teil = Annotated[ReihenBild | KreisBild | KachelnTeil | TabelleTeil | TextTeil, Field(discriminator="art")]


class BerichtSeite(BaseModel):
    """Eine Saison, im Expertenmodus die ganze Auswertung (ohne Titel)."""
    titel: Text = ""
    farbe: Farbe = 0
    teile: list[Teil] = Field(max_length=5)


class BerichtAbschnitt(BaseModel):
    titel: Text = ""
    # Eine über die ganze Breite oder zwei nebeneinander
    seiten: list[BerichtSeite] = Field(min_length=1, max_length=2)
    hinweise: list[Text] = Field(default=[], max_length=5)


class AnalyseBericht(BaseModel):
    art: Literal["saisonvergleich", "analyse"]
    # Für den Dateinamen
    saisons: list[Text] = Field(default=[], max_length=100)
    titel: Text
    # Zeilen unter dem Titel: Saisons, Stichtag, Filter ...
    angaben: list[Annotated[str, StringConstraints(max_length=20000)]] = Field(default=[], max_length=10)
    abschnitte: list[BerichtAbschnitt] = Field(max_length=10)
    fussnote: Annotated[str, StringConstraints(max_length=2000)] = ""
