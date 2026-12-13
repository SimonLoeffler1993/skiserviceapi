"""
Aus dem Center an einen POS-Connector gesendete Vorgänge. Der Leser holt sie per Long-Poll ab (/posconnector/warten)
und meldet danach das Ergebnis. Liegt nur im Arbeitsspeicher, die API muss daher mit einem Worker laufen.

Getippt wird in eine fremde Kasse, deshalb nie doppelt und nie verspätet:
- ausgeliefert wird höchstens einmal, wiederholt wird nie von selbst
- holt der Leser den Auftrag nicht rechtzeitig ab, verfällt er
- ohne Ergebnis gilt er als „unbekannt“, dann muss an der Kasse nachgesehen werden
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Literal
from uuid import uuid4

Stand = Literal["wartet", "gesendet", "eingegeben", "fehlgeschlagen", "abgelaufen", "unbekannt"]

# So lange darf der Leser bis zum Abholen brauchen (er wartet dauernd darauf)
ABHOLEN_FRIST = timedelta(seconds=10)
# So lange darf das Eingeben höchstens dauern, danach ist das Ergebnis unbekannt
EINGEBEN_FRIST = timedelta(minutes=3)
VERGESSEN_NACH = timedelta(hours=1)

TEXT_ABGELAUFEN = "Der POS-Connector hat den Vorgang nicht abgeholt. Es wurde nichts eingegeben."
TEXT_UNBEKANNT = "Keine Rückmeldung vom POS-Connector. Bitte an der Fremdkasse prüfen, was eingegeben wurde."


class AuftragLaeuft(Exception):
    pass


@dataclass(frozen=True)
class SendeAuftrag:
    chip_id: str
    art: Literal["service", "verleih"]
    vorgang_id: int
    # Wer gesendet hat, None ohne Anmeldung
    benutzer_id: int | None = None
    benutzer_name: str | None = None
    id: str = field(default_factory=lambda: uuid4().hex)
    stand: Stand = "wartet"
    meldung: str | None = None
    erstellt: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    gesendet: datetime | None = None

    @property
    def offen(self) -> bool:
        return self.stand in ("wartet", "gesendet")


class PosConnectorAuftraege:
    def __init__(self):
        self._auftraege: dict[str, SendeAuftrag] = {}
        # Je Connector zählt nur die neueste wartende Anfrage, eine ältere hängt an einer toten Verbindung
        self._wartende: dict[str, int] = {}
        self._sperre = Lock()

    def _aufraeumen(self) -> None:
        jetzt = datetime.now(timezone.utc)
        for id_, a in list(self._auftraege.items()):
            if a.stand == "wartet" and jetzt - a.erstellt > ABHOLEN_FRIST:
                self._auftraege[id_] = replace(a, stand="abgelaufen", meldung=TEXT_ABGELAUFEN)
            elif a.stand == "gesendet" and a.gesendet and jetzt - a.gesendet > EINGEBEN_FRIST:
                self._auftraege[id_] = replace(a, stand="unbekannt", meldung=TEXT_UNBEKANNT)
            elif jetzt - a.erstellt > VERGESSEN_NACH:
                del self._auftraege[id_]

    def senden(self, auftrag: SendeAuftrag) -> SendeAuftrag:
        with self._sperre:
            self._aufraeumen()
            if any(a.chip_id == auftrag.chip_id and a.offen for a in self._auftraege.values()):
                raise AuftragLaeuft("An diesen POS-Connector wird gerade schon ein Vorgang gesendet.")
            self._auftraege[auftrag.id] = auftrag
            return auftrag

    def hole(self, auftrag_id: str) -> SendeAuftrag | None:
        with self._sperre:
            self._aufraeumen()
            return self._auftraege.get(auftrag_id)

    # --- Leser ---------------------------------------------------------------

    def warten_beginnen(self, chip_id: str) -> int:
        """
        Neue wartende Anfrage des Lesers. Er wartet erst wieder, wenn er mit dem letzten Vorgang fertig ist:
        ein noch offener ist also verloren gegangen (Auslieferung oder Ergebnis).
        """
        with self._sperre:
            self._aufraeumen()
            for id_, a in self._auftraege.items():
                if a.chip_id == chip_id and a.stand == "gesendet":
                    self._auftraege[id_] = replace(a, stand="unbekannt", meldung=TEXT_UNBEKANNT)
            nummer = self._wartende.get(chip_id, 0) + 1
            self._wartende[chip_id] = nummer
            return nummer

    def ist_aktuell(self, chip_id: str, nummer: int) -> bool:
        with self._sperre:
            return self._wartende.get(chip_id) == nummer

    def abholen(self, chip_id: str, nummer: int) -> SendeAuftrag | None:
        """Wartender Auftrag für den Leser, genau einmal und nur für seine neueste Anfrage."""
        with self._sperre:
            if self._wartende.get(chip_id) != nummer:
                return None
            self._aufraeumen()
            for id_, a in self._auftraege.items():
                if a.chip_id == chip_id and a.stand == "wartet":
                    a = replace(a, stand="gesendet", gesendet=datetime.now(timezone.utc))
                    self._auftraege[id_] = a
                    return a
            return None

    def ergebnis(self, chip_id: str, auftrag_id: str, ok: bool, meldung: str | None) -> bool:
        """Ergebnis des Lesers, auch verspätet oder wiederholt. False = kein Auftrag dieses Connectors."""
        with self._sperre:
            a = self._auftraege.get(auftrag_id)
            if a is None or a.chip_id != chip_id or a.gesendet is None:
                return False
            if a.stand in ("gesendet", "unbekannt"):
                self._auftraege[auftrag_id] = replace(a, stand="eingegeben" if ok else "fehlgeschlagen", meldung=meldung)
            return True


posconnector_auftraege = PosConnectorAuftraege()
