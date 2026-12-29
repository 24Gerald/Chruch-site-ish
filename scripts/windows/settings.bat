@echo off
rem ============================================================
rem  Church settings - edit these once, then use the other files.
rem ============================================================

rem Audio input: part of its name as shown by "2 - check before service.bat"
rem (e.g. X32, Focusrite, USB Audio CODEC). Leave empty for the Windows default input.
set DEVICE=

rem Channel on a multi-channel interface/mixer (0 = first). Leave empty to mix all channels.
set CHANNEL=

rem Windows driver type to prefer when the device appears more than once: WASAPI, MME or WDM-KS
set HOSTAPI=WASAPI

rem Speech model: tiny.en, base.en or small.en (the check suggests one for this PC)
set MODEL=base.en

rem Put confident verses on screen by themselves? For the first services keep this at no.
set AUTO=no

rem Default Bible translation: KJV, BSB, MSB, WEB or ASV
set TRANSLATION=KJV

rem The church's CCLI licence number (shown on CCLI song slides). Leave empty if none.
set CCLI=

rem Port for the console and screens (change only if 8765 is in use)
set PORT=8765

rem ---- no need to change anything below ----
set ROOT=%~dp0..\..
rem the installer's own Python if there is one, else the one "1 - setup (once).bat" made
set PY=%ROOT%\engine\.venv\Scripts\python.exe
if exist "%ROOT%\python\python.exe" set PY=%ROOT%\python\python.exe
set ARGS=--model %MODEL% --translation %TRANSLATION% --port %PORT%
if not "%DEVICE%"=="" set ARGS=%ARGS% --device "%DEVICE%" --host-api %HOSTAPI%
if not "%CHANNEL%"=="" set ARGS=%ARGS% --channel %CHANNEL%
if /i "%AUTO%"=="no" set ARGS=%ARGS% --no-auto
if not "%CCLI%"=="" set ARGS=%ARGS% --ccli-licence %CCLI%
