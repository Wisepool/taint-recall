"""Copy the model recordings the web page's presets use into replays/, for the hosted app.

Usage: python eval/record_presets.py [--live]

Runs every preset through the real API with its suggested change. Answers come from the local
recording cache (.cache/llm); with --live, a missing answer is asked of the configured model.
Every answer used is written to replays/, which is committed, so the hosted app can replay
these runs and label them "Recorded run from <time>". Recordings hold model replies only, never
keys. Prints which presets would fall back to the records alone.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.api import Limits, create_app
from app.config import Settings
from app.llm import CachingClient, client_from_settings
from app.sessions import PRESETS

OUT = ROOT / "replays"


class Copier:
    """Answer from the cache (or live model) and copy each answer used into replays/."""

    def __init__(self, source: CachingClient) -> None:
        self._source = source
        self._out = CachingClient(OUT, None)
        self.used = 0

    def complete(self, request):
        response = self._source.complete(request)
        self._out._write(OUT / f"{request.key()}.json", response)
        self.used += 1
        return response


def main() -> int:
    settings = Settings()
    inner = client_from_settings(settings) if "--live" in sys.argv else None
    copier = Copier(CachingClient(ROOT / settings.llm_cache_dir, inner))
    limits = Limits(live_runs_per_ip_per_hour=10_000)
    client = TestClient(create_app(settings, None, copier, limits))
    missing = []
    for preset in PRESETS:
        opened = client.post("/api/sessions", json={"preset": preset}).json()
        before = copier.used
        response = client.post(
            f"/api/sessions/{opened['session']}/recall",
            content=json.dumps(opened["suggested_event"]),
        )
        label = ""
        for block in response.text.strip().split("\n\n"):
            kind, data = (line.split(": ", 1)[1] for line in block.split("\n"))
            if kind == "result":
                label = json.loads(data)["label"]["text"]
        print(f"{preset}: {copier.used - before} answers; {label}")
        if "records alone" in label:
            missing.append(preset)
    meta = {"model": settings.model_fast, "extra": settings.llm_extra}
    (OUT / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", "utf-8")
    print(f"{len(list(OUT.glob('*.json'))) - 1} recordings in replays/, made by {meta['model']}")
    if missing:
        print("No recording for: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
