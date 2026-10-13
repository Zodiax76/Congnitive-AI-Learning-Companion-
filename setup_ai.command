#!/bin/bash
# Double-click in Finder for the one-time download of the project's local AI models (about 3.2 GB)
# into ../CognitiveCompanion-env/ollama-models - the counterpart of setup_ai.bat.
# Safe to re-run: existing models are skipped.
cd "$(dirname "$0")" || exit 1

pause_and_exit() {
    echo
    read -r -p "Press Return to close this window. " _ </dev/tty
    exit "$1"
}

if [ -f .env ]; then
    while IFS='=' read -r key value; do
        key="${key%$'\r'}"; value="${value%$'\r'}"
        [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && export "$key=$value"
    done < <(cat .env; echo)   # the echo: a last line without a newline still counts
fi
COMPANION_LLM="${COMPANION_LLM:-gemma3:4b}"
COMPANION_EMBED_MODEL="${COMPANION_EMBED_MODEL:-qwen3-embedding:0.6b}"

# shellcheck source=tools/start_ollama.sh
. tools/start_ollama.sh
if [ -z "$OLLAMA" ]; then
    echo "  Install Ollama first (https://ollama.com), then double-click setup_ai.command again."
    pause_and_exit 1
fi

echo "Downloading $COMPANION_LLM (language model) ..."
"$OLLAMA" pull "$COMPANION_LLM" || { echo "Download failed - check your internet connection and try again."; pause_and_exit 1; }
echo "Downloading $COMPANION_EMBED_MODEL (embeddings for semantic search) ..."
"$OLLAMA" pull "$COMPANION_EMBED_MODEL" || { echo "Download failed - check your internet connection and try again."; pause_and_exit 1; }
# The re-ranker (about 90 MB, not an Ollama model): optional - without it search re-ranks by keywords.
if [ -x .venv/bin/python ]; then
    echo "Downloading the re-ranking model for search ..."
    .venv/bin/python -c "from platform_core.models import rerank; print('  saved to', rerank.download())" \
        || echo "  The re-ranking model could not be downloaded; search will re-rank by keywords instead."
fi
echo
echo "Local AI is ready. Start the app with run.command"
pause_and_exit 0
