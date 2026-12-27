
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont
import os
import socket
from brother_ql import BrotherQLRaster, create_label
from brother_ql.backends import network as drucker_netzwerk
from brother_ql.backends.helpers import send
from brother_ql.labels import ALL_LABELS
import logging

import qrcode
from barcode import Code128

from app.services import einstellungen

logger = logging.getLogger(__name__) 

# Github
# https://github.com/pklaus/brother_ql

# Ohne Grenze wartet das Verbinden mit einem ausgeschalteten Drucker rund zwei Minuten und belegt so lange einen
# der Plätze aus app/core/auslastung.py
DRUCKER_VERBINDEN_SEKUNDEN = 5


class _NetzwerkDrucker(drucker_netzwerk.BrotherQLBackendNetwork):
    """Netzwerkanbindung von brother_ql, nur mit Zeitlimit beim Verbinden (die Bibliothek hat dafür keine Option)."""

    def __init__(self, device_specifier):
        self.read_timeout = 0.01
        self.strategy = "socket_timeout"
        host, _, port = str(device_specifier).removeprefix("tcp://").partition(":")
        self.s = socket.create_connection((host, int(port or 9100)), timeout=DRUCKER_VERBINDEN_SEKUNDEN)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.s.settimeout(self.read_timeout)


# send() holt sich die Klasse aus dem Modul
drucker_netzwerk.BrotherQLBackendNetwork = _NetzwerkDrucker

def px2mm(px, dpi=300):
    return px * 25.4 / dpi

def mm2px(mm, dpi=300):
    return mm * dpi / 25.4

def korektur(gesamt, teil):
    return teil * 72 / gesamt


DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
DEJAVU_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

def lade_schrift(groesse: int, fett: bool = False):
    """
    Lädt Arial aus dem fonts Ordner, sonst DejaVu (im Docker Container vorhanden),
    sonst die Pillow Standard-Schrift in der gewünschten Größe.
    """
    kandidaten = [
        os.path.join("fonts", "arialbd.ttf" if fett else "arial.ttf"),
        DEJAVU_BOLD if fett else DEJAVU,
    ]
    for pfad in kandidaten:
        try:
            return ImageFont.truetype(pfad, groesse)
        except OSError:
            continue
    logger.warning("Keine TrueType Schrift gefunden, Standard-Schriftart wird verwendet.")
    return ImageFont.load_default(groesse)

def passende_schrift(draw, text: str, max_breite: int, groesse: int, min_groesse: int, fett: bool = False):
    """Schrift so lange verkleinern, bis der Text in die Breite passt (höchstens bis min_groesse)."""
    schrift = lade_schrift(groesse, fett)
    while groesse > min_groesse and draw.textlength(text, font=schrift) > max_breite:
        groesse -= 2
        schrift = lade_schrift(groesse, fett)
    return schrift

def kuerze_text(draw, text: str, max_breite: int, schrift) -> str:
    """Text mit "…" kürzen, falls er trotz kleinster Schrift nicht passt."""
    if draw.textlength(text, font=schrift) <= max_breite:
        return text
    while text and draw.textlength(text + "…", font=schrift) > max_breite:
        text = text[:-1]
    return text.rstrip() + "…"

def umbrechen(draw, text: str, max_breite: int, schrift) -> list[str]:
    """
    Text in Zeilen aufteilen, die höchstens max_breite breit sind.
    Umgebrochen wird an Leerzeichen, vorhandene Zeilenumbrüche bleiben erhalten.
    Ein einzelnes Wort, das allein zu breit ist, wird zeichenweise getrennt.
    """
    def passt(t: str) -> bool:
        return draw.textlength(t, font=schrift) <= max_breite

    zeilen: list[str] = []
    for absatz in text.split("\n"):
        aktuell = ""
        for wort in absatz.split():
            versuch = f"{aktuell} {wort}" if aktuell else wort
            if passt(versuch):
                aktuell = versuch
                continue
            if aktuell:
                zeilen.append(aktuell)
                aktuell = ""
            # Zu langes Einzelwort zeichenweise trennen
            while not passt(wort):
                teil = wort[0]
                for zeichen in wort[1:]:
                    if not passt(teil + zeichen):
                        break
                    teil += zeichen
                zeilen.append(teil)
                wort = wort[len(teil):]
            aktuell = wort
        if aktuell:
            zeilen.append(aktuell)
    return zeilen

