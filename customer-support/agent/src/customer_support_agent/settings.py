from __future__ import annotations

import os
from pathlib import Path

from customer_support_agent.policy_rag import DEFAULT_INDEX_PATH, DEFAULT_POLICY_PATH


def env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, str(default))).expanduser()


SUPPORT_API_BASE_URL = os.environ.get("SUPPORT_API_BASE_URL", "http://localhost:8080/api").rstrip("/")
SUPPORT_API_TIMEOUT_SECONDS = float(os.environ.get("SUPPORT_API_TIMEOUT_SECONDS", "8"))
OLLAMA_CHAT_MODEL = os.environ.get("OLLAMA_CHAT_MODEL", "qwen3.5:9b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST") or None
OLLAMA_EMBEDDING_TIMEOUT_SECONDS = float(os.environ.get("OLLAMA_EMBEDDING_TIMEOUT_SECONDS", "30"))
if OLLAMA_EMBEDDING_TIMEOUT_SECONDS <= 0:
    raise ValueError("OLLAMA_EMBEDDING_TIMEOUT_SECONDS must be positive")
PRODUCT_MATCH_MIN_SCORE = float(os.environ.get("PRODUCT_MATCH_MIN_SCORE", "0.55"))
if not 0 <= PRODUCT_MATCH_MIN_SCORE <= 1:
    raise ValueError("PRODUCT_MATCH_MIN_SCORE must be between 0 and 1")
PRODUCT_MATCH_SCORE_MARGIN = float(os.environ.get("PRODUCT_MATCH_SCORE_MARGIN", "0.08"))
if not 0 <= PRODUCT_MATCH_SCORE_MARGIN <= 1:
    raise ValueError("PRODUCT_MATCH_SCORE_MARGIN must be between 0 and 1")
PRODUCT_SEARCH_LIMIT = int(os.environ.get("PRODUCT_SEARCH_LIMIT", "5"))
if not 1 <= PRODUCT_SEARCH_LIMIT <= 20:
    raise ValueError("PRODUCT_SEARCH_LIMIT must be between 1 and 20")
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
PRODUCT_INDEX_PATH = env_path("PRODUCT_INDEX_PATH", DEFAULT_INDEX_PATH)
POLICY_DOCUMENT_PATH = env_path("POLICY_DOCUMENT_PATH", DEFAULT_POLICY_PATH)
