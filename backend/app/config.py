"""Application settings, read only from environment variables or .env."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. The default provider is offline and needs no key."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "fake"
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    model_fast: str = ""
    model_strong: str = ""
    port: int = 7860
