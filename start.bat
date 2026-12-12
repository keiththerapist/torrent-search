@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python не найден.
    echo Скачайте и установите его с https://www.python.org/downloads/
    echo Во время установки обязательно поставьте галочку "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

python -c "import requests, socks" >nul 2>nul
if errorlevel 1 (
    echo Первый запуск: устанавливаю нужные библиотеки, подождите...
    python -m pip install --disable-pip-version-check requests pysocks
    if errorlevel 1 (
        echo.
        echo Не удалось установить библиотеки. Проверьте интернет или VPN и запустите снова.
        pause
        exit /b 1
    )
)

where pythonw >nul 2>nul
if errorlevel 1 (
    python torrent_gui.py
) else (
    start "" pythonw torrent_gui.py
)
