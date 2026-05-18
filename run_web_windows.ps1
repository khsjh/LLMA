#Requires -Version 5.1
<#
.SYNOPSIS
    Windows용 웹 서버 실행 스크립트 (Docker Desktop + Ollama 필요)

.NOTES
    실행 전 확인사항:
    1. Docker Desktop이 실행 중이어야 합니다.
    2. Ollama가 설치되고 실행 중이어야 합니다.
    3. Ollama가 모든 인터페이스에서 수신하도록 OLLAMA_HOST=0.0.0.0 이 설정되어야 합니다.
       (시스템 환경변수에 설정하거나, 이 스크립트 실행 전 PowerShell 세션에서 설정)
    4. PowerShell 실행 정책이 허용되어야 합니다:
       Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
#>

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

# ── WEB_SESSION_SECRET ────────────────────────────────────────────────────────
if (-not $env:WEB_SESSION_SECRET) {
    try {
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $env:WEB_SESSION_SECRET = ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLower()
        Write-Info "Generated temporary WEB_SESSION_SECRET for this session."
    } catch {
        $env:WEB_SESSION_SECRET = [System.Guid]::NewGuid().ToString("N") + [System.Guid]::NewGuid().ToString("N")
        Write-Warn "Fallback WEB_SESSION_SECRET generated (less random)."
    }
}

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
    $response = Invoke-WebRequest -Uri "$OLLAMA_URL/api/tags" -UseBasicParsing -TimeoutSec 5
} catch {
    Write-Err "Ollama is not reachable at $OLLAMA_URL"
    Write-Err "Please make sure Ollama is running. You can start it with: ollama serve"
    exit 1
}

# ── OLLAMA_HOST 경고 ──────────────────────────────────────────────────────────
# Docker 컨테이너에서 host.docker.internal 로 Ollama에 접속하려면
# Ollama가 0.0.0.0에 바인딩되어야 합니다.
if ($env:OLLAMA_HOST -ne "0.0.0.0") {
    Write-Warn "OLLAMA_HOST is not set to 0.0.0.0."
    Write-Warn "The container may not be able to reach Ollama."
    Write-Warn "To fix: set OLLAMA_HOST=0.0.0.0 in Windows environment variables"
    Write-Warn "and restart Ollama, then re-run this script."
    Write-Warn ""
    Write-Warn "Continuing anyway - if requests fail, apply the setting above."
}

# ── 모델 확인 / Pull ──────────────────────────────────────────────────────────
Write-Info "Pulling required models if missing..."
foreach ($model in @($LLM_MODEL, $VISION_MODEL, $EMBEDDING_MODEL)) {
    Write-Info "  Checking model: $model"
    ollama pull $model
}

# ── Docker 이미지 빌드 ────────────────────────────────────────────────────────
Write-Info "Building Docker image..."
docker compose -f $COMPOSE_FILE build web
if ($LASTEXITCODE -ne 0) {
    Write-Err "Docker build failed."
    exit 1
}

# ── 웹 서버 시작 ──────────────────────────────────────────────────────────────
Write-Info "Starting web server..."
Write-Info "Access: http://localhost:8000"
Write-Info "Press Ctrl+C to stop."
Write-Host ""

docker compose -f $COMPOSE_FILE up web
