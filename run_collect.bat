@echo off
rem price_com: run one collection cycle and append logs (for Windows Task Scheduler).
cd /d "%~dp0"
if not exist "data\logs" mkdir "data\logs"
python -X utf8 -m pricecom collect >> "data\logs\collect.log" 2>&1
exit /b %ERRORLEVEL%
