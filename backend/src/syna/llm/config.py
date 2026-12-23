"""Instance defaults of the model slots, from environment variables (see ``.env.example``)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from syna import net
from syna.config import ROOT_DIR, get_settings
from syna.llm.types import ModelConfig, ProviderName, Slot

OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODELS: dict[ProviderName, dict[Slot, str]] = {
    "anthropic": {"chat": "claude-opus-5-5", "fast": "claude-haiku-5-5"},
    "openai_compatible": {
        "chat": "gpt-5.5",
        "fast": "gpt-5.4-mini",
        "embedding": "text-embedding-3-small",
    },
}


class ModelEnvironment(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    openai_api_key: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")
    anthropic_api_key: SecretStr | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    llm_provider: Literal["anthropic", "openai_compatible"] | None = Field(
        default=None, alias="SYNA_LLM_PROVIDER"
    )
    llm_base_url: str | None = Field(default=None, alias="SYNA_LLM_BASE_URL")
    llm_api_key: SecretStr | None = Field(default=None, alias="SYNA_LLM_API_KEY")
    llm_chat_model: str | None = Field(default=None, alias="SYNA_LLM_CHAT_MODEL")
    llm_fast_model: str | None = Field(default=None, alias="SYNA_LLM_FAST_MODEL")
    # Whether an OpenAI-compatible chat or fast model accepts tools; Anthropic models do.
    llm_tools: bool = Field(default=False, alias="SYNA_LLM_TOOLS")
    embedding_base_url: str = Field(default=OPENAI_BASE_URL, alias="SYNA_EMBEDDING_BASE_URL")
    embedding_api_key: SecretStr | None = Field(default=None, alias="SYNA_EMBEDDING_API_KEY")
    embedding_model: str = Field(
        default=DEFAULT_MODELS["openai_compatible"]["embedding"], alias="SYNA_EMBEDDING_MODEL"
    )
    # Writes out voice messages. Without a model or a key they stay audio only.
    transcription_model: str | None = Field(default=None, alias="SYNA_TRANSCRIPTION_MODEL")
    transcription_base_url: str = Field(
        default=OPENAI_BASE_URL, alias="SYNA_TRANSCRIPTION_BASE_URL"
    )
    transcription_api_key: SecretStr | None = Field(
        default=None, alias="SYNA_TRANSCRIPTION_API_KEY"
    )


@lru_cache
def get_environment() -> ModelEnvironment:
    return ModelEnvironment()


def default_base_url(provider: ProviderName) -> str | None:
    """None lets the Anthropic SDK use its own endpoint."""
    return OPENAI_BASE_URL if provider == "openai_compatible" else None


def _secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value else None


def instance_config(slot: Slot) -> ModelConfig | None:
    """The instance default of a slot, or None when it lacks a provider or a key."""
    env = get_environment()
    if slot == "embedding":
        key = _secret(env.embedding_api_key) or _secret(env.openai_api_key)
        if key is None:
            return None
        return ModelConfig(
            "openai_compatible", env.embedding_model, env.embedding_base_url, key, "instance"
        )
    provider = env.llm_provider
    if provider is None:
        provider = "anthropic" if env.anthropic_api_key else "openai_compatible"
    provider_key = env.anthropic_api_key if provider == "anthropic" else env.openai_api_key
    key = _secret(env.llm_api_key) or _secret(provider_key)
    if key is None:
        return None
    model = env.llm_chat_model if slot == "chat" else env.llm_fast_model
    return ModelConfig(
        provider,
        model or DEFAULT_MODELS[provider][slot],
        env.llm_base_url or default_base_url(provider),
        key,
        "instance",
        env.llm_tools,
    )


def transcription_config() -> ModelConfig | None:
    """What writes out recordings, or None. ``OPENAI_API_KEY`` is only ever sent to OpenAI."""
    env = get_environment()
    key = _secret(env.transcription_api_key)
    if key is None and env.transcription_base_url.rstrip("/") == OPENAI_BASE_URL:
        key = _secret(env.openai_api_key)
    if not env.transcription_model or key is None:
        return None
    return ModelConfig(
        "openai_compatible", env.transcription_model, env.transcription_base_url, key, "instance"
    )


def endpoint_allowlist() -> net.Allowlist:
    """Where a workspace may point a model endpoint besides public addresses."""
    return net.Allowlist.parse(get_settings().llm_allowed_hosts)


def embedding_dimensions() -> int:
    return get_settings().embedding_dimensions
