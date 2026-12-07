import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

VALID_MODEL_PROVIDERS = {"ollama", "anthropic"}


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


@dataclass(frozen=True)
class Settings:
    """Reads os.environ fresh on every instantiation (via default_factory),
    not once at import time -- plain `str = os.environ.get(...)` defaults
    would bake in whatever the environment was when this module first loaded.
    """

    database_url: str = field(
        default_factory=lambda: _env(
            "DATABASE_URL",
            "postgresql://supplier_intel:supplier_intel@localhost:5432/supplier_intel",
        )
    )

    # Model provider selection (Day 5). Defaults to 'ollama' so the project is fully
    # demonstrable with zero API spend -- Anthropic is opt-in, not assumed.
    model_provider: str = field(default_factory=lambda: _env("MODEL_PROVIDER", "ollama").strip().lower())
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    ollama_base_url: str = field(default_factory=lambda: _env("OLLAMA_BASE_URL", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", "llama3.1:8b"))
    # Haiku, not a larger model: this is a cost-conscious portfolio demo, and
    # Ollama is the default path anyway -- Claude is the opt-in upgrade.
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"))

    sec_edgar_user_agent: str = field(default_factory=lambda: _env("SEC_EDGAR_USER_AGENT"))

    def __post_init__(self):
        if self.model_provider not in VALID_MODEL_PROVIDERS:
            raise ValueError(
                f"MODEL_PROVIDER must be one of {sorted(VALID_MODEL_PROVIDERS)}, "
                f"got {self.model_provider!r}"
            )
        if self.model_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError(
                "MODEL_PROVIDER=anthropic requires ANTHROPIC_API_KEY to be set. "
                "Use MODEL_PROVIDER=ollama for zero-cost local development."
            )


settings = Settings()
