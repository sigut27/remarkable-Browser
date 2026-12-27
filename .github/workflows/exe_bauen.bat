@echo off
cd /d "%~dp0"
py -m venv build_env || goto fehler
build_env\Scripts\python -m pip install "rmscene>=0.8" pyinstaller certifi || goto fehler
build_env\Scripts\python bauen.py || goto fehler
pause
exit /b 0
:fehler
echo.
echo Der Bau ist fehlgeschlagen. Die Meldung steht weiter oben.
pause
exit /b 1
