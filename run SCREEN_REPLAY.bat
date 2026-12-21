@echo off
setlocal
cd /d "%~dp0"

rem Find Python 3.11+
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python not found. Install Python 3.11+ from python.org and tick "Add to PATH"
    pause
    exit /b 1
)

rem The virtual environment is created once
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment .venv ...
    %PY% -m venv .venv || goto :error
)

rem Reinstall dependencies only when requirements.txt has changed
fc /b requirements.txt ".venv\requirements.installed" >nul 2>nul
if errorlevel 1 (
    echo Installing dependencies ...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :error
    copy /y requirements.txt ".venv\requirements.installed" >nul
)

rem Start without a console window. For debugging run: .venv\Scripts\python.exe main.py
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0

:error
echo Failed to prepare the environment
pause
exit /b 1
