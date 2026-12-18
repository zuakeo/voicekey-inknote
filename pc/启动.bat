@echo off
chcp 65001 >nul
cd /d %~dp0
set VK_MODEL=base
set VK_AUTOPASTE=1
echo ========================================
echo   语音键 · 电脑端
echo   墨智键录音 → 转文字 → 自动粘贴
echo ========================================
echo.
echo 停止服务请按 Ctrl+C 或直接关掉本窗口
echo.
.venv312\Scripts\python.exe inkvoice.py
pause
