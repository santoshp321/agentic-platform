from __future__ import annotations

from types import SimpleNamespace
import sqlite3

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from customer_support_agent.api import ChatRequest, create_app
from customer_support_agent.graph import create_graph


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
