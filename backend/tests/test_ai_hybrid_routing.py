"""Hybrid routing tests for MediFlow AI assistant.

These tests use the existing fake provider pattern (no real LLM calls) to verify
routing decisions and tool usage. Runtime/manual verification uses real Ollama.
"""

from app.services.ai_assistant import classify_query
from app.services.llm import LLMResponse, ToolCall


class FakeProvider:
    name = "fake"

    def __init__(self, responses=None, default="General answer from model."):
        self.responses = list(responses or [])
        self.default = default
        self.calls = []

    def complete(self, messages, tools=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self.responses:
            return LLMResponse(content=self.default)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def stream(self, messages, tools=None):
        # deterministic-first path uses _provider_stream -> stream()
        response = self.complete(messages, tools=tools)
        if response.content:
            yield type("Chunk", (), {"delta": response.content, "response": None})()
        yield type("Chunk", (), {"delta": "", "response": response})()


def _chat(client, headers, payload):
    return client.post("/api/ai/chat", json=payload, headers=headers)


def test_classify_query_categories():
    assert classify_query("Which medicines are expiring?") == "BUSINESS_QUERY"
    assert classify_query("What does our uploaded policy say about near-expiry medicines?") == "DOCUMENT_QUERY"
    assert classify_query("Explain machine learning.") == "GENERAL_QUERY"
    assert classify_query("Tell me a joke.") == "GENERAL_QUERY"
    assert classify_query("What is the weather today?") == "OUT_OF_SCOPE_QUERY"


def test_business_query_uses_db_tools_not_rag_only(client, admin_headers, app):
    provider = FakeProvider(default="Business answer")
    app.extensions["llm_provider"] = provider
    try:
        resp = _chat(client, admin_headers, {"message": "Which medicines are expiring soon?"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["route"] == "BUSINESS_QUERY"
        assert "get_expiring_medicines" in [c["name"] for c in body["tool_calls"]]
        assert "search_knowledge_documents" not in [c["name"] for c in body["tool_calls"]]
        # grounded path may call provider; but must not be a no-tool general shortcut without tools
        assert len(provider.calls) >= 1
    finally:
        app.extensions.pop("llm_provider", None)


def test_document_query_uses_rag_tool(client, admin_headers, app):
    provider = FakeProvider(default="Policy answer with citation.")
    app.extensions["llm_provider"] = provider
    try:
        resp = _chat(client, admin_headers, {"message": "What does our uploaded policy say?"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["route"] == "DOCUMENT_QUERY"
        assert "search_knowledge_documents" in [c["name"] for c in body["tool_calls"]]
    finally:
        app.extensions.pop("llm_provider", None)


def test_general_query_uses_ollama_without_db_or_rag(client, admin_headers, app):
    provider = FakeProvider(default="Machine learning is a field of AI.")
    app.extensions["llm_provider"] = provider
    try:
        resp = _chat(client, admin_headers, {"message": "Explain machine learning."})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["route"] == "GENERAL_QUERY"
        assert [c["name"] for c in body["tool_calls"]] == []
        assert body["sources"] == []
        assert body["answer"] == "Machine learning is a field of AI."
        # provider called once, no tools
        assert len(provider.calls) == 1
        assert provider.calls[0]["tools"] is None
    finally:
        app.extensions.pop("llm_provider", None)


def test_out_of_scope_query_answers_honestly_without_db_or_rag(client, admin_headers, app):
    provider = FakeProvider(default="I don't have live weather access. Please check a weather service.")
    app.extensions["llm_provider"] = provider
    try:
        resp = _chat(client, admin_headers, {"message": "What is the weather today?"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["route"] == "OUT_OF_SCOPE_QUERY"
        assert [c["name"] for c in body["tool_calls"]] == []
        assert body["sources"] == []
        assert "weather" in body["answer"].lower()
        assert len(provider.calls) == 1
        assert provider.calls[0]["tools"] is None
    finally:
        app.extensions.pop("llm_provider", None)


def test_mixed_business_and_document_query_uses_both(client, admin_headers, app):
    provider = FakeProvider(default="Expiring medicines... Policy says quarantine...")
    app.extensions["llm_provider"] = provider
    try:
        resp = _chat(client, admin_headers, {"message": "Which medicines are expiring soon, and what does the uploaded policy recommend for handling them?"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["route"] == "BUSINESS_QUERY"
        assert "get_expiring_medicines" in [c["name"] for c in body["tool_calls"]]
        assert "search_knowledge_documents" in [c["name"] for c in body["tool_calls"]]
    finally:
        app.extensions.pop("llm_provider", None)
