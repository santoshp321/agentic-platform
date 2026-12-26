from __future__ import annotations

import os
from pathlib import Path

from customer_support_agent.policy_rag import DEFAULT_INDEX_PATH, DEFAULT_POLICY_PATH


def env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, str(default))).expanduser()


SUPPORT_API_BASE_URL = os.environ.get("SUPPORT_API_BASE_URL", "http://localhost:8080/api").rstrip("/")
OLLAMA_CHAT_MODEL = os.environ.get("OLLAMA_CHAT_MODEL", "deepseek-r1:8b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST") or None
OLLAMA_PLANNER_NUM_PREDICT = int(os.environ.get("OLLAMA_PLANNER_NUM_PREDICT", "512"))
if OLLAMA_PLANNER_NUM_PREDICT < 1:
    raise ValueError("OLLAMA_PLANNER_NUM_PREDICT must be a positive integer")

_planner_reasoning_setting = os.environ.get("OLLAMA_PLANNER_REASONING", "false").strip().casefold()
if _planner_reasoning_setting in {"", "auto", "default", "none"}:
    OLLAMA_PLANNER_REASONING: bool | None = None
elif _planner_reasoning_setting in {"1", "true", "yes", "on"}:
    OLLAMA_PLANNER_REASONING = True
elif _planner_reasoning_setting in {"0", "false", "no", "off"}:
    OLLAMA_PLANNER_REASONING = False
else:
    raise ValueError("OLLAMA_PLANNER_REASONING must be true, false, or auto")

AGENT_CHECKPOINT_PATH = env_path("AGENT_CHECKPOINT_PATH", Path(__file__).resolve().parents[2] / "data/agent-checkpoints.sqlite")
POLICY_INDEX_PATH = env_path("POLICY_INDEX_PATH", DEFAULT_INDEX_PATH)
POLICY_DOCUMENT_PATH = env_path("POLICY_DOCUMENT_PATH", DEFAULT_POLICY_PATH)
SUPPORT_API_TIMEOUT_SECONDS = float(os.environ.get("SUPPORT_API_TIMEOUT_SECONDS", "8"))
