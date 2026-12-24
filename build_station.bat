@echo off
rem Double-click to build the PDTS station version. Needs Python 3.13 from python.org and the internet.
cd /d "%~dp0"
py -3.13 -m venv build\venv || goto failed
build\venv\Scripts\python -m pip install --quiet -r requirements-station.txt || goto failed
build\venv\Scripts\python build_station.py || goto failed
echo.
echo Finished. Copy dist\PDTS-station.zip to the station computer. Read STATION.md first.
pause
exit /b 0
:failed
echo.
echo The build did not finish. Do not use it. The message above says why.
pause
exit /b 1
