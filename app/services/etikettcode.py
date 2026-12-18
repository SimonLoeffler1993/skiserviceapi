"""
Inhalt der Codes auf Skiservice- und Verleih-Etiketten, als QR-Code oder Barcode (Einstellung LABEL_CODE).

QR-Code: URL zur Ansicht im Center, der Host spielt beim Lesen keine Rolle
- Service: <HOST>/skiservice/anzeigen/<auftrag>?ski=<ski>
- Verleih: <HOST>/saisonverleih/anzeigen/<verleih>?material=<material>

Barcode (Code 128): kurzer Code, weil eine URL als Strichcode nicht auf das Etikett passt
- Service: SKS-<auftrag>-<ski>
- Verleih: SKV-<verleih>-<material>

Gelesen werden immer beide Formate, damit alte Etiketten nach dem Umstellen gültig bleiben.
Der POS-Connector (Leser) erkennt dieselben Formate, siehe pos-conector/src/leser/connector.cpp.
"""
import re
from dataclasses import dataclass
from typing import Literal, Optional
from urllib.parse import parse_qs, urlparse

from app.services import einstellungen

KURZ_PRAEFIX = {"service": "SKS", "verleih": "SKV"}
KURZ_MUSTER = re.compile(r"^SK([SV])-(\d+)(?:-(\d+))?$", re.IGNORECASE)


@dataclass
class Etikett:
    art: Literal["service", "verleih"]
    # Auftrag bzw. Verleih
    id: int
    # Ski bzw. Materialzeile, fehlt bei alten Etiketten
    position_id: Optional[int]


def ist_barcode() -> bool:
    return einstellungen.hole("LABEL_CODE") == "barcode"


def _host() -> str:
    return einstellungen.hole("HOST").rstrip("/")


def _code(art: Literal["service", "verleih"], vorgang_id: int, position_id: int) -> str:
    if ist_barcode():
        return f"{KURZ_PRAEFIX[art]}-{vorgang_id}-{position_id}"
    if art == "service":
        return f"{_host()}/skiservice/anzeigen/{vorgang_id}?ski={position_id}"
    return f"{_host()}/saisonverleih/anzeigen/{vorgang_id}?material={position_id}"


def service_code(auftrag_id: int, ski_id: int) -> str:
    """Code für das Etikett eines Service-Skis (bzw. des Schuhs dazu)."""
    return _code("service", auftrag_id, ski_id)


def verleih_code(verleih_id: int, material_id: int) -> str:
    """Code für das Etikett einer Verleih-Materialzeile."""
    return _code("verleih", verleih_id, material_id)


def _zahl(wert: Optional[str]) -> Optional[int]:
    return int(wert) if wert and wert.isdigit() else None


def etikett_lesen(code: str) -> Optional[Etikett]:
    """Erkennt Service- und Verleih-Etiketten, als URL (QR-Code) oder Kurzcode (Barcode)."""
    text = code.strip()
    kurz = KURZ_MUSTER.match(text)
    if kurz:
        art = "service" if kurz.group(1).upper() == "S" else "verleih"
        return Etikett(art, int(kurz.group(2)), _zahl(kurz.group(3)))

    url = urlparse(text)
    teile = [teil for teil in url.path.split("/") if teil]
    if len(teile) < 3 or teile[-2] != "anzeigen" or _zahl(teile[-1]) is None:
        return None
    query = parse_qs(url.query)
    if teile[-3] == "skiservice":
        return Etikett("service", int(teile[-1]), _zahl(query.get("ski", [None])[0]))
    if teile[-3] == "saisonverleih":
        return Etikett("verleih", int(teile[-1]), _zahl(query.get("material", [None])[0]))
    return None
