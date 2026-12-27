"""Diagramme der Analysen als SVG für das PDF, im Aussehen wie im Center (ReihenDiagramm.tsx, KreisDiagramm.tsx)."""
from decimal import ROUND_HALF_UP, Decimal
from math import ceil, cos, pi, sin

from markupsafe import Markup, escape

from app.schemas.analysebericht import KreisBild, ReihenBild

# Heller Modus aus dem Center (globals.css --serie-1 … --serie-8), 0 = "Übrige"
FARBEN = ("#737373", "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")

_GRAU = "#666"
_RASTER = "#e5e5e5"
_SCHRIFT = 9
# Mehr Höhe hat eine Seite im Querformat neben Überschrift und Legende nicht
_MAX_HOEHE = 520


def wert_text(wert: float | None, format: str, achse: bool = False) -> str:
    """Wie wertText und achsenText im Center (format.ts)."""
    if wert is None:
        return "–"
    zahl = Decimal(str(wert)) * (100 if format == "prozent" else 1)
    stellen = {"euro": 0 if achse else 2, "zahl": 3, "komma": 3 if achse else 2, "komma1": 3 if achse else 1, "prozent": 1}[format]
    text = f"{zahl.quantize(Decimal(1).scaleb(-stellen), ROUND_HALF_UP):,f}"
    if stellen and (format in ("zahl", "prozent") or achse):
        text = text.rstrip("0").rstrip(".")
    text = text.replace(",", "X").replace(".", ",").replace("X", ".")
    if text == "-0":
        text = "0"
    return text + {"euro": "\u00a0€", "prozent": "\u00a0%"}.get(format, "")


def _breite(text: str, groesse: float = _SCHRIFT) -> float:
    return len(text) * groesse * 0.62


def _kurz(text: str, laenge: int) -> str:
    return text if len(text) <= laenge else text[:laenge - 1] + "…"


def _text(x: float, y: float, text: str, anker: str = "middle", dreh: bool = False, farbe: str = _GRAU, groesse: float = _SCHRIFT) -> str:
    drehung = f' transform="rotate(-35 {x:.1f} {y:.1f})"' if dreh else ""
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anker}" font-size="{groesse}" fill="{farbe}"{drehung}>{escape(text)}</text>'


def _strich(x1: float, y1: float, x2: float, y2: float) -> str:
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{_RASTER}" stroke-width="1"/>'


def _rechteck(x: float, y: float, b: float, h: float, farbe: str, rand: bool = False) -> str:
    # Schmaler weißer Rand trennt die Teile eines Stapels
    extra = ' stroke="#fff" stroke-width="1"' if rand else ""
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(b, 0):.2f}" height="{max(h, 0):.2f}" fill="{farbe}"{extra}/>'


def _svg(breite: float, hoehe: float, teile: list[str]) -> Markup:
    return Markup(f'<svg xmlns="http://www.w3.org/2000/svg" width="{breite:.0f}" height="{hoehe:.0f}" '
                  f'viewBox="0 0 {breite:.0f} {hoehe:.0f}" font-family="DejaVu Sans, Arial, sans-serif">{"".join(teile)}</svg>')


def _abschnitte(werte: list[float | None], gestapelt: bool, null: float) -> list[tuple[int, float, float]]:
    """(Reihe, von, bis) je Wert. Im Stapel liegen negative Werte unter der Nulllinie."""
    oben = unten = 0.0
    ergebnis = []
    for nr, wert in enumerate(werte):
        if wert is None:
            continue
        if not gestapelt:
            ergebnis.append((nr, null, wert))
        elif wert >= 0:
            ergebnis.append((nr, oben, oben + wert))
            oben += wert
        else:
            ergebnis.append((nr, unten, unten + wert))
            unten += wert
    return ergebnis


