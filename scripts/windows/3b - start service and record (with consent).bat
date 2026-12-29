@echo off
rem Same as "3 - start service", and keeps the audio in data\recordings to improve the engine.
rem Only record when the preacher(s) have agreed.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
echo Recordings are used only to test and improve verse detection, and are not uploaded anywhere.
set /p CONSENT=Who agreed to being recorded today (names and date)? 
if "%CONSENT%"=="" (echo No consent given - not recording. Use "3 - start service.bat" instead. & pause & exit /b 1)
start "" "http://127.0.0.1:%PORT%/console"
"%PY%" -m projector supervise live %ARGS% --record --consent "%CONSENT%"
pause
