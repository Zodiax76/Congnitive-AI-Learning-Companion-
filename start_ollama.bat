@echo off
rem Start the project's own Ollama instance if it isn't running yet.
rem   port    11435 (NetSentry's Ollama keeps the default 11434)
rem   models  ..\CognitiveCompanion-env\ollama-models (separate from other projects)
rem   backend CPU: on this PC the GT 710 makes prompt processing ~8x slower than the CPU.
rem           Set COMPANION_OLLAMA_GPU=1 in .env on a machine with a capable GPU.
if "%COMPANION_OLLAMA_PORT%"=="" set "COMPANION_OLLAMA_PORT=11435"
set "COMPANION_OLLAMA_HOST=http://127.0.0.1:%COMPANION_OLLAMA_PORT%"
set "COMPANION_OLLAMA_MODELS=%~dp0..\CognitiveCompanion-env\ollama-models"

where ollama >nul 2>nul
if errorlevel 1 (
    echo   Ollama is not installed - AI features will use the offline engine. Get it from https://ollama.com
    exit /b 0
)
powershell -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort %COMPANION_OLLAMA_PORT% -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if not errorlevel 1 (
    echo   Local AI already running on port %COMPANION_OLLAMA_PORT%.
    exit /b 0
)
if not exist "%COMPANION_OLLAMA_MODELS%" mkdir "%COMPANION_OLLAMA_MODELS%"
rem The started window inherits these, so no quoting gymnastics are needed for paths with spaces.
set "OLLAMA_HOST=127.0.0.1:%COMPANION_OLLAMA_PORT%"
set "OLLAMA_MODELS=%COMPANION_OLLAMA_MODELS%"
set "OLLAMA_LLM_LIBRARY=cpu"
if "%COMPANION_OLLAMA_GPU%"=="1" set "OLLAMA_LLM_LIBRARY="
echo   Starting the project's local AI (Ollama on port %COMPANION_OLLAMA_PORT%) in a minimised window...
start "Cognitive Companion - local AI" /min ollama serve
rem Give it a moment to open the port before the app checks for it.
powershell -NoProfile -Command "for ($i = 0; $i -lt 20; $i++) { if (Get-NetTCPConnection -State Listen -LocalPort %COMPANION_OLLAMA_PORT% -ErrorAction SilentlyContinue) { exit 0 }; Start-Sleep -Milliseconds 500 }"
exit /b 0
