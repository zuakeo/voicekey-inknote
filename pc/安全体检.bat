@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   VoiceKey seccheck - read only, changes nothing.
echo.
".venv312\Scripts\python.exe" seccheck.py
echo.
pause
