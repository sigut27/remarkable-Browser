#!/usr/bin/env python3
"""Baut den reMarkable-Browser samt rmapi für das laufende System.

Wird von exe_bauen.bat, app_bauen.command und den GitHub-Abläufen gestartet.
Benötigt: rmscene, pyinstaller, certifi
"""

import hashlib
import os
import platform
import ssl
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

NAME = "reMarkable-Browser"
RMAPI_VERSION = "v0.0.35"
QUELLE = "https://github.com/ddvk/rmapi"
# Prüfsummen von der Release-Seite; bei neuer Version mit anpassen.
ARCHIVE = {
    ("Windows", "amd64"): (
        "rmapi-win64.zip", "f8132c68044f054b2cca14c30d4525ea0fd78b2af175998d2aad5b3c8afcb05b"),
    ("Windows", "arm64"): (
        "rmapi-win-arm64.zip", "a8c540f72a17228b2a5027d8c26332db9718de3d049742788c0cdd9e30d20268"),
    ("Darwin", "arm64"): (
        "rmapi-macos-arm64.zip", "fb55b6c782b83dc0ccbb236359d738727c4c600378feae920fcab505862f624a"),
    ("Darwin", "x86_64"): (
        "rmapi-macos-intel.zip", "1afc2c4d73ddde60e22e0ff8d2bc737450dfcaeaa723eb6a3b863ac96cb2102c"),
}


def lade(url: str) -> bytes:
    import certifi  # Python auf dem Mac hat oft keine eigenen Zertifikate

    kontext = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, context=kontext, timeout=120) as antwort:
        return antwort.read()


def hole_rmapi(ordner: Path) -> tuple[Path, Path]:
    """Lädt rmapi und Lizenz: (Programm, Lizenzdatei)."""
    system, prozessor = platform.system(), platform.machine()
    if system == "Windows":
        prozessor = prozessor.lower()
    if (system, prozessor) not in ARCHIVE:
        sys.exit(f"Für {system} {prozessor} ist kein rmapi hinterlegt.")
    archivname, pruefsumme = ARCHIVE[system, prozessor]

    print(f"Lade rmapi {RMAPI_VERSION} ({archivname}) ...", flush=True)
    daten = lade(f"{QUELLE}/releases/download/{RMAPI_VERSION}/{archivname}")
    if hashlib.sha256(daten).hexdigest() != pruefsumme:
        sys.exit("Abbruch: Die Prüfsumme von rmapi stimmt nicht.")

    ordner.mkdir(parents=True, exist_ok=True)
    archiv = ordner / archivname
    archiv.write_bytes(daten)
    programm = ordner / ("rmapi.exe" if system == "Windows" else "rmapi")
    with zipfile.ZipFile(archiv) as z:
        programm.write_bytes(z.read(programm.name))
    programm.chmod(0o755)

    lizenztext = lade(
        f"https://raw.githubusercontent.com/ddvk/rmapi/{RMAPI_VERSION}/LICENSE").decode("utf-8")
    lizenz = ordner / "rmapi-LIZENZ.txt"
    lizenz.write_text(
        f"Dieses Programm enthält rmapi {RMAPI_VERSION}, unverändert, Lizenz AGPL-3.0.\n"
        f"Quellcode: {QUELLE}/tree/{RMAPI_VERSION}\n\n{lizenztext}", encoding="utf-8")
    return programm, lizenz


def main() -> None:
    os.chdir(Path(__file__).resolve().parent)
    if sys.version_info < (3, 10):
        sys.exit("Es wird Python 3.10 oder neuer benötigt (python.org).")
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit("Diesem Python fehlt tkinter. Nimm am besten Python von python.org.")

    programm, lizenz = hole_rmapi(Path("build") / "rmapi")
    mac = platform.system() == "Darwin"
    befehl = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
        "--onedir" if mac else "--onefile",
        "--name", NAME,
        "--hidden-import", "color_setting",
        "--add-binary", f"{programm.resolve()}{os.pathsep}.",
        "--add-data", f"{lizenz.resolve()}{os.pathsep}.",
    ]
    farben = Path("color_labels.json")
    if farben.exists():  # eigene Farbvorlagen als Startwerte mitgeben
        befehl += ["--add-data", f"{farben.resolve()}{os.pathsep}."]
    subprocess.run([*befehl, "remarkable_browser.py"], check=True)

    (Path("dist") / lizenz.name).write_bytes(lizenz.read_bytes())
    print(f"\nFertig: {Path('dist').resolve() / (NAME + ('.app' if mac else '.exe'))}")


if __name__ == "__main__":
    main()