def reihen_svg(bild: ReihenBild, breite: float) -> list[Markup]:
    """Ein Bild; waagerechte Balken verteilen sich auf mehrere, wenn sie nicht auf eine Seite passen."""
    if bild.typ != "balken":
        return [_stehend(bild, breite)]
    zeile = 10 + len(bild.reihen) * 13
    je_bild = max(1, int((_MAX_HOEHE - 30) // zeile))
    return [_balken(bild, breite, zeile, ab, min(ab + je_bild, len(bild.gruppen))) for ab in range(0, max(1, len(bild.gruppen)), je_bild)]


def _balken(bild: ReihenBild, breite: float, zeile: float, ab: int, bis: int) -> Markup:
    unten, oben = bild.skala[0], bild.skala[-1]
    werte = [[wert_text(w, bild.format) for w in g.werte] for g in bild.gruppen[ab:bis]]
    links = min(150.0, max((_breite(_kurz(g.titel, 26)) for g in bild.gruppen), default=0) + 10)
    rechts = max((_breite(t, 8) for zeilen in werte for t in zeilen), default=0) + 12
    flaeche = breite - links - rechts
    hoehe = (bis - ab) * zeile + 24
    x = lambda wert: links + flaeche * (min(oben, max(unten, wert)) - unten) / (oben - unten)
    teile = []
    for strich in bild.skala:
        teile += [_strich(x(strich), 0, x(strich), hoehe - 20), _text(x(strich), hoehe - 7, wert_text(strich, bild.format, achse=True))]
    null = max(unten, min(oben, 0))
    for nr, gruppe in enumerate(bild.gruppen[ab:bis]):
        y0 = nr * zeile + 5
        teile.append(_text(links - 6, y0 + (zeile - 10) / 2 + 3, _kurz(gruppe.titel, 26), "end"))
        for reihe, von, wert in _abschnitte(gruppe.werte, False, null):
            y = y0 + reihe * 13
            a, b = sorted((x(von), x(wert)))
            teile += [_rechteck(a, y + 1, b - a, 11, FARBEN[bild.reihen[reihe].farbe]), _text(b + 4, y + 9.5, werte[nr][reihe], "start", farbe="#333", groesse=8)]
    return _svg(breite, hoehe, teile)


def _stehend(bild: ReihenBild, breite: float) -> Markup:
    unten, oben = bild.skala[0], bild.skala[-1]
    achse = [wert_text(s, bild.format, achse=True) for s in bild.skala]
    links = max(map(_breite, achse)) + 10
    flaeche = breite - links - 12
    anzahl = max(1, len(bild.gruppen))
    band = flaeche / anzahl
    titel = [_kurz(g.titel, 18) for g in bild.gruppen]
    schraeg = not bild.zeitachse and max(map(_breite, titel), default=0) + 4 > band
    if schraeg:
        # Der erste schräge Titel ragt nach links über seine Säule hinaus
        links = max(links, _breite(titel[0]) * 0.82 - band / 2)
        flaeche = breite - links - 12
        band = flaeche / anzahl
    fuss = max(map(_breite, titel)) * 0.6 + 16 if schraeg else 22
    kopf, innen = 16, 180
    hoehe = kopf + innen + fuss
    y = lambda wert: kopf + innen * (oben - min(oben, max(unten, wert))) / (oben - unten)
    mitte = lambda nr: links + band * (nr + 0.5)

    teile = []
    for strich, text in zip(bild.skala, achse):
        teile += [_strich(links, y(strich), breite - 12, y(strich)), _text(links - 6, y(strich) + 3, text, "end")]
    schritt = max(1, ceil((max(map(_breite, titel), default=0) + 8) / band)) if bild.zeitachse else 1
    for nr, text in enumerate(titel):
        # Die letzte Woche immer, davor keine, die mit ihr zusammenstößt
        if nr == anzahl - 1 or (nr % schritt == 0 and anzahl - 1 - nr >= schritt):
            teile.append(_text(mitte(nr) + (3 if schraeg else 0), kopf + innen + 14, text, "end" if schraeg else "middle", schraeg))

    if bild.typ == "linie":
        for reihe, info in enumerate(bild.reihen):
            teile += _linie([(mitte(nr), None if g.werte[reihe] is None else y(g.werte[reihe])) for nr, g in enumerate(bild.gruppen)],
                            FARBEN[info.farbe], punkte=not bild.zeitachse)
        return _svg(breite, hoehe, teile)

    gestapelt = bild.typ == "gestapelt"
    je_gruppe = 1 if gestapelt else len(bild.reihen)
    luecke = 0 if bild.zeitachse or gestapelt else min(2, band * 0.05)
    saeule = min(64 if gestapelt else 36, (band * (0.88 if bild.zeitachse else 0.8) - luecke * (je_gruppe - 1)) / je_gruppe)
    null = max(unten, min(oben, 0))
    # Auf Papier gibt es keinen Tooltip: Werte über die Säulen, wenn alle Platz haben
    beschriftet = je_gruppe == 1 and not gestapelt and all(_breite(wert_text(g.werte[0], bild.format), 8) < band - 2 for g in bild.gruppen)
    for nr, gruppe in enumerate(bild.gruppen):
        anfang = mitte(nr) - (saeule * je_gruppe + luecke * (je_gruppe - 1)) / 2
        for reihe, von, wert in _abschnitte(gruppe.werte, gestapelt, null):
            x = anfang + (0 if gestapelt else reihe * (saeule + luecke))
            a, b = sorted((y(von), y(wert)))
            teile.append(_rechteck(x, a, saeule, b - a, FARBEN[bild.reihen[reihe].farbe], rand=gestapelt))
            if beschriftet:
                teile.append(_text(mitte(nr), (a - 4) if wert >= 0 else b + 9, wert_text(wert, bild.format), farbe="#333", groesse=8))
    return _svg(breite, hoehe, teile)


def _linie(punkte_: list[tuple[float, float | None]], farbe: str, punkte: bool) -> list[str]:
    """Fehlende Werte unterbrechen die Linie, einzelne Werte sind ein Punkt."""
    stuecke: list[list[tuple[float, float]]] = [[]]
    for x, y in punkte_:
        if y is None:
            stuecke.append([])
        else:
            stuecke[-1].append((x, y))
    teile = []
    for stueck in stuecke:
        if len(stueck) > 1:
            teile.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in stueck)}" fill="none" stroke="{farbe}" stroke-width="2" stroke-linejoin="round"/>')
        if punkte or len(stueck) == 1:
            teile += [f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5" fill="{farbe}"/>' for x, y in stueck]
    return teile


def kreis_svg(bild: KreisBild) -> Markup:
    """Nur der Kreis, Beträge und Anteile stehen in der Legende der Vorlage."""
    summe = sum(s.wert for s in bild.stuecke)
    r = 85.0
    teile, winkel = [], 0.0
    for stueck in bild.stuecke:
        anteil = stueck.wert / summe if summe else 0
        farbe = FARBEN[stueck.farbe]
        if anteil <= 0:
            continue
        if anteil > 0.9999:
            teile.append(f'<circle cx="90" cy="90" r="{r}" fill="{farbe}"/>')
            break
        # Beginnt oben, im Uhrzeigersinn
        ecken = [(90 + r * sin(w), 90 - r * cos(w)) for w in (2 * pi * winkel, 2 * pi * (winkel + anteil))]
        teile.append(f'<path d="M90 90 L{ecken[0][0]:.2f} {ecken[0][1]:.2f} A{r} {r} 0 {int(anteil > 0.5)} 1 {ecken[1][0]:.2f} {ecken[1][1]:.2f} Z" '
                     f'fill="{farbe}" stroke="#fff" stroke-width="1.5"/>')
        winkel += anteil
    return _svg(180, 180, teile)
