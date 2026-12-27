"""PDF einer Analyse aus dem, was das Center gerade zeigt (schemas/analysebericht.py)."""
import re
from dataclasses import dataclass
from datetime import date

from fastapi.templating import Jinja2Templates
from weasyprint import HTML

from app.schemas.analysebericht import AnalyseBericht, BerichtAbschnitt, TabelleTeil
from app.services import einstellungen
from app.utils.diagrammsvg import FARBEN, kreis_svg, reihen_svg, wert_text
from app.utils.formate import datum

templates = Jinja2Templates(directory="app/templates")

# A4 quer abzüglich der Ränder, in CSS-Pixeln
BREITE = 1016
_HAELFTE = 490
_TITELSPALTE = 190
# Größere Tabellen brauchen zu lange und liest auf Papier niemand mehr
MAX_ZELLEN = 6000


class BerichtFehler(ValueError):
    """Der Bericht lässt sich nicht als PDF ausgeben, der Text ist für die Oberfläche."""


@dataclass
class Block:
    """Spalten einer Tabelle, die nebeneinander auf die Seite passen."""
    von: int
    bis: int
    # (Überschrift, Anzahl Spalten)
    gruppen: list[tuple[str, int]]


def _bloecke(tabelle: TabelleTeil) -> list[Block]:
    """Spalten auf mehrere Blöcke verteilen, eine Gruppe (z.B. eine Saison) bleibt zusammen, wenn sie allein Platz hat."""
    platz = BREITE - _TITELSPALTE
    texte = [[kopf, *(t for z in tabelle.zeilen for t in (z.zellen[nr].text, z.zellen[nr].zusatz))] for nr, kopf in enumerate(tabelle.kopf)]
    breiten = [max(map(len, spalte)) * 5.6 + 14 for spalte in texte]
    je_gruppe = len(tabelle.kopf) // len(tabelle.gruppen) if tabelle.gruppen else 1
    for nr, titel in enumerate(tabelle.gruppen):
        # Eine lange Überschrift braucht den Platz auch
        breiten[nr * je_gruppe] += max(0, min(len(titel), 40) * 5.6 + 14 - sum(breiten[nr * je_gruppe:(nr + 1) * je_gruppe]))
    schritte = [list(range(ab, ab + je_gruppe)) for ab in range(0, len(tabelle.kopf), je_gruppe)]
    if any(sum(breiten[nr] for nr in schritt) > platz for schritt in schritte):
        schritte = [[nr] for nr in range(len(tabelle.kopf))]

    grenzen: list[list[int]] = []
    belegt = 0.0
    for schritt in schritte:
        braucht = sum(breiten[nr] for nr in schritt)
        if not grenzen or belegt + braucht > platz:
            grenzen.append([schritt[0], schritt[0]])
            belegt = 0
        grenzen[-1][1] = schritt[-1] + 1
        belegt += braucht

    def gruppen(von: int, bis: int) -> list[tuple[str, int]]:
        ergebnis: list[tuple[str, int]] = []
        letzte = -1
        for nr in range(von, bis):
            if nr // je_gruppe == letzte:
                ergebnis[-1] = (ergebnis[-1][0], ergebnis[-1][1] + 1)
            else:
                letzte = nr // je_gruppe
                ergebnis.append((tabelle.gruppen[letzte], 1))
        return ergebnis

    return [Block(von, bis, gruppen(von, bis) if tabelle.gruppen else []) for von, bis in grenzen] or [Block(0, 0, [])]


def _doppelt(abschnitt: BerichtAbschnitt) -> bool:
    """Zwei Tabellen mit denselben Zeilen werden eine, sonst ließe sie sich nicht sauber auf Seiten umbrechen."""
    tabellen = [s.teile[0] for s in abschnitt.seiten if len(s.teile) == 1 and isinstance(s.teile[0], TabelleTeil)]
    return len(tabellen) == 2 and [z.titel for z in tabellen[0].zeilen] == [z.titel for z in tabellen[1].zeilen]


def _nichts_nachladen(url: str, *_, **__):
    raise ValueError(f"Der Bericht lädt nichts nach: {url}")


def dateiname(art: str, saisons: list[str], endung: str) -> str:
    namen = [re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-") for s in saisons]
    # Viele Saisons machen den Namen unlesbar
    return "_".join([art, *(n for n in namen if n and len(namen) <= 3), date.today().isoformat()]) + f".{endung}"


def als_pdf(bericht: AnalyseBericht) -> bytes:
    zellen = sum(len(t.zeilen) * (len(t.kopf) + 1) for a in bericht.abschnitte for s in a.seiten for t in s.teile if isinstance(t, TabelleTeil))
    if zellen > MAX_ZELLEN:
        raise BerichtFehler("Die Tabelle ist für ein PDF zu groß. Bitte filtern, weniger Felder wählen oder nach Excel exportieren.")
    firma = {feld: einstellungen.hole(f"FIRMA_{feld.upper()}") for feld in ("name", "strasse", "ort", "telefon", "email")}
    html = templates.get_template("analysebericht.html").render(
        bericht=bericht, firma=firma, heute=datum(date.today()), farben=FARBEN, breite=BREITE, haelfte=_HAELFTE,
        reihen_svg=reihen_svg, kreis_svg=kreis_svg, wert_text=wert_text, bloecke=_bloecke, doppelt=_doppelt,
    )
    return HTML(string=html, url_fetcher=_nichts_nachladen).write_pdf()
