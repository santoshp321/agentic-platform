from __future__ import annotations

import os
from pathlib import Path

from customer_support_agent.policy_rag import DEFAULT_INDEX_PATH, DEFAULT_POLICY_PATH


def env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, str(default))).expanduser()


SUPPORT_API_BASE_URL = os.environ.get("SUPPORT_API_BASE_URL", "http://localhost:8080/api").rstrip("/")
OLLAMA_CHAT_MODEL = os.environ.get("OLLAMA_CHAT_MODEL", "qwen3.5:9b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST") or None
OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "8192"))
if OLLAMA_NUM_CTX < 1:
    raise ValueError("OLLAMA_NUM_CTX must be a positive integer")
OLLAMA_PLANNER_NUM_PREDICT = int(os.environ.get("OLLAMA_PLANNER_NUM_PREDICT", "512"))
if OLLAMA_PLANNER_NUM_PREDICT < 1:
    raise ValueError("OLLAMA_PLANNER_NUM_PREDICT must be a positive integer")


def _reasoning_setting(name: str) -> bool | None:
    value = os.environ.get(name, "false").strip().casefold()
    if value in {"", "auto", "default", "none"}:
        return None
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true, false, or auto")


OLLAMA_PLANNER_REASONING = _reasoning_setting("OLLAMA_PLANNER_REASONING")
OLLAMA_RESPONSE_REASONING = _reasoning_setting("OLLAMA_RESPONSE_REASONING")

AGENT_CHECKPOINT_PATH = env_path("AGENT_CHECKPOINT_PATH", Path(__file__).resolve().parents[2] / "data/agent-checkpoints.sqlite")
POLICY_INDEX_PATH = env_path("POLICY_INDEX_PATH", DEFAULT_INDEX_PATH)
POLICY_DOCUMENT_PATH = env_path("POLICY_DOCUMENT_PATH", DEFAULT_POLICY_PATH)
SUPPORT_API_TIMEOUT_SECONDS = float(os.environ.get("SUPPORT_API_TIMEOUT_SECONDS", "8"))
