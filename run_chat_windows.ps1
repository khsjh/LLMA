#Requires -Version 5.1
<#
.SYNOPSIS
    Windows용 터미널 채팅 실행 스크립트 (Docker Desktop + Ollama 필요)

.PARAMETER TableFormat
    테이블 출력 형식: xlsx (기본), csv, tsv, png, pdf

.NOTES
    실행 전 확인사항:
    1. Docker Desktop이 실행 중이어야 합니다.
    2. Ollama가 설치되고 실행 중이어야 합니다.
    3. Ollama가 모든 인터페이스에서 수신하도록 OLLAMA_HOST=0.0.0.0 이 설정되어야 합니다.
    4. PowerShell 실행 정책이 허용되어야 합니다:
       Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
#>

param(
    [ValidateSet("xlsx", "csv", "tsv", "png", "pdf")]
    [string]$TableFormat = "xlsx"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$COMPOSE_FILE = "docker-compose.windows.yml"
$LLM_MODEL = "qwen3.5:9b"
$VISION_MODEL = "qwen3.5:4b"
$EMBEDDING_MODEL = "nomic-embed-text"
$OLLAMA_URL = "http://localhost:11434"

function Write-Info { Write-Host "[INFO] $args" -ForegroundColor Cyan }
function Write-Err  { Write-Host "[ERROR] $args" -ForegroundColor Red }
function Write-Warn { Write-Host "[WARN] $args" -ForegroundColor Yellow }

# ── Docker 확인 ───────────────────────────────────────────────────────────────
Write-Info "Checking Docker..."
try {
    docker version | Out-Null
} catch {
    Write-Err "Docker is not running. Please start Docker Desktop first."
    exit 1
}

# ── Ollama 확인 ───────────────────────────────────────────────────────────────
Write-Info "Checking Ollama on Windows host ($OLLAMA_URL)..."
try {
    Invoke-WebRequest -Uri "$OLLAMA_URL/api/tags" -UseBasicParsing -TimeoutSec 5 | Out-Null
} catch {
    Write-Err "Ollama is not reachable at $OLLAMA_URL"
    Write-Err "Please make sure Ollama is running. You can start it with: ollama serve"
    exit 1
}

# ── OLLAMA_HOST 경고 ──────────────────────────────────────────────────────────
if ($env:OLLAMA_HOST -ne "0.0.0.0") {
    Write-Warn "OLLAMA_HOST is not set to 0.0.0.0."
    Write-Warn "The container may not be able to reach Ollama."
    Write-Warn "To fix: set OLLAMA_HOST=0.0.0.0 in Windows environment variables"
    Write-Warn "and restart Ollama, then re-run this script."
    Write-Warn ""
    Write-Warn "Continuing anyway - if chat fails, apply the setting above."
}

# ── 모델 확인 / Pull ──────────────────────────────────────────────────────────
Write-Info "Pulling required models if missing..."
foreach ($model in @($LLM_MODEL, $VISION_MODEL, $EMBEDDING_MODEL)) {
    Write-Info "  Checking model: $model"
    ollama pull $model
}

# ── Docker 이미지 빌드 ────────────────────────────────────────────────────────
Write-Info "Building Docker image..."
docker compose -f $COMPOSE_FILE build agent
if ($LASTEXITCODE -ne 0) {
    Write-Err "Docker build failed."
    exit 1
}

# ── Health check ──────────────────────────────────────────────────────────────
Write-Info "Running health check..."
docker compose -f $COMPOSE_FILE run --rm agent python main.py health
if ($LASTEXITCODE -ne 0) {
    Write-Err "Health check failed. Check Ollama connection and model availability."
    exit 1
}

# ── 채팅 시작 ─────────────────────────────────────────────────────────────────
Write-Info "Starting interactive chat (table-format: $TableFormat)..."
Write-Host ""
docker compose -f $COMPOSE_FILE run --rm agent python main.py chat --table-format $TableFormat
