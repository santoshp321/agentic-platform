from __future__ import annotations

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
import sqlite3

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from customer_support_agent.api import (
    ChatRequest,
    create_app,
    summarize_tool_executions,
    summarize_tool_requests,
)
from customer_support_agent.graph import collect_current_turn_evidence, create_graph
from customer_support_agent import api as agent_api


def post(app, payload):
    endpoint = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/agent/chat")
    try:
        parsed = ChatRequest.model_validate(payload)
    except ValidationError:
        return SimpleNamespace(status_code=422, json=lambda: {})
    response = endpoint(parsed)
    return SimpleNamespace(status_code=200, json=lambda: response.model_dump(by_alias=True))


class FakeGraph:
    def __init__(self):
        self.values = {}
        self.invocations = []

    def get_state(self, config):
        return SimpleNamespace(values=self.values)

    def invoke(self, state, config):
        self.invocations.append((state, config))
        self.values = dict(state)
        return {**state, "messages": [*state["messages"], SimpleNamespace(content="Here are the order details.")]}

    def update_state(self, config, values):
        self.values.update(values)


def test_new_chat_returns_thread_id_and_passes_explicit_order_context(tmp_path):
    graph = FakeGraph()
    response = post(create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "Tell me about the order", "selectedOrderNumber": "ORD-1"})

    assert response.status_code == 200
    body = response.json()
    assert body["threadId"]
    assert body["selectedOrderNumber"] == "ORD-1"
    assert body["selectedOrderSource"] == "UI"
    assert graph.invocations[0][0]["selected_order_number"] == "ORD-1"


def test_configured_trace_handler_is_passed_to_graph(tmp_path):
    graph = FakeGraph()
    app = create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite")
    handler = object()
    app.state.langfuse_handler = handler

    response = post(app, {"message": "Explain return policy"})

    assert response.status_code == 200
    assert graph.invocations[0][1]["callbacks"] == [handler]
    assert graph.invocations[0][1]["run_name"] == "langgraph-workflow"
    assert graph.invocations[0][1]["metadata"]["ls_model_name"] == "deepseek-r1:8b"


def test_trace_tool_request_summary_keeps_names_and_discards_arguments():
    result = summarize_tool_requests([
        AIMessage(content="", tool_calls=[
            {"name": "get_order", "args": {"orderNumber": "ORD-SECRET"}, "id": "call-1"},
            {"name": "invented_tool", "args": {"private": "value"}, "id": "call-2"},
        ]),
    ])

    assert result == ["get_order", "unregistered_tool"]


def test_trace_tool_execution_summary_keeps_names_and_normalized_outcomes():
    result = summarize_tool_executions([
        ToolMessage(content='{"orderNumber":"ORD-SECRET"}', tool_call_id="call-1",
                    name="get_order", status="success"),
        ToolMessage(content="private exception and response payload", tool_call_id="call-2",
                    name="retrieve_return_policy", status="error"),
    ])

    assert result == [
        {"name": "get_order", "outcome": "success"},
        {"name": "retrieve_return_policy", "outcome": "error"},
    ]


def _capture_chat_trace(monkeypatch, environment, message, answer):
    monkeypatch.setenv("LANGFUSE_ENVIRONMENT", environment)
    captured = {"observations": [], "updates": []}

    class AnswerGraph(FakeGraph):
        def invoke(self, state, config):
            self.invocations.append((state, config))
            return {**state, "messages": [*state["messages"], AIMessage(content=answer)]}

    @contextmanager
    def safe_observation(client, *, name, as_type, input=None, metadata=None):
        class Observation:
            pass

        observation = Observation()
        captured["observations"].append({"name": name, "type": as_type, "input": input, "metadata": metadata})
        yield observation

    monkeypatch.setattr(agent_api, "safe_observation", safe_observation)
    monkeypatch.setattr(agent_api, "safe_session_context", lambda session_id: nullcontext())
    monkeypatch.setattr(
        agent_api,
        "safe_update_observation",
        lambda observation, **updates: captured["updates"].append(updates),
    )

    response = post(create_app(graph=AnswerGraph()), {"message": message})
    assert response.status_code == 200
    return captured


