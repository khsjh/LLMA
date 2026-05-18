from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
import os

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def apply_no_cloud_policy() -> None:
    os.environ["OLLAMA_NO_CLOUD"] = "1"


def load_config(path: str | Path | None = None) -> Dict[str, Any]:
    config_path = Path(path) if path is not None else PROJECT_ROOT / "config.yaml"
    with config_path.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    return apply_runtime_env_overrides(cfg)


def apply_runtime_env_overrides(cfg: Dict[str, Any]) -> Dict[str, Any]:
    runtime_cfg = cfg.setdefault("runtime", {})
    base_url = os.getenv(
        "OLLAMA_BASE_URL",
        runtime_cfg.get("ollama_base_url", "http://localhost:11434"),
    ).rstrip("/")

    runtime_cfg["ollama_base_url"] = base_url
    runtime_cfg["llm_endpoint"] = f"{base_url}/api/chat"
    runtime_cfg["embedding_endpoint"] = f"{base_url}/api/embed"

    timeout_env_map = {
        "request_timeout_seconds": "OLLAMA_REQUEST_TIMEOUT_SECONDS",
        "chat_timeout_seconds": "OLLAMA_CHAT_TIMEOUT_SECONDS",
        "embedding_timeout_seconds": "OLLAMA_EMBEDDING_TIMEOUT_SECONDS",
        "vision_timeout_seconds": "OLLAMA_VISION_TIMEOUT_SECONDS",
    }
    for key, env_key in timeout_env_map.items():
        value = os.getenv(env_key)
        if value is not None:
            runtime_cfg[key] = int(value)

    runtime_cfg.setdefault("request_timeout_seconds", 1200)
    runtime_cfg.setdefault("chat_timeout_seconds", runtime_cfg["request_timeout_seconds"])
    runtime_cfg.setdefault("embedding_timeout_seconds", runtime_cfg["request_timeout_seconds"])
    runtime_cfg.setdefault("vision_timeout_seconds", runtime_cfg["request_timeout_seconds"])
    runtime_cfg["allow_cloud_offload"] = False
    runtime_cfg["disable_ollama_cloud"] = True
    runtime_cfg["ollama_no_cloud_env"] = "1"
    apply_no_cloud_policy()
    return cfg


def resolve_path(path: str | Path) -> Path:
    p = Path(path)
    if p.is_absolute():
        return p
    return PROJECT_ROOT / p


def ensure_project_dirs(cfg: Dict[str, Any]) -> None:
    for path in [
        cfg.get("outputs", {}).get("figure_dir", "./outputs"),
        cfg.get("uploads", {}).get("user_input_dir", "./data/user_inputs"),
        cfg.get("uploads", {}).get("web_upload_dir", "./data/web_uploads"),
        cfg.get("rag", {}).get("persist_directory", "./vector_store/chroma"),
        Path(cfg.get("web", {}).get("database_path", "./data/web_app.sqlite3")).parent,
    ]:
        resolve_path(path).mkdir(parents=True, exist_ok=True)

    for doc_dir in cfg.get("rag", {}).get("doc_dirs", {}).values():
        resolve_path(doc_dir).mkdir(parents=True, exist_ok=True)
