"""FastAPI entry point: uvicorn app.main:app."""

import logging
from pathlib import Path

import structlog

from app.api import create_app
from app.config import Settings
from app.llm import CachingClient, LLMError, client_from_settings

structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)
settings = Settings()
try:
    live = client_from_settings(settings) if settings.llm_provider == "openai_compatible" else None
except LLMError:
    live = None
app = create_app(
    settings, live, CachingClient(Path(__file__).parents[2] / settings.replay_dir, None)
)