def test_chat_trace_includes_redacted_user_and_assistant_text_in_development(monkeypatch):
    captured = _capture_chat_trace(
        monkeypatch,
        "development",
        "Name: Alice Smith, contact alice@example.com, order ORD-SECRET",
        "I found order ORD-SECRET for alice@example.com.",
    )

    root = captured["observations"][0]
    output = captured["updates"][0]["output"]
    assert root["input"]["redactedUserMessage"] == (
        "name: [REDACTED_NAME], contact [REDACTED_EMAIL], order [REDACTED_ORDER_ID]"
    )
    assert output["redactedAssistantAnswer"] == (
        "I found order [REDACTED_ORDER_ID] for [REDACTED_EMAIL]."
    )


def test_chat_trace_omits_user_and_assistant_text_in_production(monkeypatch):
    captured = _capture_chat_trace(
        monkeypatch,
        "production",
        "Question with ORD-SECRET",
        "Answer about ORD-SECRET",
    )

    assert "redactedUserMessage" not in captured["observations"][0]["input"]
    assert "redactedAssistantAnswer" not in captured["updates"][0]["output"]


def test_explicit_null_clears_order_context_but_omission_preserves_it(tmp_path):
    graph = FakeGraph()
    graph.values = {"pending_order_candidates": [], "selected_order_number": "ORD-1", "selected_order_source": "UI"}
    response = post(create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "Explain returns", "selectedOrderNumber": None})

    assert response.status_code == 200
    assert graph.invocations[0][0]["selected_order_number"] is None
    assert graph.invocations[0][0]["selected_order_source"] is None


def test_pending_selection_rejects_arbitrary_order_without_running_graph(tmp_path):
    graph = FakeGraph()
    graph.values = {"pending_order_candidates": [{"orderNumber": "ORD-1"}, {"orderNumber": "ORD-2"}],
                    "selected_order_number": None, "selected_order_source": None}
    response = post(create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "ORD-999", "selectedOrderNumber": "ORD-999"})

    assert response.status_code == 200
    assert response.json()["pendingOrderSelection"] == graph.values["pending_order_candidates"]
    assert graph.invocations == []


def test_pending_selection_accepts_natural_language_candidate_and_resumes(tmp_path):
    graph = FakeGraph()
    graph.values = {"pending_order_candidates": [{"orderNumber": "ORD-1"}, {"orderNumber": "ORD-2"}],
                    "selected_order_number": None, "selected_order_source": None}
    response = post(create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "I mean ORD-2"})

    assert response.status_code == 200
    assert graph.invocations[0][0]["selected_order_number"] == "ORD-2"
    assert response.json()["selectedOrderSource"] == "NATURAL_LANGUAGE"


def test_blank_message_is_rejected(tmp_path):
    response = post(create_app(graph=FakeGraph(), checkpoint_path=tmp_path / "unused.sqlite"), {"message": ""})
    assert response.status_code == 422


def test_graph_error_is_logged_and_returns_safe_fallback(tmp_path, caplog):
    class BrokenGraph(FakeGraph):
        def invoke(self, state, config):
            raise RuntimeError("test graph failure")

    response = post(create_app(graph=BrokenGraph(), checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "What is my latest order?"})

    assert response.status_code == 200
    assert response.json()["needsHumanSupport"] is True
    assert "test graph failure" not in response.json()["answer"]
    assert "Agent graph execution failed" in caplog.text
    assert "test graph failure" in caplog.text


