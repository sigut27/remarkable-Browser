#!/usr/bin/env python3
"""Exportiert Textmarkierungen aus einem reMarkable-Dokument in eine Org-Datei.

Aufruf:
    python3 remarkable_markierungen.py -i Buch.rmdoc -o notizen.org

Benötigt:
    python3 -m pip install -U "rmscene>=0.8"
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from rmscene import read_blocks
from rmscene.scene_stream import SceneGlyphItemBlock

log = logging.getLogger("markierungen")


def programmordner() -> Path:
    """Ordner für Einstellungen: neben der .exe bzw. den Python-Dateien.

    Die Mac-App nutzt ~/Library/Application Support, damit die Einstellungen
    einen Neubau der App überstehen.
    """
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent
    if sys.platform == "darwin":
        ordner = Path.home() / "Library/Application Support/reMarkable-Browser"
    else:
        ordner = Path(sys.executable).resolve().parent
    # Beim ersten Start die mitgelieferten Farbvorlagen übernehmen
    vorlage = Path(getattr(sys, "_MEIPASS", ordner)) / "color_labels.json"
    ziel = ordner / "color_labels.json"
    try:
        ordner.mkdir(parents=True, exist_ok=True)
        if vorlage.exists() and not ziel.exists():
            shutil.copyfile(vorlage, ziel)
    except OSError as e:
        log.warning("Einstellungsordner nicht beschreibbar: %s", e)
    return ordner


# Vorlagen, falls keine color_labels.json vorhanden ist. {} = markierter Text.
STANDARD_VORLAGEN = {
    "gelb": "** {}",
    "pink": "*** {}",
    "orange": "**** {}",
    "blau": "**** {} :DETAIL:",
    "grün": "** {} :VOC:",
    "grau": "*** {}",
}

# Feste Farbnummern. 7 heißt in rmscene "RED", war im alten Programm aber Blau.
FARBNUMMERN = {
    1: "grau", 3: "gelb", 4: "grün", 5: "pink", 6: "blau", 7: "blau",
    8: "grau", 9: "gelb",  # 9 = Textmarker; ohne RGB-Wert ist es Gelb
    10: "grün", 11: "blau", 12: "pink", 13: "gelb",
}

# RGB-Werte der Textmarker, wie das reMarkable sie speichert.
RGB_FARBEN = {
    "gelb": (255, 237, 117),
    "grün": (172, 255, 133),
    "pink": (242, 158, 255),
    "blau": (190, 234, 254),
    "orange": (255, 195, 140),
    "grau": (199, 199, 198),
}

# Farbwerte, die zwei Gerätegenerationen für dieselbe Markerfarbe nutzen
RGB_VARIANTEN = {
    "gelb": ((251, 247, 25), (247, 232, 81)),
    "grün": ((0, 255, 0), (161, 216, 125)),
    "pink": ((255, 192, 203), (183, 130, 205)),
    "blau": ((78, 105, 201), (139, 208, 229)),
    "grau": ((144, 144, 144), (125, 125, 125)),
}
ALLE_FARBEN = {name: (ton, *RGB_VARIANTEN.get(name, ())) for name, ton in RGB_FARBEN.items()}


@dataclass
class Markierung:
    text: str
    farbe: str
    start: int | None
    laenge: int
    rechtecke: list


def lies_glyph_felder(daten: bytes):
    r"""Wertet Felder aus, die rmscene nicht liest: Nummer (2), Rechtecke (6) und
    Farbwert (10, BGRA). Verweise auf den Text stehen als (0, 0, 0) in den Daten;
    der erste solche Wert ist kein Farbwert, der zweite schon.
    Liefert (Nummer, RGBA); beides None, wenn nichts Lesbares dabei ist.
    """
    pos = 0
    nummer = rgba = None
    schwarze_werte = 0

    def varuint():
        nonlocal pos
        wert = schub = 0
        while True:
            byte = daten[pos]
            pos += 1
            wert |= (byte & 0x7F) << schub
            schub += 7
            if not byte & 0x80:
                return wert

    try:
        while pos < len(daten):
            kennung = varuint()
            feld, typ = kennung >> 4, kennung & 0xF
            if typ == 0x4:  # 4 Byte: Farbwert (10) oder Nummer (2)
                roh = daten[pos:pos + 4]
                pos += 4
                if len(roh) < 4:
                    break
                b, g, r, a = roh
                if feld == 10:
                    # Ein schwarzer Wert auf Feld 10 ist selbst der Farbwert und
                    # zugleich der Verweis auf den Text (die Nummer 8 steht für
                    # Grün und wird als schwarzer Wert gespeichert).
                    if (r, g, b) != (0, 0, 0) or schwarze_werte == 0:
                        rgba = (r, g, b, a)
                    schwarze_werte += 1
                elif (r, g, b) != (0, 0, 0):
                    rgba = (r, g, b, a)  # Farbwert ohne Feldnummer
            elif typ == 0xF:  # Verweis (ID): ein Byte und eine Zahl variabler Länge
                pos += 1
                varuint()
            elif typ == 0xC:  # Unterblock mit Längenangabe (Text, Rechtecke)
                laenge = int.from_bytes(daten[pos:pos + 4], "little")
                pos += 4 + laenge
            elif typ == 0x1:
                if feld == 2:
                    nummer = daten[pos]
                pos += 1
            elif typ == 0x8:
                pos += 8
            else:
                break  # unbekanntes Feld: ab hier ist nicht mehr sicher zu lesen
    except (IndexError, ValueError):
        pass
    return nummer, rgba


def ordne_farbe(rgba) -> str:
    """Nächstliegende Markerfarbe zu einem RGB-Wert."""
    return min(
        ALLE_FARBEN,
        key=lambda name: min(
            sum((x - y) ** 2 for x, y in zip(ton, rgba[:3])) for ton in ALLE_FARBEN[name]
        ),
    )


def bestimme_farbe(nummer, rgba, zusatzdaten: bytes) -> str:
    """Farbname aus dem Farbwert (neue Geräteversionen) oder der Farbnummer.

    Ein schwarzer Wert von rmscene ist ein Verweis auf den Text, keine Farbe;
    dann ist der Wert im Feld 10 oder die Nummer maßgeblich.
    """
    if rgba == (0, 0, 0, 255):
        rgba = None
    if rgba is None:
        gelesen, rgba = lies_glyph_felder(zusatzdaten)
        nummer = gelesen if gelesen is not None else nummer
        if rgba == (0, 0, 0, 255):  # Nummer 8 speichert Grün als Schwarz
            rgba = None
    if rgba is not None:
        return ordne_farbe(rgba)
    return FARBNUMMERN.get(int(nummer), "unbekannt")


def lese_seite(datei: Path) -> list[Markierung]:
    markierungen = []
    with datei.open("rb") as f:
        for block in read_blocks(f):
            if type(block).__name__ == "UnreadableBlock":
                log.warning("%s: ein Block war nicht lesbar", datei.name)
                continue
            if not isinstance(block, SceneGlyphItemBlock):
                continue
            wert = block.item.value
            if wert is None:  # auf dem Gerät gelöschte Markierung
                continue
            text = " ".join(wert.text.split())
            if not text:
                continue
            rgba = getattr(wert, "color_rgba", None)
            zusatz = getattr(block, "extra_value_data", b"") or b""
            nummer, gelesen = lies_glyph_felder(zusatz)
            farbe = bestimme_farbe(nummer if nummer is not None else wert.color,
                                   rgba or gelesen, zusatz)
            log.info("%s | Nummer %s | RGBA %s", farbe,
                     nummer if nummer is not None else int(wert.color), rgba or gelesen)
            markierungen.append(
                Markierung(text, farbe, wert.start, wert.length or len(text), list(wert.rectangles))
            )
    return sortiere(markierungen)


def sortiere(markierungen: list[Markierung]) -> list[Markierung]:
    """Nach Textposition, sonst (ab Gerätesoftware 3.6) nach Lage auf der Seite."""
    if all(m.start is not None for m in markierungen):
        return sorted(markierungen, key=lambda m: m.start)

    def oben(m):
        return m.rechtecke[0].y if m.rechtecke else float("inf")

    # Kleine Höhenunterschiede innerhalb einer Zeile ausgleichen
    zeilen: list[list[Markierung]] = []
    for m in sorted(markierungen, key=oben):
        if zeilen and m.rechtecke and zeilen[-1][0].rechtecke:
            erste = zeilen[-1][0].rechtecke[0]
            if oben(m) - erste.y < erste.h / 2:
                zeilen[-1].append(m)
                continue
        zeilen.append([m])
    return [
        m for zeile in zeilen
        for m in sorted(zeile, key=lambda m: m.rechtecke[0].x if m.rechtecke else 0)
    ]


def gehoert_zusammen(a: Markierung, b: Markierung) -> bool:
    """Ist b die Fortsetzung von a?"""
    if a.farbe != b.farbe:
        return False
    if a.start is not None and b.start is not None:
        return b.start <= a.start + a.laenge + 5
    if not a.rechtecke or not b.rechtecke:
        return False
    ende, anfang = a.rechtecke[-1], b.rechtecke[0]
    abstand = anfang.y - ende.y
    if abs(abstand) < ende.h / 2:  # gleiche Zeile
        return -ende.h <= anfang.x - (ende.x + ende.w) < ende.h
    # Direkt folgende Zeile, sofern der Satz noch nicht zu Ende ist
    return (
        0 < abstand < 2 * ende.h
        and anfang.x <= a.rechtecke[0].x + ende.h
        and not a.text.endswith((".", "!", "?", ":"))
    )


def verbinde_text(a: str, b: str) -> str:
    """Verbindet Zeilen und löst Silbentrennung auf ("Mar-" + "kierung")."""
    ergaenzung = re.match(r"(und|oder|bzw\.|sowie)(\s|$)", b)
    if re.search(r"\w-$", a) and b[:1].islower() and not ergaenzung:
        return a[:-1] + b
    return f"{a} {b}"


def fuege_zusammen(markierungen: list[Markierung]) -> list[Markierung]:
    ergebnis: list[Markierung] = []
    for m in markierungen:
        if ergebnis and gehoert_zusammen(ergebnis[-1], m):
            a = ergebnis[-1]
            laenge = a.laenge + m.laenge
            if a.start is not None and m.start is not None:
                laenge = max(a.start + a.laenge, m.start + m.laenge) - a.start
            ergebnis[-1] = Markierung(
                verbinde_text(a.text, m.text), a.farbe, a.start, laenge,
                a.rechtecke + m.rechtecke,
            )
        else:
            ergebnis.append(m)
    return ergebnis


def lese_seitennummern(content_datei: Path) -> dict[str, int]:
    daten = json.loads(content_datei.read_text(encoding="utf-8"))
    if daten.get("cPages"):
        ids = [s["id"] for s in daten["cPages"]["pages"] if "deleted" not in s]
    else:
        ids = daten.get("pages") or []
    return {seiten_id: nr for nr, seiten_id in enumerate(ids, start=1)}


def lese_dokument(archiv: Path, zusammenfuegen: bool = True):
    """Liefert [(Seitennummer, Markierungen)] und die Zahl unlesbarer Seiten."""
    seiten, fehler = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archiv) as z:
            z.extractall(tmp)
        content = next(Path(tmp).rglob("*.content"), None)
        if content is None:
            raise ValueError("Im Archiv fehlt die .content-Datei.")
        nummern = lese_seitennummern(content)
        for datei in content.with_suffix("").glob("*.rm"):
            nummer = nummern.get(datei.stem)
            if nummer is None:
                log.warning("Seite %s ist gelöscht oder unbekannt, übersprungen", datei.stem)
                continue
            try:
                markierungen = lese_seite(datei)
            except Exception as e:  # eine defekte Seite stoppt nicht den Export
                log.error("Seite %d nicht lesbar: %s", nummer, e)
                fehler += 1
                continue
            if zusammenfuegen:
                markierungen = fuege_zusammen(markierungen)
            if markierungen:
                seiten.append((nummer, markierungen))
    return sorted(seiten, key=lambda s: s[0]), fehler


def lade_vorlagen(datei: Path | None) -> dict[str, str]:
    vorlagen = dict(STANDARD_VORLAGEN)
    if datei is None:
        datei = programmordner() / "color_labels.json"
        if not datei.exists():
            return vorlagen
    daten = json.loads(datei.read_text(encoding="utf-8"))
    vorlagen.update({name.lower(): vorlage for name, vorlage in daten.items()})
    return vorlagen


def erzeuge_org(seiten, vorlagen: dict[str, str], mit_seiten: bool = False) -> list[str]:
    zeilen = [f"* {date.today()}"]
    for nummer, markierungen in seiten:
        for m in markierungen:
            text = f"{m.text} (S. {nummer})" if mit_seiten else m.text
            zeilen.append(vorlagen.get(m.farbe, "? {}").format(text))
    return zeilen


def main() -> int:
    p = argparse.ArgumentParser(description="reMarkable-Markierungen als Org-Datei exportieren")
    p.add_argument("-i", "--eingabe", type=Path, required=True, help=".rmdoc- oder .zip-Datei")
    p.add_argument("-o", "--ausgabe", type=Path, required=True, help="Org-Datei")
    p.add_argument("--farben", type=Path, help="Pfad zur color_labels.json")
    p.add_argument("--seiten", action="store_true", help="Seitenzahlen ergänzen")
    p.add_argument("--einzeln", action="store_true", help="Zeilen nicht zusammenfügen")
    p.add_argument("--ueberschreiben", action="store_true", help="Ausgabe ersetzen statt anhängen")
    p.add_argument("--diagnose", action="store_true", help="Farbwerte jeder Markierung anzeigen")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    if args.diagnose:
        log.setLevel(logging.INFO)

    try:
        vorlagen = lade_vorlagen(args.farben)
        seiten, fehler = lese_dokument(args.eingabe, not args.einzeln)
        anzahl = sum(len(m) for _, m in seiten)
        if anzahl:
            zeilen = erzeuge_org(seiten, vorlagen, args.seiten)
            with args.ausgabe.open("w" if args.ueberschreiben else "a", encoding="utf-8") as f:
                f.write("\n".join(zeilen) + "\n")
    except (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile) as e:
        log.error("Export fehlgeschlagen: %s", e)
        return 1

    if anzahl:
        print(f"{anzahl} Markierungen von {len(seiten)} Seiten exportiert: {args.ausgabe}")
    else:
        print("Keine Textmarkierungen gefunden, nichts geschrieben.")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
