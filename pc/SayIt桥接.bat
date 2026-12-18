@echo off
chcp 65001 >nul
cd /d %~dp0
echo ========================================
echo   SayIt -> DeepSeek 转换服务
echo   监听 127.0.0.1:8000
echo ========================================
echo.
echo SayIt 里填：
echo   接口地址  http://127.0.0.1:8000/v1
echo   模型      whisper-1
echo   API Key   你的 DeepSeek key
echo.
echo 本窗口关掉服务就停。按 Ctrl+C 退出。
echo.
.venv312\Scripts\python.exe sayit_bridge.py
pause
