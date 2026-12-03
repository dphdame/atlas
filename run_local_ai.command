#!/usr/bin/env bash
# ATLAS Local-AI Launcher (macOS / Linux)
# Exports OLLAMA_NO_CLOUD=1 for this session and launches ATLAS bound strictly to localhost.
# Note: Setting OLLAMA_NO_CLOUD=1 here does NOT alter or inspect an already-running Ollama daemon.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

export OLLAMA_NO_CLOUD=1
export OLLAMA_HOST="127.0.0.1:11434"

warn_if_ollama_already_running() {
  if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 1 "http://127.0.0.1:11434/api/version" >/dev/null 2>&1; then
    echo "Notice: An Ollama daemon is already running on 127.0.0.1:11434."
    echo "        ATLAS sets OLLAMA_NO_CLOUD=1 for this launcher and rejects cloud-backed model"
    echo "        metadata, but it cannot verify or change an already-running daemon's environment."
    echo "        To enforce OLLAMA_NO_CLOUD=1 inside Ollama itself, restart Ollama with:"
    echo "          OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve"
  fi
}

if [[ "${1:-}" == "--check-only" ]]; then
  ./run.command --check-only
  if command -v ollama >/dev/null 2>&1; then
    echo "Local Ollama client detected: $(ollama --version 2>&1 | head -n 1)"
    warn_if_ollama_already_running
  else
    echo "Note: Ollama not installed yet. ATLAS still runs in deterministic mode; install Ollama to enable AI Helper."
  fi
  exit 0
fi

./run.command --check-only
warn_if_ollama_already_running
exec .venv/bin/streamlit run app.py --server.address=localhost --browser.gatherUsageStats=false
