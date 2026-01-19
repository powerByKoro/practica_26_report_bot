@echo off
chcp 65001

REM Запуск серверов (видимыми окнами)
start python main.py
echo Запуск Telegram клиента
timeout /t 3 >nul
start python flask_app.py
echo Запуск сервера flask

REM Дать время запуститься серверам
timeout /t 3 >nul

REM Открыть адреса в браузере (указать путь к браузеру, например, Chrome)
set "BROWSER_PATH=C:\Program Files\Google\Chrome\Application\chrome.exe"

REM Проверить, существует ли указанный путь
if exist "%BROWSER_PATH%" (
	echo Открытые Браузера Chrome	
    start "" "%BROWSER_PATH%" "http://127.0.0.1:5000/"
	start "" "%BROWSER_PATH%" "http://127.0.0.1:5000/admin"
) else (
    echo Браузер Chrome не найден по пути: %BROWSER_PATH%
    echo Попробуйте указать правильный путь или используйте другой браузер.
)

REM Скрипт завершится, окна серверов останутся открытыми
exit