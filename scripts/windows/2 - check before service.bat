@echo off
rem Health check: software, Bibles, models, speed, and a 10-second test of the pastor's mic.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
set MIC=
if not "%DEVICE%"=="" set MIC=--mic "%DEVICE%" --host-api %HOSTAPI%
if not "%CHANNEL%"=="" set MIC=%MIC% --channel %CHANNEL%
if "%DEVICE%"=="" (
  echo No DEVICE set in settings.bat: listing inputs only. Set DEVICE to test the mic level.
)
"%PY%" -m projector doctor --port %PORT% %MIC%
pause
