"""FastAPI entry point: uvicorn app.main:app."""

from pathlib import Path

from app.api import create_app
from app.config import Settings
from app.llm import CachingClient, LLMError, client_from_settings

settings = Settings()
try:
    live = client_from_settings(settings) if settings.llm_provider == "openai_compatible" else None
except LLMError:
    live = None
app = create_app(
    settings, live, CachingClient(Path(__file__).parents[2] / settings.replay_dir, None)
)
