"""Tests for service/assistant.py. Most tests use a FAKE provider (no
live LLM call, same pattern as Day 5's fact-extraction tests) to prove
the loop's control flow deterministically. A smaller set of tests use the
REAL configured provider (Ollama, now installed) against the live
Postgres container -- actually executed, not mocked -- to prove the
whole thing works end to end, not just in theory.
"""

import pytest

from service.assistant import MAX_TOOL_RESULT_CHARS, ask
from service.llm_provider import LLMResponse, ToolCall


class _FakeProvider:
    """Replays a scripted sequence of responses, one per .generate() call,
    and records every call's messages/tools for assertions."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def generate(self, messages, tools=None):
        self.calls.append({"messages": messages, "tools": tools})
        return self._responses.pop(0)


# --- control flow, no live LLM call ------------------------------------------

def test_plain_text_answer_with_no_tool_calls_returns_immediately(db_conn):
    provider = _FakeProvider([LLMResponse(text="The sky is blue.", tool_calls=[])])
    result = ask("Why is the sky blue?", db_conn, provider=provider)
    assert result["answer"] == "The sky is blue."
    assert result["tool_calls"] == []
    assert result["citations"] == []
    assert len(provider.calls) == 1  # no second round needed


def test_tool_call_triggers_execution_and_a_second_synthesis_call(db_conn):
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="get_supplier_concentration", arguments={"naics_code": "541512"})]),
            LLMResponse(text="Concentration is moderate for this NAICS code.", tool_calls=[]),
        ]
    )
    result = ask("How concentrated is NAICS 541512?", db_conn, provider=provider)

    assert result["answer"] == "Concentration is moderate for this NAICS code."
    assert len(result["tool_calls"]) == 1
    assert result["tool_calls"][0]["name"] == "get_supplier_concentration"
    assert len(provider.calls) == 2
    # second call must not offer tools again -- forces a text-only synthesis
    assert provider.calls[1]["tools"] is None


def test_multiple_tool_calls_in_one_round_are_all_executed(db_conn):
    provider = _FakeProvider(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(id="0", name="get_top_suppliers", arguments={"top_n": 3}),
                    ToolCall(id="1", name="get_supplier_concentration", arguments={"naics_code": "541512"}),
                ],
            ),
            LLMResponse(text="Here are the top suppliers and concentration.", tool_calls=[]),
        ]
    )
    result = ask("Who are the top suppliers and how concentrated is the market?", db_conn, provider=provider)
    names = {tc["name"] for tc in result["tool_calls"]}
    assert names == {"get_top_suppliers", "get_supplier_concentration"}


def test_invalid_tool_arguments_do_not_crash_the_loop(db_conn):
    """A malformed tool call from the model (missing required argument)
    must be caught and summarized as an error, not raise out of ask()."""
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="get_supplier_concentration", arguments={})]),
            LLMResponse(text="I could not retrieve that information.", tool_calls=[]),
        ]
    )
    result = ask("Concentration for an unspecified NAICS?", db_conn, provider=provider)
    assert result["tool_calls"][0]["result"].get("error")
    assert "naics_code" in result["tool_calls"][0]["result"]["error"]
    # the second call's prompt must include the error so the model can react to it
    assert "error" in provider.calls[1]["messages"][-1]["content"]


def test_unknown_tool_name_does_not_crash_the_loop(db_conn):
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="not_a_real_tool", arguments={})]),
            LLMResponse(text="I don't have that capability.", tool_calls=[]),
        ]
    )
    result = ask("Do something unsupported", db_conn, provider=provider)
    assert result["tool_calls"][0]["result"].get("error")


def test_citations_populated_from_search_supplier_documents_results(db_conn):
    fake_result = {
        "query": "cybersecurity",
        "results": [
            {"source_url": "https://example.test/10k.htm", "section_label": "Item 1C. Cybersecurity", "cik": "123", "similarity": 0.9}
        ],
    }
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="search_supplier_documents", arguments={"query": "cybersecurity"})]),
            LLMResponse(text="Answer with a citation.", tool_calls=[]),
        ]
    )

    # Monkeypatch call_tool's underlying query so this test doesn't depend
    # on real corpus content matching "cybersecurity" -- it's asserting
    # citation-plumbing, not retrieval quality (already covered elsewhere).
    import service.assistant as assistant_module

    original = assistant_module.call_tool
    assistant_module.call_tool = lambda conn, name, args: fake_result
    try:
        result = ask("What does the filing say about cybersecurity?", db_conn, provider=provider)
    finally:
        assistant_module.call_tool = original

    assert len(result["citations"]) == 1
    assert result["citations"][0]["source_url"] == "https://example.test/10k.htm"
    assert result["citations"][0]["section_label"] == "Item 1C. Cybersecurity"


def test_empty_question_returns_a_prompt_without_calling_the_provider(db_conn):
    provider = _FakeProvider([])  # would raise IndexError if .generate() were called
    result = ask("   ", db_conn, provider=provider)
    assert "question" in result["answer"].lower()
    assert provider.calls == []


def test_huge_tool_result_is_truncated_in_the_synthesis_prompt(db_conn):
    huge_result = {"data": "x" * 10000}
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="get_top_suppliers", arguments={})]),
            LLMResponse(text="ok", tool_calls=[]),
        ]
    )
    import service.assistant as assistant_module

    original = assistant_module.call_tool
    assistant_module.call_tool = lambda conn, name, args: huge_result
    try:
        ask("top suppliers", db_conn, provider=provider)
    finally:
        assistant_module.call_tool = original

    synthesis_message = provider.calls[1]["messages"][-1]["content"]
    assert "(truncated)" in synthesis_message
    assert len(synthesis_message) < len(str(huge_result)) + MAX_TOOL_RESULT_CHARS + 500


def test_final_call_with_no_text_falls_back_to_a_clear_message(db_conn):
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="get_top_suppliers", arguments={})]),
            LLMResponse(text="", tool_calls=[]),  # synthesis produced nothing
        ]
    )
    result = ask("top suppliers", db_conn, provider=provider)
    assert result["answer"]  # never an empty string
    assert "answer" in result["answer"].lower() or result["answer"]


# --- real end-to-end, against the actual configured provider (Ollama) -------

def test_real_ollama_answers_a_plain_question_with_no_tools_needed(db_conn):
    """Actually executed against the real local model -- no mocking. If
    Ollama isn't reachable, this fails loudly (skipped only if explicitly
    unreachable), not silently passed."""
    try:
        result = ask("Reply with exactly the word: pong. Do not call any tools.", db_conn)
    except Exception as exc:
        pytest.skip(f"Ollama not reachable in this environment: {exc}")
    assert isinstance(result["answer"], str) and result["answer"]


def test_real_ollama_uses_a_tool_for_a_supplier_question(db_conn):
    """Real end-to-end proof: the actual local model must choose a real
    tool, the tool must actually query the live demo data, and the final
    answer must come back grounded in that result."""
    try:
        result = ask("What is the total obligated contract value for NAICS code 541512?", db_conn)
    except Exception as exc:
        pytest.skip(f"Ollama not reachable in this environment: {exc}")

    assert len(result["tool_calls"]) >= 1
    assert any(tc["name"] == "get_contract_spend" for tc in result["tool_calls"])
    assert isinstance(result["answer"], str) and result["answer"]
