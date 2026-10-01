@echo off
rem Cognitive Companion: create the virtual environment on first run, start the project's
rem own local AI (Ollama), then start the platform: gateway, services and pipeline worker(s).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Creating virtual environment...
    python -m venv .venv || goto :error
    .venv\Scripts\python -m pip install -r requirements.txt || goto :error
)
if exist .env (
    for /f "usebackq eol=# tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
)
rem Port 8000 is left free for other apps (e.g. NetSentry). Override with COMPANION_PORT in .env.
if "%COMPANION_PORT%"=="" set "COMPANION_PORT=8100"
call "%~dp0start_ollama.bat"
rem The launcher starts every service, restarts any that crash, and stops them all on Ctrl+C.
.venv\Scripts\python launcher.py
goto :eof
:error
echo Setup failed. Make sure Python 3.11+ is installed and on PATH.
exit /b 1
