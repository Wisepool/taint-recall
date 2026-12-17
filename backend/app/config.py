"""Application settings, read only from environment variables or .env."""

from typing import Any, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. The default provider is offline and needs no key."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: Literal["fake", "replay", "openai_compatible"] = "fake"
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_extra: dict[str, Any] = Field(default_factory=dict)
    """Provider-specific request fields, such as {"reasoning_effort": "none"}."""
    llm_max_calls_per_day: int = 400
    llm_cache_dir: str = ".cache/llm"
    llm_ledger: str = "eval/cost_log.jsonl"
    model_fast: str = ""
    model_strong: str = ""
    replay_dir: str = "replays"
    """Committed recordings the hosted app replays when the live model is not used."""
    replay_model: str = ""
    """The model the recordings came from. Blank means replays/meta.json, else model_fast."""
    replay_extra: dict[str, Any] = Field(default_factory=dict)
    port: int = 7860
