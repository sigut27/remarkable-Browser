#!/usr/bin/env python3
"""Datei-Browser für die reMarkable-Cloud mit Export der Markierungen.

Im selben Ordner müssen liegen:
    remarkable_markierungen.py   (Export)
    color_setting.py             (Farbeinstellungen)
Die gebaute App enthält rmapi. Beim Start mit Python muss es installiert sein.
"""

from __future__ import annotations

import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from remarkable_markierungen import erzeuge_org, lade_vorlagen, lese_dokument, programmordner

ZEITLIMIT_LISTE = 60
ZEITLIMIT_DOWNLOAD = 300
CACHE_DATEI = programmordner() / "markierungen_cache.json"


@dataclass
class Eintrag:
    typ: str  # "d" = Ordner, "f" = Datei
    name: str
    id: str = ""
    stand: str = ""  # letzte Änderung; leer, wenn rmapi sie nicht liefert


# ---------- rmapi ----------

class RmapiFehler(Exception):
    pass


def finde_rmapi() -> str:
    # Zuerst neben dem Programm, dann das in die App eingebaute rmapi
    ordner_liste = [programmordner()]
    if hasattr(sys, "_MEIPASS"):
        ordner_liste.append(Path(sys._MEIPASS))
    for ordner in ordner_liste:
        for name in ("rmapi.exe", "rmapi"):
            if (ordner / name).is_file():
                return str(ordner / name)
    gefunden = shutil.which("rmapi")
    if gefunden:
        return gefunden
    # Beim Start per Doppelklick fehlen diese Ordner auf dem Mac oft im PATH
    for ordner in ("/opt/homebrew/bin", "/usr/local/bin", Path.home() / "go/bin"):
        kandidat = Path(ordner) / "rmapi"
        if kandidat.exists():
            return str(kandidat)
    raise RmapiFehler("rmapi wurde nicht gefunden. "
                      "Lege es in den Programmordner oder installiere es.")


