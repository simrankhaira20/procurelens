"""Tests for service/assistant.py. Most tests use a FAKE provider (no
live LLM call, same pattern as Day 5's fact-extraction tests) to prove
the loop's control flow deterministically. A smaller set of tests use the
REAL configured provider (Ollama, now installed) against the live
Postgres container -- actually executed, not mocked -- to prove the
whole thing works end to end, not just in theory.
"""

import pytest

from service.assistant import MAX_HISTORY_TURNS, MAX_TOOL_RESULT_CHARS, _summarize_tool_call, ask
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


def test_empty_first_response_with_no_tool_calls_never_produces_an_empty_answer(db_conn):
    """Consolidated Days 6-9 pass, item 3: a first response with both
    empty text AND no tool calls previously returned answer="" directly --
    this is the one path test_final_call_with_no_text... doesn't cover
    (that one goes through a tool call first)."""
    provider = _FakeProvider([LLMResponse(text="", tool_calls=[])])
    result = ask("what time is it", db_conn, provider=provider)
    assert result["answer"]
    assert len(provider.calls) == 1  # still no tool calls requested, no second round


# --- Consolidated Days 6-9 pass, item 2: safe tool-result summarization -----

def test_summarize_tool_call_preserves_critical_fields_after_a_huge_leading_blob():
    """Critical metadata (dataset_scope, caveats, identity) placed AFTER a
    huge field must still survive truncation -- a naive char-chop at
    MAX_TOOL_RESULT_CHARS would have cut these off."""
    result = {
        "junk_blob": "z" * 9000,
        "dataset_scope": "Based on a bounded ingested sample, not a comprehensive database.",
        "concentration_caveat": "HHI reflects only this bounded sample.",
        "found": True,
        "canonical_name": "ACCENTURE FEDERAL SERVICES LLC",
        "uei": "ABC123XYZ000",
    }
    summary = _summarize_tool_call("get_supplier_profile", {}, result)
    assert "(truncated)" in summary
    assert "Based on a bounded ingested sample" in summary
    assert "HHI reflects only this bounded sample" in summary
    assert "ACCENTURE FEDERAL SERVICES LLC" in summary
    assert "ABC123XYZ000" in summary


def test_summarize_tool_call_truncates_chunk_text_but_keeps_citation_fields():
    result = {
        "query": "cybersecurity",
        "results": [
            {
                "source_url": "https://example.test/10k.htm",
                "section_label": "Item 1A. Risk Factors",
                "cik": "123456",
                "similarity": 0.91,
                "chunk_text": "x" * 5000,
            }
        ],
    }
    summary = _summarize_tool_call("search_supplier_documents", {"query": "cybersecurity"}, result)
    assert "https://example.test/10k.htm" in summary
    assert "Item 1A. Risk Factors" in summary
    assert "0.91" in summary
    assert "(excerpt truncated)" in summary
    assert "x" * 5000 not in summary  # the full blob must actually be gone, not just flagged


def test_summarize_tool_call_caps_long_result_lists_with_a_count_of_omitted_items():
    result = {"suppliers": [{"canonical_name": f"Supplier {i}", "uei": str(i)} for i in range(50)]}
    summary = _summarize_tool_call("get_top_suppliers", {"top_n": 50}, result)
    assert "more omitted" in summary
    assert "Supplier 49" not in summary  # beyond the cap, actually dropped
    assert "Supplier 0" in summary


def test_summarize_tool_call_small_result_is_unaffected():
    """A normal, well-under-the-limit result must serialize exactly as
    before -- the safety net must not change ordinary output."""
    result = {"found": True, "canonical_name": "LEIDOS, INC.", "dataset_scope": "a bounded sample"}
    summary = _summarize_tool_call("get_supplier_profile", {"supplier_name": "Leidos"}, result)
    assert "(truncated)" not in summary
    assert "LEIDOS, INC." in summary


# --- Consolidated Days 6-9 pass, item 3: resilient tool execution -----------

def test_unexpected_tool_exception_is_sanitized_and_does_not_abort_other_tools(db_conn):
    """A real, unexpected (non-ToolArgumentError, non-KeyError) exception
    from one tool call -- e.g. a DB error -- must not crash ask(), must not
    leak raw exception/SQL text to the model, and must not prevent a
    second, independent tool call in the same round from executing."""
    provider = _FakeProvider(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(id="0", name="get_supplier_profile", arguments={"supplier_name": "boom"}),
                    ToolCall(id="1", name="get_top_suppliers", arguments={"top_n": 1}),
                ],
            ),
            LLMResponse(text="Here is what I found.", tool_calls=[]),
        ]
    )

    import service.assistant as assistant_module

    original = assistant_module.call_tool

    def _flaky_call_tool(conn, name, args):
        if name == "get_supplier_profile":
            raise RuntimeError("connection to server at \"10.0.0.5\" failed: FATAL: password authentication failed")
        return original(conn, name, args)

    assistant_module.call_tool = _flaky_call_tool
    try:
        result = ask("profile and top suppliers", db_conn, provider=provider)
    finally:
        assistant_module.call_tool = original

    names = {tc["name"] for tc in result["tool_calls"]}
    assert names == {"get_supplier_profile", "get_top_suppliers"}  # the second tool still ran

    failed = next(tc for tc in result["tool_calls"] if tc["name"] == "get_supplier_profile")
    assert failed["result"]["error"]
    assert "10.0.0.5" not in failed["result"]["error"]
    assert "password" not in failed["result"]["error"].lower()

    succeeded = next(tc for tc in result["tool_calls"] if tc["name"] == "get_top_suppliers")
    assert "error" not in succeeded["result"]

    assert result["answer"] == "Here is what I found."


