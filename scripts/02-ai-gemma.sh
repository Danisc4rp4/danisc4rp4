#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 02-ai-gemma.sh — Install & configure Google Gemma locally on Apple Silicon
# Runs Ollama natively on macOS (GPU Metal) and exposes it to the K3s cluster
# via http://host.k3d.internal:11434
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GEMMA_MODEL="${GEMMA_MODEL:-gemma3:12b}"
CUSTOM_MODEL="${CUSTOM_MODEL:-danisc4rp4-coder}"
MODELFILE="${REPO_ROOT}/ai/Modelfile.danisc4rp4-coder"

echo "==> [1/5] Checking Homebrew & Ollama..."
if ! command -v ollama >/dev/null 2>&1; then
  echo "    Installing Ollama via Homebrew..."
  brew install ollama
else
  echo "    ✓ Ollama already installed: $(ollama --version)"
fi

echo "==> [2/5] Ensuring Ollama daemon listens on 0.0.0.0:11434 (for macOS + K3d pods)..."
# Configure launchd / brew service env so k3d pods can reach http://host.k3d.internal:11434
launchctl setenv OLLAMA_HOST "0.0.0.0:11434" || true

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "    Starting Ollama in background with OLLAMA_HOST=0.0.0.0:11434..."
  OLLAMA_HOST="0.0.0.0:11434" nohup ollama serve >/tmp/ollama-danisc4rp4.log 2>&1 &
  for _ in $(seq 1 30); do
    if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "✗ Ollama did not start in time. Check /tmp/ollama-danisc4rp4.log" >&2
  exit 1
fi
echo "    ✓ Ollama API is live on port 11434"

echo "==> [3/5] Pulling base Google Gemma model (${GEMMA_MODEL})..."
ollama pull "${GEMMA_MODEL}"

echo "==> [4/5] Building custom coding model '${CUSTOM_MODEL}' from ${MODELFILE}..."
if [[ "${GEMMA_MODEL}" != "gemma3:12b" ]]; then
  TMP_MODELFILE="$(mktemp)"
  sed "s|^FROM gemma3:12b|FROM ${GEMMA_MODEL}|" "${MODELFILE}" > "${TMP_MODELFILE}"
  ollama create "${CUSTOM_MODEL}" -f "${TMP_MODELFILE}"
  rm -f "${TMP_MODELFILE}"
else
  ollama create "${CUSTOM_MODEL}" -f "${MODELFILE}"
fi

echo "==> [5/5] Running quick coding smoke-test on GPU Metal..."
ollama run "${CUSTOM_MODEL}" "Scrivi una funzione Python di 3 righe che calcola la media di una lista di float e gestisce la lista vuota. Solo codice."

echo ""
echo "✓ Gemma (${GEMMA_MODEL}) e il modello custom '${CUSTOM_MODEL}' sono pronti!"
echo "  • Chat da terminale:   make ai-chat"
echo "  • API per K3s pods:    http://host.k3d.internal:11434"
