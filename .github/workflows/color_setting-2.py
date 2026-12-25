#!/usr/bin/env python3
"""Farbeinstellungen: legt fest, wie jede Markerfarbe exportiert wird.

Gespeichert wird in color_labels.json im selben Ordner wie dieses Programm.
Dort liest auch remarkable_markierungen.py die Vorlagen.
"""

import json
import tkinter as tk
from tkinter import messagebox

from remarkable_markierungen import STANDARD_VORLAGEN, lade_vorlagen, programmordner

LABEL_DATEI = programmordner() / "color_labels.json"

# Farbnamen + Anzeigefarbe
COLORS = [
    ("Orange", "#FFA500"),
    ("Blau", "#0000FF"),
    ("Grün", "#00FF00"),
    ("Gelb", "#FFFF00"),
    ("Pink", "#FF0084"),
    ("Grau", "#BEBEBE"),
]


def vorlage_gueltig(vorlage: str) -> bool:
    """Die Vorlage muss den markierten Text über {} einsetzen."""
    try:
        return "TEXT" in vorlage.format("TEXT") and "TEXT" not in vorlage
    except (ValueError, KeyError, IndexError, AttributeError):
        return False


class ColorLabelApp:
    def __init__(self, root):
        self.root = root
        self.root.title("reMarkable Farben-Label-Zuordnung")
        self.entries = {}

        try:
            vorlagen = lade_vorlagen(LABEL_DATEI if LABEL_DATEI.exists() else None)
        except (OSError, ValueError, AttributeError) as e:
            messagebox.showwarning(
                "Farben nicht lesbar",
                f"{LABEL_DATEI.name} konnte nicht gelesen werden, "
                f"es werden die Standardwerte angezeigt.\n\n{e}",
                parent=self.root,
            )
            vorlagen = dict(STANDARD_VORLAGEN)

        tk.Label(self.root, text="{} steht für den markierten Text, z. B. ** {} :VOC:").grid(
            row=0, column=0, columnspan=3, padx=10, pady=10)

        for zeile, (name, hex_code) in enumerate(COLORS, start=1):
            tk.Label(self.root, bg=hex_code, width=10, height=2).grid(
                row=zeile, column=0, padx=10, pady=5)
            tk.Label(self.root, text=name).grid(row=zeile, column=1, padx=5)
            feld = tk.Entry(self.root, width=30)
            feld.insert(0, vorlagen[name.lower()])
            feld.grid(row=zeile, column=2, padx=10)
            self.entries[name] = feld

        tk.Button(self.root, text="Speichern", command=self.save_labels).grid(
            row=len(COLORS) + 1, column=0, columnspan=3, pady=20)

    def save_labels(self):
        daten = {name: feld.get() for name, feld in self.entries.items()}
        ungueltig = [name for name, vorlage in daten.items() if not vorlage_gueltig(vorlage)]
        if ungueltig:
            messagebox.showerror(
                "Nicht gespeichert",
                "Bei diesen Farben fehlt {} oder die Klammern sind fehlerhaft:\n"
                + ", ".join(ungueltig),
                parent=self.root,
            )
            return
        try:
            LABEL_DATEI.write_text(
                json.dumps(daten, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as e:
            messagebox.showerror("Nicht gespeichert", str(e), parent=self.root)
            return
        messagebox.showinfo("Gespeichert", "Labels wurden gespeichert!", parent=self.root)


if __name__ == "__main__":
    fenster = tk.Tk()
    app = ColorLabelApp(fenster)
    fenster.mainloop()