# Warum 18px? vermutlich Weil 3mm Rand auf 300dpi = 18px
# Diese wurden mit mehren Test herausgefunden
def labelmm2px(hoehe, breite, randpx=18):
    neuhoehe = mm2px(hoehe) - randpx *4
    neubreite = mm2px(breite) - randpx * 2
    return round(neuhoehe), round(neubreite)

WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]

def formatiere_etikett_datum(datum: str, format: str | None) -> str:
    """
    Datum (gespeichert als TT.MM.JJJJ) im eingestellten Format LABEL_DATUMSFORMAT.
    Wochentage aus eigener Liste, weil locale im Container nicht zuverlässig deutsch ist.
    Lässt sich das Datum nicht lesen, bleibt der Text unverändert.
    """
    tag = None
    for muster in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            tag = datetime.strptime(datum.strip(), muster)
            break
        except ValueError:
            continue
    if tag is None:
        return datum

    wochentag = WOCHENTAGE[tag.weekday()]
    kurz = wochentag[:2] + "."
    ohne_jahr = tag.strftime("%d.%m.")
    mit_jahr = tag.strftime("%d.%m.%Y")
    return {
        "datum_kurz": ohne_jahr,
        "wt_datum_kurz": f"{kurz} {ohne_jahr}",
        "wt_datum": f"{kurz} {mit_jahr}",
        "wochentag_datum_kurz": f"{wochentag}, {ohne_jahr}",
        "wochentag": wochentag,
    }.get(format or "", mit_jahr)

def qr_bild(daten: str, groesse: int, fehlerkorrektur=qrcode.constants.ERROR_CORRECT_M, box_size: int = 4, rand: int = 1) -> Image.Image:
    qr = qrcode.QRCode(version=1, error_correction=fehlerkorrektur, box_size=box_size, border=rand)
    qr.add_data(daten)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((groesse, groesse))

# Ruhezone links und rechts vom Barcode in Modulen (Code 128 verlangt mindestens 10)
BARCODE_RUHEZONE = 10
# Breitestes Modul in Pixeln (300 dpi), kurze Codes werden sonst unnötig breit
BARCODE_MODUL_MAX = 4

