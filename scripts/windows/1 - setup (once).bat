@echo off
rem Installs the engine into engine\.venv and saves the speech models for offline use.
rem Needs internet once. Requires Python 3.11+ (python.org, tick "Add python.exe to PATH").
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
if exist "%ROOT%\python\python.exe" (
  echo This is the installed version: everything is already set up.
  "%PY%" -m projector doctor
  pause & exit /b 0
)
where python >nul 2>nul || (
  echo Python was not found. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^)
  echo or run:  winget install Python.Python.3.12
  pause & exit /b 1
)
if not exist .venv (
  echo Creating the Python environment...
  python -m venv .venv || (echo Could not create the environment. & pause & exit /b 1)
)
echo Installing the engine (a few minutes)...
"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install -e ".[asr,audio,server,cloud,suggest]" scipy || (echo Install failed - see the messages above. & pause & exit /b 1)
echo Saving speech models for offline use...
"%PY%" -m projector.asr download tiny.en base.en small.en
echo Building the scripture-suggestion index (every verse, by meaning; several minutes)...
"%PY%" -m projector.suggest build
echo.
"%PY%" -m projector doctor
echo.
echo Setup finished. Next: edit settings.bat (audio input, channel), then run "2 - check before service.bat".
pause
