#!/bin/bash
# Double-click in Finder to start Cognitive Companion on a Mac - the counterpart of run.bat.
# First run creates the virtual environment. Every run starts the project's own local AI (Ollama),
# then the platform: gateway, services and pipeline worker(s), and opens it in the browser.
# Close this window, or press Ctrl+C, to stop it.
cd "$(dirname "$0")" || exit 1

pause_and_exit() {
    echo
    read -r -p "Press Return to close this window. " _ </dev/tty
    exit "$1"
}

# Settings from .env, read literally like run.bat does (a value may contain spaces).
if [ -f .env ]; then
    while IFS='=' read -r key value; do
        key="${key%$'\r'}"; value="${value%$'\r'}"
        [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && export "$key=$value"
    done < <(cat .env; echo)   # the echo: a last line without a newline still counts
fi
# Port 8000 is left free for other apps (e.g. NetSentry). Override with COMPANION_PORT in .env.
export COMPANION_PORT="${COMPANION_PORT:-8100}"

if [ ! -x .venv/bin/python ]; then
    # macOS's own python3 is often 3.9; the project needs 3.11 or newer.
    PYTHON=""
    for candidate in python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null &&
           "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
            PYTHON="$candidate"; break
        fi
    done
    if [ -z "$PYTHON" ]; then
        echo "  Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/"
        echo "  (or: brew install python@3.13), then double-click run.command again."
        pause_and_exit 1
    fi
    echo "Creating virtual environment with $("$PYTHON" --version)..."
    if ! "$PYTHON" -m venv .venv || ! .venv/bin/python -m pip install -r requirements.txt; then
        rm -rf .venv   # so the next run starts the setup again instead of using half an environment
        echo "Setup failed - check your internet connection and try again."
        pause_and_exit 1
    fi
fi

# shellcheck source=tools/start_ollama.sh
. tools/start_ollama.sh

SCHEME=http
[ "${COMPANION_TLS:-}" = "1" ] && SCHEME=https
URL="$SCHEME://127.0.0.1:$COMPANION_PORT"
if curl -sk -o /dev/null -m 2 "$URL/health"; then
    echo "  Cognitive Companion is already running - opening it."
    open "$URL"
    exit 0
fi

# Open the browser as soon as the gateway answers, without holding up the start.
( for _ in $(seq 1 120); do
      if curl -sk -o /dev/null -m 2 "$URL/health"; then open "$URL"; break; fi
      sleep 1
  done ) &

# The launcher starts every service, restarts any that crash, and stops them all on Ctrl+C
# or when this window is closed.
exec .venv/bin/python launcher.py
