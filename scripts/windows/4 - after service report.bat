@echo off
rem How the engine did today: auto picks corrected, queue taken/dismissed, verses it missed.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
"%PY%" -m projector report
echo.
echo The full log is in data\logs (open the console and use "export CSV" for a spreadsheet).
pause