def rmapi(*argumente: str, cwd=None, zeitlimit: int = ZEITLIMIT_LISTE) -> str:
    try:
        ergebnis = subprocess.run(
            [finde_rmapi(), "-ni", *argumente],
            cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=zeitlimit,
            # unter Windows kein schwarzes Konsolenfenster öffnen
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RmapiFehler(f"rmapi hat nach {zeitlimit} Sekunden nicht geantwortet.") from None
    if ergebnis.returncode != 0:
        meldung = (ergebnis.stderr.strip() + "\n" + ergebnis.stdout.strip()).strip()
        raise RmapiFehler(meldung or "Unbekannter Fehler von rmapi")
    return ergebnis.stdout


def oeffne_anmeldung() -> None:
    """Startet rmapi in einem Terminalfenster, dort wird der Code eingegeben."""
    programm = finde_rmapi()
    if sys.platform == "win32":
        subprocess.Popen([programm], creationflags=subprocess.CREATE_NEW_CONSOLE)
    elif sys.platform == "darwin":
        subprocess.run(["open", "-a", "Terminal", programm], check=True)
    else:
        raise RmapiFehler(f"Bitte starte im Terminal: {programm}")


def pfad_zu(ordner: str, name: str) -> str:
    return f"{ordner.rstrip('/')}/{name}"


def lese_json_liste(ausgabe: str) -> list[Eintrag]:
    # Vor dem JSON können Statusmeldungen stehen
    anfang = re.search(r"^\[\s*(?=[{\]])", ausgabe, re.MULTILINE)
    if anfang is None:
        if re.search(r"^null\s*$", ausgabe, re.MULTILINE):  # leerer Ordner
            return []
        raise ValueError("keine JSON-Liste")
    daten, _ = json.JSONDecoder().raw_decode(ausgabe[anfang.start():])
    return [
        Eintrag("d" if d["type"] == "CollectionType" else "f", d["name"], d["id"],
                f"{d.get('version', '')}|{d['modifiedClient']}" if d.get("modifiedClient") else "")
        for d in daten if d["type"] in ("CollectionType", "DocumentType")
    ]


def liste_ordner(ordner: str) -> list[Eintrag]:
    """Inhalt eines Ordners, Unterordner zuerst."""
    try:
        eintraege = lese_json_liste(rmapi("-json", "ls", ordner))
    except (RmapiFehler, ValueError, KeyError):
        # Ältere rmapi-Versionen kennen -json nicht
        eintraege = []
        for zeile in rmapi("ls", ordner).splitlines():
            treffer = re.match(r"\s*\[([df])\]\s(.+)$", zeile)
            if treffer:
                eintraege.append(Eintrag(treffer[1], treffer[2]))
    return sorted(eintraege, key=lambda e: (e.typ, e.name.lower()))


def loesche(ordner: str, name: str) -> None:
    # rmapi kann bei "rm" Platzhalter auswerten und so mehrere Dateien treffen
    if re.search(r"[*?\[\]\\]", name):
        raise RmapiFehler(
            "Der Name enthält Sonderzeichen (* ? [ ] \\). "
            "Bitte lösche diese Datei direkt auf dem reMarkable."
        )
    rmapi("rm", pfad_zu(ordner, name))


def lade_markierungen(ordner: str, name: str):
    """Lädt ein Dokument: (Seiten mit Markierungen, Anzahl, defekte Seiten)."""
    with tempfile.TemporaryDirectory() as tmp:
        rmapi("get", pfad_zu(ordner, name), cwd=tmp, zeitlimit=ZEITLIMIT_DOWNLOAD)
        archiv = next((p for p in Path(tmp).iterdir() if p.suffix in (".rmdoc", ".zip")), None)
        if archiv is None:
            raise RmapiFehler("rmapi hat keine Datei heruntergeladen.")
        seiten, fehler = lese_dokument(archiv)
    return seiten, sum(len(m) for _, m in seiten), fehler


def exportiere(ordner: str, name: str, ziel: Path) -> tuple[int, int]:
    """Lädt ein Dokument und schreibt die Org-Datei: (Markierungen, defekte Seiten)."""
    seiten, anzahl, fehler = lade_markierungen(ordner, name)
    if anzahl:  # vorhandene Datei nie durch eine leere ersetzen
        zeilen = erzeuge_org(seiten, lade_vorlagen(None))
        ziel.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return anzahl, fehler


class Cache:
    """Merkt sich die Zahl der Markierungen je Dokument und Änderungsstand."""

    def __init__(self, datei: Path):
        self.datei = datei
        try:
            daten = json.loads(datei.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            daten = {}
        self.daten = daten if isinstance(daten, dict) else {}
        self.sitzung: dict[str, int] = {}  # Dokumente ohne Änderungsstand

    def hole(self, ordner: str, e: Eintrag) -> int | None:
        if not (e.id and e.stand):
            return self.sitzung.get(pfad_zu(ordner, e.name))
        wert = self.daten.get(e.id)
        if isinstance(wert, dict) and wert.get("stand") == e.stand:
            return wert.get("anzahl")
        return None

    def setze(self, ordner: str, e: Eintrag, anzahl: int) -> None:
        if e.id and e.stand:
            self.daten[e.id] = {"stand": e.stand, "anzahl": anzahl}
        else:
            self.sitzung[pfad_zu(ordner, e.name)] = anzahl

    def speichere(self) -> None:
        try:
            self.datei.write_text(json.dumps(self.daten, indent=1), encoding="utf-8")
        except OSError:
            pass  # dann gilt das Ergebnis nur bis zum Beenden


def suche_markierungen(ordner, eintraege, cache, abbruch, melde) -> list[str]:
    """Prüft alle noch unbekannten Dokumente; liefert Fehlermeldungen."""
    probleme, in_folge = [], 0
    # Ohne Änderungsstand lässt sich nicht erkennen, ob sich etwas geändert hat
    offen = [e for e in eintraege
             if e.typ == "f" and (not e.stand or cache.hole(ordner, e) is None)]
    try:
        for nr, e in enumerate(offen, start=1):
            if abbruch.is_set():
                break
            melde(f"Prüfe {nr} von {len(offen)}: {e.name}")
            try:
                _, anzahl, fehler = lade_markierungen(ordner, e.name)
            except Exception as fehlertext:
                probleme.append(f"{e.name}: {fehlertext}")
                in_folge += 1
                if in_folge == 3:
                    probleme.append("Suche nach drei Fehlern in Folge beendet.")
                    break
                continue
            in_folge = 0
            if fehler:
                probleme.append(f"{e.name}: {fehler} Seite(n) nicht lesbar")
            if anzahl or not fehler:
                cache.setze(ordner, e, anzahl)
    finally:
        cache.speichere()
    return probleme


# ---------- Oberfläche ----------

class Browser:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.ordner = "/"
        self.eintraege: list[Eintrag] = []
        self.cache = Cache(CACHE_DATEI)
        self.abbruch = threading.Event()
        self.ergebnisse: queue.Queue = queue.Queue()
        self.beschaeftigt = False

        root.title("reMarkable Datei-Browser")
        root.geometry("800x700")

        leiste = ttk.Frame(root, padding=10)
        leiste.pack(fill="x")
        self.knoepfe = []
        for text, befehl in (
            ("Nach oben", self.nach_oben),
            ("Aktualisieren", self.aktualisieren),
            ("Markierungen suchen", self.suchen),
            ("Exportieren", self.exportieren),
            ("Löschen", self.loeschen),
            ("Farben", self.farben),
            ("Anmelden", self.anmelden),
        ):
            knopf = ttk.Button(leiste, text=text, command=befehl)
            knopf.pack(side="left", padx=(0, 5))
            self.knoepfe.append(knopf)
        self.abbruch_knopf = ttk.Button(
            leiste, text="Abbrechen", command=self.abbrechen, state="disabled")
        self.abbruch_knopf.pack(side="left")

        self.pfad_text = tk.StringVar(value=self.ordner)
        ttk.Label(root, textvariable=self.pfad_text, padding=(10, 0)).pack(fill="x")

        self.status = tk.StringVar()
        ttk.Label(root, textvariable=self.status, padding=10).pack(side="bottom", fill="x")

        rahmen = ttk.Frame(root, padding=10)
        rahmen.pack(fill="both", expand=True)
        self.liste = tk.Listbox(rahmen)
        balken = ttk.Scrollbar(rahmen, orient="vertical", command=self.liste.yview)
        self.liste.config(yscrollcommand=balken.set)
        balken.pack(side="right", fill="y")
        self.liste.pack(side="left", fill="both", expand=True)
        self.liste.bind("<Double-Button-1>", self.oeffnen)
        self.liste.bind("<Return>", self.oeffnen)

        self.aktualisieren()

    # Hintergrundarbeit: Das Fenster bleibt bedienbar, während rmapi läuft.
    # Tk-Aufrufe erfolgen nur im Hauptthread.
    def starte(self, meldung, arbeit, fertig):
        if self.beschaeftigt:
            return
        self.beschaeftigt = True
        self.status.set(meldung)
        for knopf in self.knoepfe:
            knopf.config(state="disabled")

        def lauf():
            try:
                self.ergebnisse.put((fertig, arbeit(), None))
            except Exception as e:
                self.ergebnisse.put((fertig, None, e))

        threading.Thread(target=lauf, daemon=True).start()
        self.root.after(100, self.pruefe)

    def pruefe(self):
        try:
            fertig, ergebnis, fehler = self.ergebnisse.get_nowait()
        except queue.Empty:
            self.root.after(100, self.pruefe)
            return
        if fertig is None:  # nur eine Fortschrittsmeldung
            if not self.abbruch.is_set():
                self.status.set(ergebnis)
            self.root.after(10, self.pruefe)
            return
        self.beschaeftigt = False
        self.abbruch_knopf.config(state="disabled")
        self.status.set("")
        for knopf in self.knoepfe:
            knopf.config(state="normal")
        if fehler is not None:
            messagebox.showerror("Fehler", str(fehler) or type(fehler).__name__)
        else:
            fertig(ergebnis)

    def auswahl(self):
        index = self.liste.curselection()
        if not index:
            messagebox.showwarning("Keine Auswahl", "Bitte wähle einen Eintrag aus.")
            return None
        return self.eintraege[index[0]]

    def ausgewaehlte_datei(self):
        eintrag = self.auswahl()
        if eintrag is None:
            return None
        if eintrag.typ != "f":
            messagebox.showwarning("Ordner ausgewählt", "Bitte wähle eine Datei aus.")
            return None
        return eintrag

    def lade(self, ordner):
        def fertig(eintraege):
            self.ordner = ordner  # erst wechseln, wenn das Laden geklappt hat
            self.pfad_text.set(ordner)
            self.eintraege = eintraege
            self.zeige()
            self.status.set(f"{len(eintraege)} Einträge")

        self.starte("Lade Inhalt …", lambda: liste_ordner(ordner), fertig)

    def zeige(self):
        position = self.liste.yview()[0]
        self.liste.delete(0, tk.END)
        for index, e in enumerate(self.eintraege):
            anzahl = self.cache.hole(self.ordner, e) if e.typ == "f" else None
            text = f"{'📁' if e.typ == 'd' else '📄'}  {e.name}"
            if anzahl:
                text += f"   ({anzahl} Markierung{'en' if anzahl != 1 else ''})"
            elif anzahl == 0:
                text += "   (keine Markierungen)"
            self.liste.insert(tk.END, text)
            if anzahl:
                self.liste.itemconfig(index, background="#FFF2A8", foreground="#000000")
        self.liste.yview_moveto(position)

    def suchen(self):
        ordner, eintraege = self.ordner, list(self.eintraege)
        self.abbruch.clear()

        def fertig(probleme):
            self.zeige()
            treffer = sum(bool(self.cache.hole(ordner, e)) for e in eintraege if e.typ == "f")
            ende = "Abgebrochen" if self.abbruch.is_set() else "Fertig"
            self.status.set(f"{ende}: {treffer} Datei(en) mit Markierungen")
            if probleme:
                rest = f"\n… und {len(probleme) - 8} weitere" if len(probleme) > 8 else ""
                messagebox.showwarning(
                    "Nicht alles geprüft", "\n".join(probleme[:8]) + rest)

        def melde(text):
            self.ergebnisse.put((None, text, None))

        if not self.beschaeftigt:
            self.starte("Suche Markierungen …", lambda: suche_markierungen(
                ordner, eintraege, self.cache, self.abbruch, melde), fertig)
            self.abbruch_knopf.config(state="normal")

    def abbrechen(self):
        self.abbruch.set()
        self.abbruch_knopf.config(state="disabled")
        self.status.set("Wird nach der aktuellen Datei beendet …")

    def aktualisieren(self):
        self.lade(self.ordner)

    def nach_oben(self):
        if self.ordner != "/":
            self.lade(self.ordner.rsplit("/", 1)[0] or "/")

    def oeffnen(self, _ereignis=None):
        if self.beschaeftigt or not self.liste.curselection():
            return
        eintrag = self.auswahl()
        if eintrag.typ == "d":
            self.lade(pfad_zu(self.ordner, eintrag.name))
        else:
            self.exportieren()

    def exportieren(self):
        eintrag = self.ausgewaehlte_datei()
        if eintrag is None:
            return
        name = eintrag.name
        ziel = filedialog.asksaveasfilename(
            title="Datei speichern unter", initialfile=re.sub(r'[<>:"/\\|?*]', "_", name) + ".org",
            defaultextension=".org", filetypes=[("Org-Datei", "*.org"), ("Alle Dateien", "*")],
        )
        if not ziel:
            return
        ordner = self.ordner

        def fertig(ergebnis):
            anzahl, fehler = ergebnis
            if anzahl or not fehler:
                self.cache.setze(ordner, eintrag, anzahl)
                self.cache.speichere()
                self.zeige()
            hinweis = f"\n\n{fehler} Seite(n) waren nicht lesbar und fehlen." if fehler else ""
            if not anzahl:
                messagebox.showwarning(
                    "Nichts exportiert", "Keine Textmarkierungen gefunden." + hinweis)
            elif fehler:
                messagebox.showwarning(
                    "Unvollständig", f"{anzahl} Markierungen gespeichert:\n{ziel}{hinweis}")
            else:
                messagebox.showinfo("Erfolg", f"{anzahl} Markierungen gespeichert:\n{ziel}")

        self.starte(f"Exportiere {name} …", lambda: exportiere(ordner, name, Path(ziel)), fertig)

    def loeschen(self):
        eintrag = self.ausgewaehlte_datei()
        if eintrag is None:
            return
        name = eintrag.name
        pfad = pfad_zu(self.ordner, name)
        if not messagebox.askyesno(
            "Wirklich löschen?", f"{pfad}\n\nwird aus der reMarkable-Cloud gelöscht.",
            icon="warning", default="no",
        ):
            return
        ordner = self.ordner
        self.starte(f"Lösche {name} …", lambda: loesche(ordner, name),
                    lambda _: self.aktualisieren())

    def anmelden(self):
        try:
            oeffne_anmeldung()
        except (RmapiFehler, OSError, subprocess.CalledProcessError) as e:
            messagebox.showerror("Fehler", str(e))
            return
        messagebox.showinfo(
            "Anmelden",
            "Im Terminalfenster zeigt rmapi die Internetadresse für den Code an.\n\n"
            "Gib den Code dort ein, danach \"exit\", und klicke hier auf \"Aktualisieren\".")

    def farben(self):
        try:
            from color_setting import ColorLabelApp
        except ImportError as e:
            messagebox.showerror("Fehler", f"color_setting.py konnte nicht geladen werden:\n{e}")
            return
        self.farb_app = ColorLabelApp(tk.Toplevel(self.root))


if __name__ == "__main__":
    fenster = tk.Tk()
    Browser(fenster)
    fenster.mainloop()
