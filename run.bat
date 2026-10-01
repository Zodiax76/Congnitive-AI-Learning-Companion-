@echo off
rem Cognitive Companion: create the virtual environment on first run, start the project's
rem own local AI (Ollama), then start the web server.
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
echo.
echo   Cognitive Companion is starting at http://127.0.0.1:%COMPANION_PORT%
echo   Press Ctrl+C to stop.
echo.
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port %COMPANION_PORT%
goto :eof
:error
echo Setup failed. Make sure Python 3.11+ is installed and on PATH.
exit /b 1
