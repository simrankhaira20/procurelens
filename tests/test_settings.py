"""Unit tests for config/settings.py -- no DB, no network. These lock in the
model-provider contract: Ollama is the default, zero-cost path; Anthropic is
strictly opt-in and refuses to half-configure itself.
"""

import pytest

from config.settings import VALID_MODEL_PROVIDERS, Settings


def test_default_provider_is_ollama(monkeypatch):
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    s = Settings()
    assert s.model_provider == "ollama"


def test_anthropic_provider_requires_api_key(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        Settings()


def test_anthropic_provider_with_key_is_valid(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    s = Settings()
    assert s.model_provider == "anthropic"


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openai")
    with pytest.raises(ValueError, match="MODEL_PROVIDER must be one of"):
        Settings()
    assert "openai" not in VALID_MODEL_PROVIDERS
