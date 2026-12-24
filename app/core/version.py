"""Installierte Version der API: Nummer aus der Datei VERSION im Repo, Commit vom Docker-Build (APP_COMMIT)."""
import os
from pathlib import Path

# Wird zusammen mit skiservice-center/package.json von Hand erhöht
_DATEI = Path(__file__).resolve().parents[2] / "VERSION"


def _lese_version() -> str:
    try:
        return _DATEI.read_text(encoding="utf-8").strip() or "unbekannt"
    except OSError:
        return "unbekannt"


VERSION = _lese_version()
# Kurzer Commit-Hash, nur im Image aus GitHub Actions gesetzt
COMMIT = os.getenv("APP_COMMIT", "").strip() or None
