"""Bericht über alle Skiservice-Aufträge eines Kunden mit ihren Leistungen, als PDF oder Excel."""
from datetime import date, datetime
from io import BytesIO

from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session
from weasyprint import HTML

from app.crud import skiservice as crud_skiservice
from app.models.kunde import SkiKunde
from app.models.skiservice import Auftrag
from app.schemas.kundenbericht import BerichtAuftrag, BerichtLeistung, Kundenbericht, ServiceAnzahl
from app.services import einstellungen
from app.utils.formate import datum as _datum, eur as _eur

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["datum"] = _datum
templates.env.filters["eur"] = _eur

BINDUNGSCHECK = "Bindungscheck"
OHNE_SERVICE = "ohne Service"


def _textdatum(wert: str | None) -> date | None:
    """'TT.MM.JJJJ' -> date, leere oder ungültige Werte -> None."""
    if not wert:
        return None
    try:
        return datetime.strptime(wert.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def _status(auftrag: Auftrag) -> str:
    if auftrag.wie == "2":
        return "abgeholt"
    if auftrag.wie == "1":
        return "fertig"
    return "in Bearbeitung"


def _im_zeitraum(tag: date | None, von: date | None, bis: date | None) -> bool:
    if von is None and bis is None:
        return True
    if tag is None:
        return False
    return (von is None or tag >= von) and (bis is None or tag <= bis)


def _kunde_name(kunde: SkiKunde) -> str:
    return " ".join(t.strip() for t in (kunde.Vorname, kunde.Nachname) if t and t.strip()) or f"Kunde {kunde.ID}"


def zeitraum_text(bericht: Kundenbericht) -> str:
    if bericht.von and bericht.bis:
        return f"{_datum(bericht.von)} – {_datum(bericht.bis)}"
    if bericht.von:
        return f"ab {_datum(bericht.von)}"
    if bericht.bis:
        return f"bis {_datum(bericht.bis)}"
    return "alle Aufträge"


def erstelle(db: Session, kunde: SkiKunde, von: date | None, bis: date | None) -> Kundenbericht:
    """
    Sammelt die Leistungen aller Aufträge. Erledigte Leistungen zählen im Zeitraum nach ihrem
    Erledigt-Datum, offene nach der Annahme des Auftrags; Aufträge ohne Leistung im Zeitraum entfallen.
    """
    auftraege: list[BerichtAuftrag] = []
    zusammenfassung: dict[str, ServiceAnzahl] = {}
    skis_gesamt = 0

    for auftrag in sorted(crud_skiservice.auftraege_kunde(db, kunde.ID), key=lambda a: (a.start_date or datetime.min, a.id)):
        angenommen = auftrag.start_date.date() if auftrag.start_date else None
        auftrag_fertig = _textdatum(auftrag.fertig_date)
        leistungen: list[BerichtLeistung] = []
        skis_im_auftrag = 0

        for ski in sorted(auftrag.skis, key=lambda s: s.id):
            ski_name = (ski.name or "").strip() or f"Ski {ski.id}"
            ski_fertig = _textdatum(ski.fertig_date) or auftrag_fertig
            # „Kein Service“ (nur Bindungscheck): nur die Bindungszeile zählt
            kandidaten = [] if ski.nur_bindung else [BerichtLeistung(
                ski_name=ski_name,
                leistung=(ski.service or "").strip() or OHNE_SERVICE,
                preis=float(ski.preis or 0),
                erledigt=ski.status == 1,
                erledigt_am=ski_fertig if ski.status == 1 else None,
            )]
            if ski.bindung_check:
                kandidaten.append(BerichtLeistung(
                    ski_name=ski_name,
                    leistung=BINDUNGSCHECK,
                    preis=float(ski.bindung_preis or 0),
                    erledigt=bool(ski.bindung_status),
                    erledigt_am=(ski.gepueft or ski_fertig) if ski.bindung_status else None,
                ))

            treffer = [l for l in kandidaten if _im_zeitraum(l.erledigt_am if l.erledigt else angenommen, von, bis)]
            if treffer:
                skis_im_auftrag += 1
                leistungen.extend(treffer)

        if not leistungen:
            continue
        skis_gesamt += skis_im_auftrag
        for l in leistungen:
            eintrag = zusammenfassung.setdefault(l.leistung, ServiceAnzahl(service=l.leistung))
            eintrag.gesamt += 1
            eintrag.summe += l.preis
            if l.erledigt:
                eintrag.erledigt += 1
            else:
                eintrag.offen += 1
        auftraege.append(BerichtAuftrag(
            id=auftrag.id,
            name=auftrag.name or "",
            angenommen=angenommen,
            status=_status(auftrag),
            abgeholt_am=auftrag.abgeholt_am,
            bezahlt=auftrag.bezahlt == "ja" or auftrag.quittung_id is not None,
            leistungen=leistungen,
        ))

    liste = sorted(zusammenfassung.values(), key=lambda s: (-s.gesamt, s.service.lower()))
    return Kundenbericht(
        kunde_id=kunde.ID,
        kunde_name=_kunde_name(kunde),
        von=von,
        bis=bis,
        auftraege=auftraege,
        zusammenfassung=liste,
        gesamt_auftraege=len(auftraege),
        gesamt_skis=skis_gesamt,
        gesamt_leistungen=sum(s.gesamt for s in liste),
        gesamt_summe=sum(s.summe for s in liste),
    )


def dateiname(bericht: Kundenbericht, endung: str) -> str:
    teile = [f"kundenbericht_{bericht.kunde_id}"]
    if bericht.von:
        teile.append(bericht.von.isoformat())
    if bericht.bis:
        teile.append(bericht.bis.isoformat())
    return "_".join(teile) + f".{endung}"


def als_pdf(bericht: Kundenbericht) -> bytes:
    firma = {
        "name": einstellungen.hole("FIRMA_NAME"),
        "strasse": einstellungen.hole("FIRMA_STRASSE"),
        "ort": einstellungen.hole("FIRMA_ORT"),
        "telefon": einstellungen.hole("FIRMA_TELEFON"),
        "email": einstellungen.hole("FIRMA_EMAIL"),
    }
    html = templates.get_template("kundenbericht.html").render(
        bericht=bericht, firma=firma, zeitraum=zeitraum_text(bericht), heute=_datum(date.today()),
    )
    return HTML(string=html).write_pdf()


_FETT = Font(bold=True)
_KOPF_FUELLUNG = PatternFill("solid", fgColor="F0F0F0")
_KOPF_RAND = Border(bottom=Side(style="medium"))
_SUMME_RAND = Border(top=Side(style="medium"))
_DATUM = "DD.MM.YYYY"
_EURO = '#,##0.00 "€"'


def _kopfzeile(blatt, zeile: int, spalten: list[str]) -> None:
    for nr, text in enumerate(spalten, start=1):
        zelle = blatt.cell(row=zeile, column=nr, value=text)
        zelle.font = _FETT
        zelle.fill = _KOPF_FUELLUNG
        zelle.border = _KOPF_RAND


def _breiten(blatt, breiten: list[int]) -> None:
    for nr, breite in enumerate(breiten, start=1):
        blatt.column_dimensions[get_column_letter(nr)].width = breite


def als_xlsx(bericht: Kundenbericht) -> bytes:
    mappe = Workbook()

    # Blatt 1: eine Zeile je Leistung
    blatt = mappe.active
    blatt.title = "Aufträge"
    blatt["A1"] = f"Kundenbericht {bericht.kunde_name}"
    blatt["A1"].font = Font(bold=True, size=14)
    blatt["A2"] = f"Zeitraum: {zeitraum_text(bericht)}"
    blatt["A3"] = f"Erstellt am {_datum(date.today())}"
    spalten = ["Auftrag", "Angenommen", "Status", "Abgeholt am", "Bezahlt", "Ski", "Leistung", "Preis", "Erledigt am"]
    kopf = 5
    _kopfzeile(blatt, kopf, spalten)
    zeile = kopf
    for auftrag in bericht.auftraege:
        for l in auftrag.leistungen:
            zeile += 1
            werte = [auftrag.name or auftrag.id, auftrag.angenommen, auftrag.status, auftrag.abgeholt_am,
                     "ja" if auftrag.bezahlt else "nein", l.ski_name, l.leistung, l.preis,
                     (l.erledigt_am or "erledigt") if l.erledigt else "offen"]
            for nr, wert in enumerate(werte, start=1):
                blatt.cell(row=zeile, column=nr, value=wert)
            for nr in (2, 4, 9):
                blatt.cell(row=zeile, column=nr).number_format = _DATUM
            blatt.cell(row=zeile, column=8).number_format = _EURO
            blatt.cell(row=zeile, column=9).alignment = Alignment(horizontal="right")
    if zeile > kopf:
        blatt.auto_filter.ref = f"A{kopf}:{get_column_letter(len(spalten))}{zeile}"
    else:
        blatt.cell(row=kopf + 1, column=1, value="Keine Aufträge im Zeitraum")
    blatt.freeze_panes = f"A{kopf + 1}"
    _breiten(blatt, [16, 13, 15, 13, 9, 16, 34, 12, 13])

    # Blatt 2: Anzahl je Service
    blatt = mappe.create_sheet("Zusammenfassung")
    blatt["A1"] = f"Zusammenfassung {bericht.kunde_name}"
    blatt["A1"].font = Font(bold=True, size=14)
    blatt["A2"] = f"Zeitraum: {zeitraum_text(bericht)}"
    blatt["A3"] = f"Aufträge: {bericht.gesamt_auftraege} · Skis: {bericht.gesamt_skis}"
    kopf = 5
    _kopfzeile(blatt, kopf, ["Service", "Erledigt", "Offen", "Gesamt", "Summe"])
    zeile = kopf
    for s in bericht.zusammenfassung:
        zeile += 1
        for nr, wert in enumerate([s.service, s.erledigt, s.offen, s.gesamt, s.summe], start=1):
            blatt.cell(row=zeile, column=nr, value=wert)
        blatt.cell(row=zeile, column=5).number_format = _EURO
    zeile += 1
    summen = ["Gesamt", sum(s.erledigt for s in bericht.zusammenfassung), sum(s.offen for s in bericht.zusammenfassung),
              bericht.gesamt_leistungen, bericht.gesamt_summe]
    for nr, wert in enumerate(summen, start=1):
        zelle = blatt.cell(row=zeile, column=nr, value=wert)
        zelle.font = _FETT
        zelle.border = _SUMME_RAND
    blatt.cell(row=zeile, column=5).number_format = _EURO
    blatt.freeze_panes = f"A{kopf + 1}"
    _breiten(blatt, [34, 10, 10, 10, 14])

    puffer = BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()