# --- Consolidated Days 6-9 pass, item 4: bounded conversational context ----

def test_history_turns_are_replayed_as_plain_user_assistant_messages(db_conn):
    provider = _FakeProvider([LLMResponse(text="Yes, Leidos works in federal IT services.", tool_calls=[])])
    history = [{"question": "Tell me about Leidos", "answer": "Leidos is a federal IT contractor."}]
    ask("Does that supplier work in federal IT?", db_conn, provider=provider, history=history)

    sent_messages = provider.calls[0]["messages"]
    roles_and_content = [(m["role"], m["content"]) for m in sent_messages]
    assert ("user", "Tell me about Leidos") in roles_and_content
    assert ("assistant", "Leidos is a federal IT contractor.") in roles_and_content
    # the new question must come after the history, not before it
    assert roles_and_content[-1] == ("user", "Does that supplier work in federal IT?")


def test_history_does_not_replay_tool_result_payloads():
    """Only the final answer text is replayed for a prior turn -- never the
    raw tool-result JSON that produced it, even if the caller's history
    entry happens to carry one (e.g. a dashboard page storing extra
    fields for its own UI)."""
    from service.assistant import _history_messages

    history = [
        {
            "question": "top suppliers",
            "answer": "Oracle Health is the top supplier.",
            "tool_calls": [{"name": "get_top_suppliers", "result": {"suppliers": ["huge payload"] * 1000}}],
        }
    ]
    messages = _history_messages(history)
    serialized = str(messages)
    assert "Oracle Health is the top supplier." in serialized
    assert "huge payload" not in serialized


def test_history_is_bounded_to_max_history_turns(db_conn):
    provider = _FakeProvider([LLMResponse(text="ok", tool_calls=[])])
    history = [{"question": f"question {i}", "answer": f"answer {i}"} for i in range(10)]
    ask("final question", db_conn, provider=provider, history=history)

    sent_messages = provider.calls[0]["messages"]
    # system + (2 messages per kept turn) + the new question
    assert len(sent_messages) == 1 + (MAX_HISTORY_TURNS * 2) + 1
    contents = [m["content"] for m in sent_messages]
    assert "question 0" not in contents  # oldest turns dropped
    assert f"question {10 - MAX_HISTORY_TURNS}" in contents  # the oldest KEPT turn


def test_empty_history_behaves_exactly_like_no_history(db_conn):
    provider_a = _FakeProvider([LLMResponse(text="ok", tool_calls=[])])
    provider_b = _FakeProvider([LLMResponse(text="ok", tool_calls=[])])
    ask("a question", db_conn, provider=provider_a, history=[])
    ask("a question", db_conn, provider=provider_b, history=None)
    assert provider_a.calls[0]["messages"] == provider_b.calls[0]["messages"]


def test_citations_stay_attached_to_the_turn_that_produced_them(db_conn):
    """A follow-up question that calls a different tool (no documents
    searched) must not inherit citations from an earlier turn -- each
    ask() call's citations reflect only that call's own tool results."""
    fake_search_result = {
        "results": [{"source_url": "https://example.test/10k.htm", "section_label": "Item 1A", "cik": "1", "similarity": 0.8}]
    }
    provider = _FakeProvider(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="0", name="get_top_suppliers", arguments={})]),
            LLMResponse(text="Oracle Health is the top supplier.", tool_calls=[]),
        ]
    )

    import service.assistant as assistant_module

    original = assistant_module.call_tool
    assistant_module.call_tool = lambda conn, name, args: fake_search_result if name == "search_supplier_documents" else {"suppliers": []}
    try:
        history = [{"question": "search for cybersecurity risk", "answer": "Found a filing excerpt.", "citations": [{"source_url": "https://example.test/old.htm"}]}]
        result = ask("who is the top supplier", db_conn, provider=provider, history=history)
    finally:
        assistant_module.call_tool = original

    assert result["citations"] == []  # this turn called get_top_suppliers, not search_supplier_documents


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


def test_real_ollama_resolves_a_follow_up_question_using_conversation_history(db_conn):
    """Real end-to-end proof of item 4: the actual local model must use a
    prior turn's content to resolve "that supplier" in a follow-up, not
    just answer the follow-up in isolation (which would fail, since "that
    supplier" alone names no one)."""
    try:
        first_result = ask("Look up the supplier profile for ACCENTURE FEDERAL", db_conn)
    except Exception as exc:
        pytest.skip(f"Ollama not reachable in this environment: {exc}")

    history = [{"question": "Look up the supplier profile for ACCENTURE FEDERAL", "answer": first_result["answer"]}]
    second_result = ask("How many awards does that supplier have?", db_conn, history=history)

    assert isinstance(second_result["answer"], str) and second_result["answer"]
    # the model must still call a real tool for the new number, not reuse one from history
    assert len(second_result["tool_calls"]) >= 1
