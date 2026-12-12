@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
    echo Python не найден в PATH. Установите Python 3.10+ или скачайте nezuko.exe из Releases.
    pause
    exit /b 1
)
python -c "import httpx, mss, numpy, pyautogui, PIL, openai" >nul 2>&1
if errorlevel 1 (
    echo Не установлены зависимости. Выполните команду:
    echo     python -m pip install -r requirements.txt
    echo.
    python -c "import httpx, mss, numpy, pyautogui, PIL, openai"
    pause
    exit /b 1
)
start "Nezuko" python nezuko.py
