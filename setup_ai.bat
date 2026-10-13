@echo off
rem One-time download of the project's local AI models (about 3.2 GB) into
rem ..\CognitiveCompanion-env\ollama-models. Safe to re-run: existing models are skipped.
cd /d "%~dp0"
if exist .env (
    for /f "usebackq eol=# tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
)
if "%COMPANION_LLM%"=="" set "COMPANION_LLM=gemma3:4b"
if "%COMPANION_EMBED_MODEL%"=="" set "COMPANION_EMBED_MODEL=qwen3-embedding:0.6b"
call "%~dp0start_ollama.bat"
set "OLLAMA_HOST=127.0.0.1:%COMPANION_OLLAMA_PORT%"
echo Downloading %COMPANION_LLM% (language model) ...
ollama pull %COMPANION_LLM% || goto :error
echo Downloading %COMPANION_EMBED_MODEL% (embeddings for semantic search) ...
ollama pull %COMPANION_EMBED_MODEL% || goto :error
rem The re-ranker (about 90 MB, not an Ollama model): optional - without it search re-ranks by keywords.
if exist .venv\Scripts\python.exe (
    echo Downloading the re-ranking model for search ...
    .venv\Scripts\python -c "from platform_core.models import rerank; print('  saved to', rerank.download())" || echo   The re-ranking model could not be downloaded; search will re-rank by keywords instead.
)
echo.
echo Local AI is ready. Start the app with run.bat
goto :eof
:error
echo Download failed - check your internet connection and try again.
exit /b 1
