# Start the project's own Ollama instance if it isn't running yet - the macOS/Linux counterpart
# of start_ollama.bat. Sourced by run.command and setup_ai.command, so the settings it exports
# (COMPANION_OLLAMA_HOST, OLLAMA_HOST) stay visible to them.
#   port    11435 (any other Ollama, e.g. the Ollama app on 11434, is left alone)
#   models  ../CognitiveCompanion-env/ollama-models (separate from other projects)
#   backend the GPU (Metal on a Mac). Set COMPANION_OLLAMA_GPU=0 in .env to force the CPU.

COMPANION_OLLAMA_PORT="${COMPANION_OLLAMA_PORT:-11435}"
export COMPANION_OLLAMA_HOST="http://127.0.0.1:$COMPANION_OLLAMA_PORT"
COMPANION_OLLAMA_MODELS="$(cd .. && pwd)/CognitiveCompanion-env/ollama-models"
export OLLAMA_HOST="127.0.0.1:$COMPANION_OLLAMA_PORT"

OLLAMA="$(command -v ollama || true)"
for p in /opt/homebrew/bin/ollama /usr/local/bin/ollama /Applications/Ollama.app/Contents/Resources/ollama; do
    [ -z "$OLLAMA" ] && [ -x "$p" ] && OLLAMA="$p"
done

if [ -z "$OLLAMA" ]; then
    echo "  Ollama is not installed - AI features will use the offline engine. Get it from https://ollama.com"
elif curl -s -m 2 "$COMPANION_OLLAMA_HOST/api/version" >/dev/null; then
    echo "  Local AI already running on port $COMPANION_OLLAMA_PORT."
else
    mkdir -p "$COMPANION_OLLAMA_MODELS" logs
    echo "  Starting the project's local AI (Ollama on port $COMPANION_OLLAMA_PORT); its log is logs/ollama.log"
    if [ "${COMPANION_OLLAMA_GPU:-}" = "0" ]; then
        OLLAMA_MODELS="$COMPANION_OLLAMA_MODELS" OLLAMA_LLM_LIBRARY=cpu nohup "$OLLAMA" serve >logs/ollama.log 2>&1 &
    else
        OLLAMA_MODELS="$COMPANION_OLLAMA_MODELS" nohup "$OLLAMA" serve >logs/ollama.log 2>&1 &
    fi
    # Give it a moment to open the port before the app checks for it.
    for _ in $(seq 1 20); do
        curl -s -m 1 "$COMPANION_OLLAMA_HOST/api/version" >/dev/null && break
        sleep 0.5
    done
fi
