@echo off
cd /d "%~dp0"
python -X utf8 -u -m pricecom listen
if errorlevel 1 pause
