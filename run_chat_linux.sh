#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="docker-compose.agent.yml"

export LOCAL_UID="$(id -u)"
export LOCAL_GID="$(id -g)"

LLM_MODEL="qwen3.5:9b"
VISION_MODEL="qwen3.5:4b"
EMBEDDING_MODEL="nomic-embed-text"

log() { echo "[INFO] $*"; }
err() { echo "[ERROR] $*" >&2; }

log "Checking Docker..."
docker version >/dev/null

log "Checking Ollama on Linux host..."
if ! command -v ollama >/dev/null 2>&1; then
  err "Ollama is not installed on the host."
  exit 1
fi

if ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  log "Ollama server is not responding. Trying to start it..."
  if command -v systemctl >/dev/null 2>&1; then
    sudo systemctl start ollama || true
    sleep 3
  fi
  if ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    nohup ollama serve > /tmp/local_ai_math_bio_agent_ollama.log 2>&1 &
    sleep 5
  fi
fi

if ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  err "Ollama server is not reachable at http://127.0.0.1:11434"
  exit 1
fi

log "Pulling required models if missing..."
ollama pull "${LLM_MODEL}"
ollama pull "${VISION_MODEL}"
ollama pull "${EMBEDDING_MODEL}"

log "Building Docker image..."
docker compose -f "${COMPOSE_FILE}" build agent

log "Running health check..."
docker compose -f "${COMPOSE_FILE}" run --rm agent python main.py health

log "Starting interactive chat..."
docker compose -f "${COMPOSE_FILE}" run --rm agent python main.py chat
