@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .env (
  echo Створіть файл .env за зразком .env.example і запустіть знову.
  pause
  exit /b 1
)
if not exist venv (
  python -m venv venv
  venv\Scripts\pip install -q -r requirements.txt
)
if not exist data\cleaner.session (
  echo Перший вхід: введіть телефон, код і пароль 2FA тут у вікні.
  venv\Scripts\python login.py
)
start "" http://127.0.0.1:8020
venv\Scripts\python app.py
pause
