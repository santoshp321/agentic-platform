from __future__ import annotations

import os
from pathlib import Path

from customer_support_agent.policy_rag import DEFAULT_INDEX_PATH, DEFAULT_POLICY_PATH


def env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, str(default))).expanduser()


SUPPORT_API_BASE_URL = os.environ.get("SUPPORT_API_BASE_URL", "http://localhost:8080/api").rstrip("/")
OLLAMA_CHAT_MODEL = os.environ.get("OLLAMA_CHAT_MODEL", "deepseek-r1:8b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST") or None
AGENT_CHECKPOINT_PATH = env_path("AGENT_CHECKPOINT_PATH", Path(__file__).resolve().parents[2] / "data/agent-checkpoints.sqlite")
POLICY_INDEX_PATH = env_path("POLICY_INDEX_PATH", DEFAULT_INDEX_PATH)
POLICY_DOCUMENT_PATH = env_path("POLICY_DOCUMENT_PATH", DEFAULT_POLICY_PATH)
SUPPORT_API_TIMEOUT_SECONDS = float(os.environ.get("SUPPORT_API_TIMEOUT_SECONDS", "8"))
