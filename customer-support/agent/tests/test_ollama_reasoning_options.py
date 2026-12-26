from __future__ import annotations

import json
from unittest.mock import patch

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama

import customer_support_agent.graph as graph_module
from customer_support_agent.request_planning import PlannerSchema
from customer_support_agent.settings import _reasoning_setting


def test_planner_and_response_reasoning_environment_settings_are_independent(monkeypatch):
    monkeypatch.setenv("OLLAMA_PLANNER_REASONING", "true")
    monkeypatch.setenv("OLLAMA_RESPONSE_REASONING", "false")

    assert _reasoning_setting("OLLAMA_PLANNER_REASONING") is True
    assert _reasoning_setting("OLLAMA_RESPONSE_REASONING") is False


def test_chatollama_sends_think_false_for_planner_and_response_without_exposing_thinking(monkeypatch):
    monkeypatch.setattr(graph_module, "OLLAMA_PLANNER_REASONING", False)
    monkeypatch.setattr(graph_module, "OLLAMA_PLANNER_NUM_PREDICT", 128)
    requests = []

    def fake_chat_stream(self, messages, stop=None, **kwargs):
        requests.append(self._chat_params(messages, stop, **kwargs))
        content = (
            json.dumps({"intents": [{"kind": "greeting"}], "restricted_topics": []})
            if requests[-1].get("format")
            else "OK"
        )
        yield {
            "model": self.model,
            "message": {"role": "assistant", "content": content, "thinking": "private reasoning"},
            "done": True,
            "done_reason": "stop",
            "total_duration": 1,
            "load_duration": 1,
            "prompt_eval_count": 1,
            "prompt_eval_duration": 1,
            "eval_count": 2,
            "eval_duration": 1,
        }

    model = ChatOllama(model="qwen3.5:9b", temperature=0)
    planner = graph_module._build_structured_planner(model)

    with patch.object(ChatOllama, "_create_chat_stream", fake_chat_stream):
        planned = planner.invoke([
            SystemMessage(content="Return a structured plan."),
            HumanMessage(content="Hello"),
        ])
        response = model.invoke([HumanMessage(content="Reply OK")], reasoning=False)

    assert isinstance(planned["parsed"], PlannerSchema)
    assert response.content == "OK"
    assert "reasoning_content" not in response.additional_kwargs
    assert len(requests) == 2
    assert all(request["model"] == "qwen3.5:9b" for request in requests)
    assert all(request["think"] is False for request in requests)
    assert requests[0]["format"] == PlannerSchema.model_json_schema()
    assert requests[0]["options"]["num_predict"] == 128
    assert requests[0]["options"]["temperature"] == 0
    assert requests[1]["format"] is None
