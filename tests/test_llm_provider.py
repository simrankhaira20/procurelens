"""Unit tests for service/llm_provider.py. HTTP is mocked for Ollama; the
`anthropic` client class is mocked for Claude -- no live network calls to
either provider. The sharpest test here (test_ollama_provider_never_touches_anthropic)
is the actual proof of the model-provider requirement: selecting 'ollama'
must mean the Anthropic client is never constructed, not merely unused.
"""

from unittest.mock import MagicMock, Mock, patch

import pytest

from service.llm_provider import ClaudeProvider, OllamaProvider, get_provider


# --- OllamaProvider -----------------------------------------------------------

@pytest.fixture
def ollama_provider():
    with patch("service.llm_provider.settings") as mock_settings:
        mock_settings.ollama_base_url = "http://localhost:11434"
        mock_settings.ollama_model = "llama3.1:8b"
        return OllamaProvider()


def test_ollama_generate_returns_plain_text(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {"message": {"role": "assistant", "content": "Hello there."}}
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response) as mock_post:
        result = ollama_provider.generate([{"role": "user", "content": "hi"}])

    assert result.text == "Hello there."
    assert result.tool_calls == []
    sent_body = mock_post.call_args.kwargs["json"]
    assert sent_body["model"] == "llama3.1:8b"
    assert sent_body["stream"] is False


def test_ollama_generate_parses_tool_calls(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {
        "message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "get_supplier_profile", "arguments": {"supplier_name": "Leidos"}}}
            ],
        }
    }
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "who is Leidos"}])

    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "get_supplier_profile"
    assert result.tool_calls[0].arguments == {"supplier_name": "Leidos"}


# --- PART B.7: malformed Ollama tool-call arguments must not crash generate() ---

def test_ollama_tool_call_with_json_encoded_string_arguments(ollama_provider):
    """Some models return arguments as a JSON-encoded string rather than a
    parsed object -- must be decoded, not passed through as a raw string."""
    fake_response = Mock()
    fake_response.json.return_value = {
        "message": {
            "tool_calls": [
                {"function": {"name": "get_supplier_profile", "arguments": '{"supplier_name": "Leidos"}'}}
            ],
        }
    }
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "x"}])

    assert result.tool_calls[0].arguments == {"supplier_name": "Leidos"}


def test_ollama_tool_call_with_malformed_json_string_does_not_crash(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {
        "message": {"tool_calls": [{"function": {"name": "get_supplier_profile", "arguments": "{not valid json"}}]}
    }
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "x"}])  # must not raise

    assert result.tool_calls[0].name == "get_supplier_profile"
    assert result.tool_calls[0].arguments == {}


def test_ollama_tool_call_with_arguments_as_wrong_type_does_not_crash(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {
        "message": {"tool_calls": [{"function": {"name": "get_supplier_profile", "arguments": [1, 2, 3]}}]}
    }
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "x"}])

    assert result.tool_calls[0].arguments == {}


def test_ollama_tool_call_missing_function_name_is_skipped_not_crashed(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {
        "message": {"tool_calls": [{"function": {"arguments": {"x": 1}}}]}  # no "name" at all
    }
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "x"}])

    assert result.tool_calls == []  # skipped, not a crash


def test_ollama_tool_call_entry_not_an_object_is_skipped(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {"message": {"tool_calls": ["not an object", 42]}}
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response):
        result = ollama_provider.generate([{"role": "user", "content": "x"}])  # must not raise

    assert result.tool_calls == []


def test_ollama_translates_tool_schema_to_openai_function_format(ollama_provider):
    tool = {
        "name": "get_contract_spend",
        "description": "Aggregate spend.",
        "input_schema": {"type": "object", "properties": {"naics_code": {"type": "string"}}, "required": []},
    }
    fake_response = Mock()
    fake_response.json.return_value = {"message": {"content": "ok"}}
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response) as mock_post:
        ollama_provider.generate([{"role": "user", "content": "x"}], tools=[tool])

    sent_tools = mock_post.call_args.kwargs["json"]["tools"]
    assert sent_tools[0]["type"] == "function"
    assert sent_tools[0]["function"]["name"] == "get_contract_spend"
    assert sent_tools[0]["function"]["parameters"] == tool["input_schema"]


def test_ollama_omits_tools_key_when_no_tools_given(ollama_provider):
    fake_response = Mock()
    fake_response.json.return_value = {"message": {"content": "ok"}}
    fake_response.raise_for_status.return_value = None

    with patch("service.llm_provider.requests.post", return_value=fake_response) as mock_post:
        ollama_provider.generate([{"role": "user", "content": "x"}])

    assert "tools" not in mock_post.call_args.kwargs["json"]


# --- ClaudeProvider ------------------------------------------------------------