def barcode_bild(daten: str, max_breite: int, hoehe: int) -> Image.Image:
    """
    Code 128 als Bild. Jedes Modul ist eine ganze Zahl Pixel breit (so breit wie möglich),
    damit der Drucker scharfe Striche ohne Rundungsfehler druckt.
    """
    module = Code128(daten).build()[0]
    gesamt = len(module) + 2 * BARCODE_RUHEZONE
    modul = min(max_breite // gesamt, BARCODE_MODUL_MAX)
    if modul < 2:
        logger.warning("Barcode %s ist für das Etikett sehr lang, er lässt sich evtl. schlecht scannen.", daten)
        modul = max(1, modul)
    img = Image.new("RGB", (gesamt * modul, hoehe), "white")
    draw = ImageDraw.Draw(img)
    for i, bit in enumerate(module):
        if bit == "1":
            x = (BARCODE_RUHEZONE + i) * modul
            draw.rectangle([(x, 0), (x + modul - 1, hoehe - 1)], fill="black")
    return img

# Bekannte Medientypen von brother_ql, z.B. "62" oder "62red"
ALLE_LABELS = {label.identifier for label in ALL_LABELS}

# TODO: #11 Ettiketen Breite auf LabelSize
class SkiEttiket:
    def __init__(self, labelSize: str | None = None, printerModel: str | None = None, printerIdentifier: str | None = None):
        # Einstellungen erst beim Erstellen lesen, damit Änderungen im Center ohne Neustart greifen
        self.labelSize = labelSize or einstellungen.hole("LABELSIZE")
        self.printerModel = printerModel or einstellungen.hole("LABELPRINTERMODEL")
        self.printerIdentifier = printerIdentifier or einstellungen.hole("LABELPRINTERIDENT")
        # Rot/Schwarz-Rolle (z.B. DK-22251): Medientyp "62red", gedruckt wird weiterhin schwarz
        self.rot = einstellungen.hole("LABELFARBE") == "rotschwarz"
        self.datumsformat = einstellungen.hole("LABEL_DATUMSFORMAT")
        # "qr" oder "barcode" (Code 128), siehe services/etikettcode.py
        self.barcode = einstellungen.hole("LABEL_CODE") == "barcode"
        if self.rot:
            self.labelSize = f"{self.labelSize}red"
            if self.labelSize not in ALLE_LABELS:
                raise ValueError("Rot/Schwarz-Etiketten gibt es nur in 62 mm, bitte Etikettenbreite oder Etikettenrolle prüfen.")
        self.qlr = BrotherQLRaster(self.printerModel)
        self.qlr.exception_on_warning = True

    def _erstellen(self, img: Image.Image):
        """Bild in Druckdaten umwandeln, mit den gemeinsamen Druckeinstellungen."""
        create_label(
            qlr=self.qlr,
            image=img,
            label_size=self.labelSize,
            rotate=0,
            threshold=70,
            dither=False,
            compress=True,
            red=self.rot,
            dpi_600=False,
            hq=True,
            cut=True
        )

    def saisonFahererName(self,name, hoehe=20, schriftgroesse=72):
        # Bild für Label vorbereiten
        labelpxhoehe, labelpxbreite = labelmm2px(hoehe, 62)
        img = Image.new("RGB", (labelpxbreite, labelpxhoehe), "white")
        draw = ImageDraw.Draw(img)

        font = lade_schrift(schriftgroesse)

        textbbox = draw.textbbox((0, 0), name, font=font)
        textbreite = textbbox[2] - textbbox[0]
        texthoehe = textbbox[3] - textbbox[1]

        textposition = ((labelpxbreite - textbreite) // 2, (labelpxhoehe - texthoehe) // 2)
        draw.text(textposition, name, fill="black", font=font)

        # img.save("saisonFahererName.png")

        # Label erstellen
        self._erstellen(img)

        return True

    def SchuhEttiket(self, hersteller: str, modell: str, groesse: str, qrdata: str):
        labelpxhoehe, labelpxbreite = labelmm2px(20, 62)
        # Barcode kommt unter den Text über die ganze Breite, das Etikett wird dafür länger
        textende = labelpxhoehe
        barcode_hoehe = 110
        if self.barcode:
            labelpxhoehe += barcode_hoehe + 12
        img = Image.new("RGB", (labelpxbreite, labelpxhoehe), "white")
        draw = ImageDraw.Draw(img)

        font7 = lade_schrift(24)
        font7_bold = lade_schrift(24, fett=True)
        font9_bold = lade_schrift(28, fett=True)
        font20 = lade_schrift(45)
        font28 = lade_schrift(75, fett=True)

        # Textposition links, oben
        txt = "Leihschuh von:"
        neuehoehe = mm2px(0) - korektur(20, 0)
        textposition = (mm2px(1.5),neuehoehe)
        draw.text(textposition, txt, fill="black", font=font7)

        txt = einstellungen.hole("FIRMA_NAME")
        neuehoehe = mm2px(2.5) - korektur(20, 2.5)
        textposition = (mm2px(1.5),neuehoehe)
        draw.text(textposition, txt, fill="black", font=font9_bold)

        # txt = "Atomic HAWX KIDS 4"
        neuehoehe = mm2px(6.5) - korektur(20, 6.5)
        textposition = (mm2px(1.5),neuehoehe)
        draw.text(textposition, hersteller + " " + modell, fill="black", font=font20)

        txt = groesse
        neuehoehe = mm2px(11) - korektur(20, 11)
        textposition = (mm2px(1.5),neuehoehe)
        box = draw.textbbox(textposition, txt, font=font28)
        # Textposition zentriert
        textbreite = box[2] - box[0]
        textposition = ((labelpxbreite - textbreite) // 2, neuehoehe)
        draw.text(textposition, txt, fill="black", font=font28)

        if self.barcode:
            # Barcode mit der Schuh-Nr. unten über die ganze Breite, die Nr. steht rechts oben
            bild = barcode_bild(qrdata, labelpxbreite, barcode_hoehe)
            img.paste(bild, ((labelpxbreite - bild.size[0]) // 2, textende + 6))
            nummer = "#: " + qrdata
            draw.text((labelpxbreite - draw.textlength(nummer, font=font7_bold) - 8, 0), nummer, fill="black", font=font7_bold)
        else:
            # QR-Code rechts
            qrgroesse = labelpxhoehe - 8
            qrimg = qr_bild(qrdata, qrgroesse, qrcode.constants.ERROR_CORRECT_H, box_size=5, rand=2)
            img.paste(qrimg, (labelpxbreite - qrimg.size[0], 12))

            # ID Beschriften
            textposition = (labelpxbreite - qrgroesse + 8,0)
            draw.text(textposition, "#: " + qrdata, fill="black", font=font7_bold)

        # Label erstellen
        self._erstellen(img)

        return True
    
    def skiAuftragEttiket(self, name: str, skiName: str, code: str, service: str, bindung: bool, fertig_datum: str | None = None, bindung_text: str | None = None):
        ettiket_laenge = 57

        if bindung:
            ettiket_laenge +=4
            # Zeile mit den Bindungsdaten
            if bindung_text:
                ettiket_laenge +=4

        if fertig_datum:
            ettiket_laenge +=4

        if self.barcode:
            # Der Barcode ist rund 20 mm niedriger als der QR-Code
            ettiket_laenge -= 20
        logger.info("Auftrag Ettiket wird erstellt")

        labelpxhoehe, labelpxbreite = labelmm2px(ettiket_laenge, 62)

        font_name  = lade_schrift(48, fett=True)
        font_label = lade_schrift(48, fett=True)

        RAND = 8
        RAHMEN = 5
        text_breite = labelpxbreite - 2 * RAND - 10

        # Hilfsbild nur zum Messen: die Höhe steht erst fest, wenn der Service-Text umgebrochen ist
        messen = ImageDraw.Draw(Image.new("RGB", (1, 1)))

        def mehrzeilig(text: str, schrift, abstand: int) -> list[tuple]:
            """
            Text umbrechen. Die Zeilen stehen im festen Zeilenabstand der Schrift untereinander,
            nur die letzte wird wie eine einzelne Zeile gemessen. Alles darunter rutscht nach unten.
            """
            zeilen = umbrechen(messen, text, text_breite, schrift) or [""]
            zeilenabstand = sum(schrift.getmetrics())
            return [(z, schrift, 0, zeilenabstand) for z in zeilen[:-1]] + [(zeilen[-1], schrift, abstand, None)]

        # Blöcke von oben nach unten: (Text oder Bild, Schrift, Abstand danach, feste Höhe)
        # Ohne feste Höhe zählt die gemessene Höhe des Textes.
        bloecke: list[tuple] = [(name, font_name, 16 if self.barcode else 10, None)]
        if self.barcode:
            # Barcode über die ganze Breite innerhalb des Rahmens, darunter der Code als Klartext
            bloecke.append((barcode_bild(code, labelpxbreite - 2 * (RAND + RAHMEN), 130), None, 4, None))
            bloecke.append((code, lade_schrift(26), 10, None))
        else:
            # QR-Code (zentriert)
            bloecke.append((qr_bild(code, round(labelpxbreite * 0.60)), None, 6, None))
        # Ski-Name kann mit langem Saisonnamen/Kürzel länger werden, deshalb auch umbrechen
        bloecke += mehrzeilig(skiName, font_label, 11)
        bloecke += mehrzeilig(service, font_label, 12)

        if bindung:
            bloecke.append(("BINDUNG", font_label, 12, None))
            if bindung_text:
                # Schrift verkleinern, bis die Zeile auf das Etikett passt
                font_daten = passende_schrift(messen, bindung_text, text_breite, 36, 20, fett=True)
                bloecke += mehrzeilig(bindung_text, font_daten, 12)

        if fertig_datum:
            datum_text = f"Fertig bis: {formatiere_etikett_datum(fertig_datum, self.datumsformat)}"
            # Lange Formate (Wochentag ausgeschrieben) verkleinern, damit sie auf das Etikett passen
            font_date = passende_schrift(messen, datum_text, text_breite, 44, 28, fett=True)
            bloecke += mehrzeilig(datum_text, font_date, 12)

        def block_hoehe(inhalt, schrift, feste_hoehe) -> int:
            if feste_hoehe is not None:
                return feste_hoehe
            if schrift is None:
                return inhalt.size[1]
            box = messen.textbbox((0, 0), inhalt, font=schrift)
            return box[3] - box[1]

        # Inhalt messen; das Etikett wird nur länger, nie kürzer als bisher
        start_y = RAND + 2
        y = start_y
        for inhalt, schrift, abstand, feste_hoehe in bloecke:
            y += block_hoehe(inhalt, schrift, feste_hoehe) + abstand
        inhalt_ende = y - bloecke[-1][2]
        # Unter der letzten Zeile noch Platz für Unterlängen, Rand und Rahmen
        labelpxhoehe = max(labelpxhoehe, inhalt_ende + RAND + RAHMEN + 12)

        img = Image.new("RGB", (labelpxbreite, labelpxhoehe), "white")
        draw = ImageDraw.Draw(img)

        # --- Rahmen ---
        draw.rectangle(
            [(2, 2), (labelpxbreite - 3, labelpxhoehe - 3)],
            outline="black",
            width=RAHMEN
        )

        # --- Blöcke zentriert untereinander zeichnen ---
        y = start_y
        for inhalt, schrift, abstand, feste_hoehe in bloecke:
            if schrift is None:
                img.paste(inhalt, ((labelpxbreite - inhalt.size[0]) // 2, y))
            else:
                box = draw.textbbox((0, 0), inhalt, font=schrift)
                draw.text(((labelpxbreite - (box[2] - box[0])) // 2, y), inhalt, fill="black", font=schrift)
            y += block_hoehe(inhalt, schrift, feste_hoehe) + abstand

        # img.save("skiAuftragEttiket.png")
        # img.show()

        try:
            self._erstellen(img)
        except Exception as e:
            logger.error("Fehler beim vorbereiten zum Ettiket Drucken: %s", e, exc_info=True)

        return True


    def verleihEttiket(self, name: str, teil: str, info: str, code: str, bindung_text: str | None = None):
        """
        Kleines Etikett für einen Leihski oder Leihschuh, quer: QR-Code links, Text rechts.
        Mit Barcode: Text oben über die ganze Breite, Barcode darunter.
        Darunter optional die Bindungsdaten über die ganze Breite.
        """
        _, labelpxbreite = labelmm2px(0, 62)
        RAND = 10
        ABSTAND = 8
        if self.barcode:
            # Text oben, darunter Barcode und Klartext; qr_groesse ist hier die Höhe des Barcode-Bereichs
            barcode_hoehe = 110
            klartext_schrift = lade_schrift(22)
            qr_groesse = 0
            text_x = RAND
        else:
            qr_groesse = 190
            text_x = RAND + qr_groesse + 16
        text_breite = labelpxbreite - text_x - RAND

        # Hilfsbild nur zum Messen, die Höhe steht erst danach fest
        messen = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        zeilen = [
            (name, passende_schrift(messen, name, text_breite, 44, 26, fett=True)),
            (teil, passende_schrift(messen, teil, text_breite, 52, 28, fett=True)),
            (info, passende_schrift(messen, info, text_breite, 30, 20)),
        ]
        zeilen = [(kuerze_text(messen, text, text_breite, schrift), schrift) for text, schrift in zeilen]
        hoehen = [messen.textbbox((0, 0), text, font=schrift)[3] for text, schrift in zeilen]
        oben = max(qr_groesse, sum(hoehen) + ABSTAND * (len(zeilen) - 1))
        barcode_bereich = 0
        if self.barcode:
            klartext_hoehe = messen.textbbox((0, 0), code, font=klartext_schrift)[3]
            barcode_bereich = ABSTAND * 2 + barcode_hoehe + 2 + klartext_hoehe

        bindung_schrift = None
        bindung_hoehe = 0
        if bindung_text:
            bindung_schrift = passende_schrift(messen, bindung_text, labelpxbreite - 2 * RAND, 32, 18, fett=True)
            bindung_text = kuerze_text(messen, bindung_text, labelpxbreite - 2 * RAND, bindung_schrift)
            bindung_hoehe = messen.textbbox((0, 0), bindung_text, font=bindung_schrift)[3] + ABSTAND

        labelpxhoehe = RAND * 2 + oben + barcode_bereich + bindung_hoehe
        img = Image.new("RGB", (labelpxbreite, labelpxhoehe), "white")
        draw = ImageDraw.Draw(img)

        if self.barcode:
            # Barcode zur Materialzeile unter dem Text, darunter der Code als Klartext
            bild = barcode_bild(code, labelpxbreite - 2 * RAND, barcode_hoehe)
            barcode_y = RAND + oben + ABSTAND * 2
            img.paste(bild, ((labelpxbreite - bild.size[0]) // 2, barcode_y))
            breite = draw.textlength(code, font=klartext_schrift)
            draw.text(((labelpxbreite - breite) // 2, barcode_y + barcode_hoehe + 2), code, fill="black", font=klartext_schrift)
        else:
            # QR-Code zur Verleih-Ansicht
            img.paste(qr_bild(code, qr_groesse), (RAND, RAND))

        # Textblock rechts, vertikal neben dem QR-Code zentriert (mit Barcode: oben links)
        y = RAND + (oben - (sum(hoehen) + ABSTAND * (len(zeilen) - 1))) // 2
        for (text, schrift), hoehe in zip(zeilen, hoehen):
            draw.text((text_x, y), text, fill="black", font=schrift)
            y += hoehe + ABSTAND

        if bindung_text and bindung_schrift:
            breite = draw.textlength(bindung_text, font=bindung_schrift)
            draw.text(((labelpxbreite - breite) // 2, RAND + oben + barcode_bereich + ABSTAND), bindung_text, fill="black", font=bindung_schrift)

        self._erstellen(img)
        return True

    def drucken(self) -> bool:
        try:
            send(
                instructions=self.qlr.data,
                printer_identifier=self.printerIdentifier,
            )
            return True
        except Exception as e:
            logger.error("Fehler beim Ettiket Drucken: %s", e, exc_info=True)
            return False

if __name__ == "__main__":
    skiEttiket = SkiEttiket()
    # skiEttiket.saisonFahererName("Max Mustermann")
    # skiEttiket.saisonFahererName("Simon")
    # skiEttiket.saisonFahererName("Emma")
    # skiEttiket.SchuhEttiket("Atomic", "HAWX KIDS 4", "24.5", "590")
    skiEttiket.skiAuftragEttiket("Simon","25/26S-4","ms-skiservice","kleiner Service",False,"sfas")
    # skiEttiket.drucken()

    print(labelmm2px(62, 62))
