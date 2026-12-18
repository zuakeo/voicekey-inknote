@echo off
rem Restart the VoiceKey receiver (admin). A UAC prompt will appear - click Yes.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -WindowStyle Hidden -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%~dp0_restart_8765.ps1'"
exit