def _fake_text_block(text):
    block = Mock()
    block.type = "text"
    block.text = text
    return block


def _fake_tool_use_block(id_, name, input_):
    block = Mock()
    block.type = "tool_use"
    block.id = id_
    block.name = name
    block.input = input_
    return block


@pytest.fixture
def claude_provider():
    with patch("service.llm_provider.settings") as mock_settings:
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.anthropic_model = "claude-haiku-4-5-20251001"
        with patch("anthropic.Anthropic") as MockAnthropic:
            mock_client = MagicMock()
            MockAnthropic.return_value = mock_client
            provider = ClaudeProvider()
            yield provider, mock_client


def test_claude_generate_returns_text(claude_provider):
    provider, mock_client = claude_provider
    mock_client.messages.create.return_value = Mock(content=[_fake_text_block("Hello from Claude.")])

    result = provider.generate([{"role": "user", "content": "hi"}])

    assert result.text == "Hello from Claude."
    assert result.tool_calls == []
    call_kwargs = mock_client.messages.create.call_args.kwargs
    assert call_kwargs["model"] == "claude-haiku-4-5-20251001"


def test_claude_generate_parses_tool_use_blocks(claude_provider):
    provider, mock_client = claude_provider
    mock_client.messages.create.return_value = Mock(
        content=[_fake_tool_use_block("tc_1", "get_top_suppliers", {"top_n": 3})]
    )

    result = provider.generate([{"role": "user", "content": "top suppliers"}])

    assert result.text == ""
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "get_top_suppliers"
    assert result.tool_calls[0].arguments == {"top_n": 3}


def test_claude_passes_tools_unchanged_no_translation(claude_provider):
    provider, mock_client = claude_provider
    mock_client.messages.create.return_value = Mock(content=[_fake_text_block("ok")])
    tool = {"name": "x", "description": "y", "input_schema": {"type": "object", "properties": {}}}

    provider.generate([{"role": "user", "content": "x"}], tools=[tool])

    assert mock_client.messages.create.call_args.kwargs["tools"] == [tool]


def test_claude_extracts_system_role_message_into_top_level_system_param(claude_provider):
    """Anthropic's API has no role='system' message -- it takes a separate
    top-level `system` kwarg. Callers (e.g. the Day 6 assistant) pass a
    system message inline like Ollama accepts; Claude must reconcile that
    difference itself, not require every caller to know about it."""
    provider, mock_client = claude_provider
    mock_client.messages.create.return_value = Mock(content=[_fake_text_block("ok")])

    provider.generate(
        [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Hello"},
        ]
    )

    call_kwargs = mock_client.messages.create.call_args.kwargs
    assert call_kwargs["system"] == "You are a helpful assistant."
    assert call_kwargs["messages"] == [{"role": "user", "content": "Hello"}]
    assert all(m.get("role") != "system" for m in call_kwargs["messages"])


def test_claude_omits_system_param_when_no_system_message_given(claude_provider):
    provider, mock_client = claude_provider
    mock_client.messages.create.return_value = Mock(content=[_fake_text_block("ok")])

    provider.generate([{"role": "user", "content": "Hello"}])

    assert "system" not in mock_client.messages.create.call_args.kwargs


# --- get_provider() factory: the actual provider-isolation guarantee ---------

def test_get_provider_returns_ollama_by_default():
    with patch("service.llm_provider.settings") as mock_settings:
        mock_settings.model_provider = "ollama"
        mock_settings.ollama_base_url = "http://localhost:11434"
        mock_settings.ollama_model = "llama3.1:8b"
        provider = get_provider()
    assert isinstance(provider, OllamaProvider)


def test_ollama_provider_never_touches_anthropic():
    """The actual proof of the model-provider requirement: selecting
    'ollama' must mean anthropic.Anthropic is never constructed -- not
    merely that its result goes unused."""
    with patch("anthropic.Anthropic") as mock_anthropic_class:
        with patch("service.llm_provider.settings") as mock_settings:
            mock_settings.model_provider = "ollama"
            mock_settings.ollama_base_url = "http://localhost:11434"
            mock_settings.ollama_model = "llama3.1:8b"
            get_provider()
        mock_anthropic_class.assert_not_called()


def test_get_provider_returns_claude_when_selected():
    with patch("anthropic.Anthropic") as mock_anthropic_class:
        with patch("service.llm_provider.settings") as mock_settings:
            mock_settings.model_provider = "anthropic"
            mock_settings.anthropic_api_key = "test-key"
            mock_settings.anthropic_model = "claude-haiku-4-5-20251001"
            provider = get_provider()
        assert isinstance(provider, ClaudeProvider)
        mock_anthropic_class.assert_called_once()