def test_sqlite_checkpointer_resumes_messages_and_selected_context(tmp_path):
    class FixedModel:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            return AIMessage(content="I can help with that order.")

    path = tmp_path / "agent.sqlite"
    first_connection = sqlite3.connect(str(path), check_same_thread=False)
    first_saver = SqliteSaver(first_connection)
    first_saver.setup()
    first_graph = create_graph(first_saver, model=FixedModel(), tools=[])
    config = {"configurable": {"thread_id": "thread-1"}}
    first_graph.invoke({"messages": [HumanMessage(content="Tell me about ORD-1")],
                        "selected_order_number": "ORD-1", "selected_order_source": "UI"}, config)
    first_connection.close()

    second_connection = sqlite3.connect(str(path), check_same_thread=False)
    second_saver = SqliteSaver(second_connection)
    second_saver.setup()
    resumed_graph = create_graph(second_saver, model=FixedModel(), tools=[])
    state = resumed_graph.get_state(config).values
    second_connection.close()

    assert [message.content for message in state["messages"] if isinstance(message, HumanMessage)] == ["Tell me about ORD-1"]
    assert state["selected_order_number"] == "ORD-1"
    assert state["selected_order_source"] == "UI"


def test_each_chat_turn_resets_evidence_and_sets_message_boundary(tmp_path):
    graph = FakeGraph()
    graph.values = {
        "messages": [HumanMessage(content="Earlier request"), ToolMessage(
            content='{"orderNumber":"ORD-OLD"}', tool_call_id="old-call", name="get_order")],
        "turn_evidence": [{"evidence_id": "old-call", "source": "get_order",
                           "outcome": "success", "payload": {"orderNumber": "ORD-OLD"}}],
    }

    response = post(create_app(graph=graph, checkpoint_path=tmp_path / "unused.sqlite"),
                    {"message": "What is my refund status?"})

    assert response.status_code == 200
    invoked_state = graph.invocations[0][0]
    assert invoked_state["turn_start_index"] == 2
    assert invoked_state["turn_evidence"] == []
    assert invoked_state["request_plan"] is None


def test_current_turn_evidence_excludes_previous_tool_results_and_records_current_result():
    old_result = ToolMessage(content='{"orderNumber":"ORD-OLD"}', tool_call_id="old-call", name="get_order")
    current_result = ToolMessage(content='{"status":"REFUND_SUCCESS"}', tool_call_id="new-call",
                                 name="get_order", status="success")
    state = {
        "messages": [HumanMessage(content="Earlier"), old_result,
                     HumanMessage(content="Now"), current_result],
        "turn_start_index": 2,
        "turn_evidence": [],
    }

    evidence = collect_current_turn_evidence(state)

    assert evidence == [{"evidence_id": "new-call", "source": "get_order", "outcome": "success",
                         "payload": {"status": "REFUND_SUCCESS"}}]


def test_current_turn_evidence_preserves_normalized_source_error():
    result = ToolMessage(content='{"sourceError":"stale_policy_index"}', tool_call_id="policy-call",
                         name="retrieve_return_policy")
    evidence = collect_current_turn_evidence({
        "messages": [HumanMessage(content="Explain policy"), result],
        "turn_start_index": 0,
        "turn_evidence": [],
    })

    assert evidence == [{"evidence_id": "policy-call", "source": "retrieve_return_policy",
                         "outcome": "error", "payload": {"sourceError": "stale_policy_index"},
                         "error_kind": "stale_policy_index"}]


def test_graph_does_not_include_prior_turn_messages_in_model_context():
    class RecordingModel:
        seen_messages = None

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.seen_messages = messages
            return AIMessage(content="I need current information to help.")

    model = RecordingModel()
    graph = create_graph(model=model, tools=[])
    result = graph.invoke({
        "messages": [HumanMessage(content="Earlier order question"),
                     AIMessage(content="The old order was delivered."),
                     HumanMessage(content="Current refund question")],
        "turn_start_index": 2,
        "turn_evidence": [],
    })

    assert [message.content for message in model.seen_messages if isinstance(message, HumanMessage)] == [
        "Current refund question"
    ]
    assert all(message.content != "The old order was delivered." for message in model.seen_messages)
    assert result["turn_model_call_count"] == 1
