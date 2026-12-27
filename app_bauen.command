#!/bin/bash
# Baut dist/reMarkable-Browser.app samt rmapi.
# Im Terminal ausführen: bash app_bauen.command
set -e
cd "$(dirname "$0")"
python3 -m venv bauumgebung
bauumgebung/bin/python -m pip install --upgrade "rmscene>=0.8" pyinstaller certifi
bauumgebung/bin/python bauen.py
