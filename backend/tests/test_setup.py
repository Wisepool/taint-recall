from app.config import Settings
from app.main import app
from fastapi.testclient import TestClient


def test_healthz():
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_key_is_masked():
    settings = Settings(_env_file=None, llm_api_key="not-a-real-key")
    assert "not-a-real-key" not in repr(settings)
