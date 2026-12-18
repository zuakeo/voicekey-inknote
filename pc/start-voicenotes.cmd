@echo off
rem Start VoiceNotes ball + watchdog (detached). ASCII only on purpose.
cd /d "%~dp0"
start "" "%~dp0.venv312\Scripts\pythonw.exe" "%~dp0vk_watchdog.pyw"
