@echo off
rem Double-click to open Weibull. The first time, it sets itself up in this folder.
setlocal
cd /d "%~dp0"
title Weibull
if exist ".venv\ready.txt" goto start

echo Setting up Weibull. This happens once and takes about a minute.
set "PY="
for %%v in (3.13 3.12 3.11) do if not defined PY py -%%v -c "" >nul 2>nul && set "PY=py -%%v"
if not defined PY python -c "import sys; sys.exit(not (3,11) <= sys.version_info[:2] <= (3,13))" >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -m venv .venv || goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto failed
echo ok> ".venv\ready.txt"

:start
".venv\Scripts\python.exe" scripts\app.py %*
if errorlevel 1 pause
exit /b

:nopython
echo.
echo Weibull needs Python 3.13, which is free: https://www.python.org/downloads/
echo Install it, then double-click Weibull.bat again.
pause
exit /b 1

:failed
echo.
echo Setting up did not work. Check your internet connection, then double-click Weibull.bat again.
pause
exit /b 1
