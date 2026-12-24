@echo off
cd /d "%~dp0"
if /i "%~1"=="--scheduled" goto scheduled
python -X utf8 -m pricecom collect --open
if errorlevel 1 pause
exit /b %ERRORLEVEL%

:scheduled
if not exist "data\logs" mkdir "data\logs"
python -X utf8 -m pricecom collect >> "data\logs\collect.log" 2>&1 <nul
exit /b %ERRORLEVEL%
