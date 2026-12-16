"""FastAPI entry point."""

from fastapi import FastAPI

app = FastAPI(title="Taint Recall")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Report that the process is serving requests."""
    return {"status": "ok"}
