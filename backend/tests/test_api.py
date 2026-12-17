import json

import pytest
from app.api import Limits, create_app
from app.config import Settings
from app.llm import FakeClient, ReplayMiss
from app.world.generator import demo_scenario
from fastapi.testclient import TestClient
from test_pipeline import Reader

DEMO = {"kind": "field_edit", "record_id": "INV-104", "field": "amount_cents", "new_value": 140000}


class Counting:
    """The scripted model, counting how often it is asked."""

    def __init__(self):
        self.reader, self.calls = Reader(demo_scenario()), 0

    def complete(self, request):
        self.calls += 1
        return self.reader.complete(request)


@pytest.fixture
def live():
    return Counting()


def client_for(live, limits=None):
    replay = FakeClient([ReplayMiss("no recording")] * 50)
    settings = Settings(_env_file=None, model_fast="fake")
    return TestClient(create_app(settings, live, replay, limits or Limits()))


def sandbox(client, preset="demo_inv104-0"):
    response = client.post("/api/sessions", json={"preset": preset})
    assert response.status_code == 200
    return response.json()["session"]


def run(client, session, event=DEMO):
    response = client.post(f"/api/sessions/{session}/recall", content=json.dumps(event))
    if response.status_code != 200:
        return response.status_code, response.json()
    events = {}
    for block in response.text.strip().split("\n\n"):
        kind, data = (line.split(": ", 1)[1] for line in block.split("\n"))
        events.setdefault(kind, []).append(json.loads(data))
    return 200, events


def test_demo_end_to_end(live):
    client = client_for(live)
    presets = client.get("/api/presets").json()
    assert presets[0]["id"] == "demo_inv104-0"
    session = sandbox(client)
    found = client.get(f"/api/sessions/{session}/records", params={"q": "VEN-7"}).json()
    assert {"INV-104", "APR-A"} <= {r["id"] for r in found["records"]}

    status, events = run(client, session)
    assert status == 200 and "failed" not in events
    (result,) = events["result"]
    decisions = result["decisions"]
    assert (decisions["APR-B"], decisions["PAY-B"]) == ("undo", "undo")
    assert decisions.get("APR-A", "keep") == "keep"
    assert [s["agent"] for s in events["step"]][:2] == ["change", "guard"] or events["step"]
    nodes = {n["id"]: n["status"] for n in result["graph"]["nodes"]}
    assert nodes["APR-B"] == "undo" and nodes["APR-A"] == "keep" and nodes["INV-104"] == "source"
    assert "140000 cents against a cap of 120000" in result["evidence"]["APR-B"]

    applied = client.post(f"/api/sessions/{session}/apply").json()
    assert applied["proof"]["unchanged"] == applied["proof"]["unrelated"]
    assert set(applied["proof"]["changed"]) == {"approvals/APR-B", "payments/PAY-B"}
    audit = client.get(f"/api/sessions/{session}/audit").json()
    assert [e["action"] for e in audit["entries"]][:1] == ["apply"]
    restored = client.post(f"/api/sessions/{session}/restore").json()
    assert restored["proof"]["unchanged"] == restored["proof"]["unrelated"]
    assert client.post(f"/api/sessions/{session}/restore").status_code == 409

    compare = client.get(f"/api/sessions/{session}/compare").json()
    assert compare["systems"]["B1 follow every link"]["APR-A"] == "undo"
    assert compare["systems"]["Taint Recall"]["APR-A"] == "keep"


def test_each_sandbox_runs_once_and_bad_input_is_refused(live):
    client = client_for(live)
    session = sandbox(client)
    assert run(client, session)[0] == 200
    assert run(client, session)[0] == 409
    fresh = sandbox(client)
    assert run(client, fresh, {**DEMO, "new_value": -5})[0] == 200
    assert run(client, sandbox(client), {**DEMO, "field": "id"})[0] == 200
    assert run(client, sandbox(client), {"kind": "drop_table"})[0] == 422
    assert client.get("/api/sessions/nope/records").status_code == 404
    assert client.post("/api/sessions", json={"preset": "nope"}).status_code == 404
    assert client.get(f"/api/sessions/{fresh}/records", params={"table": "x"}).status_code == 400


def test_invalid_values_fail_cleanly_and_change_nothing(live):
    client = client_for(live)
    session = sandbox(client)
    _, events = run(client, session, {**DEMO, "new_value": -5})
    assert "failed" in events and "result" not in events
    before = client.get(f"/api/sessions/{session}/records", params={"q": "INV-104"}).json()
    assert next(r for r in before["records"] if r["id"] == "INV-104")["amount_cents"] == 100000


def test_no_model_needed_when_no_cap_can_break(live):
    client = client_for(live)
    _, events = run(client, sandbox(client), {**DEMO, "new_value": 110000})
    assert events["result"][0]["label"]["mode"] == "rules" and live.calls == 0


def test_past_the_hourly_limit_runs_use_recordings(live):
    client = client_for(live, Limits(live_runs_per_ip_per_hour=1))
    run(client, sandbox(client))
    calls = live.calls
    _, events = run(client, sandbox(client))
    assert live.calls == calls
    result = events["result"][0]
    assert result["label"]["mode"] == "replay" and "investigator failed" in result["doubt"]
    assert result["decisions"]["APR-B"] == "undo", "only one approval could cover INV-104"


def test_without_a_model_every_run_is_replayed():
    client = client_for(None)
    _, events = run(client, sandbox(client))
    assert events["result"][0]["label"]["mode"] == "replay"
    assert client.get("/api/status").json()["live_model"] is None


def test_committed_recordings_replay_without_settings():
    """A fresh clone with no .env replays the demo from replays/, labelled as a recording."""
    from pathlib import Path

    from app.llm import CachingClient

    replays = Path(__file__).parents[2] / "replays"
    settings = Settings(_env_file=None)
    client = TestClient(create_app(settings, None, CachingClient(replays, None)))
    status, events = run(client, sandbox(client))
    result = events["result"][0]
    assert status == 200
    assert result["label"]["text"].startswith("Recorded run from")
    assert [c["record_id"] for c in result["plan"]["changes"]] == ["APR-B", "PAY-B"]


def test_unexpected_error_becomes_a_failed_event(live, monkeypatch):
    """A bug inside a recall reaches the page as a message, never as a silent or hung stream."""
    import app.api

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(app.api, "recall", broken)
    client = client_for(live)
    status, events = run(client, sandbox(client))
    assert status == 200
    assert "result" not in events
    assert "no plan was applied" in events["failed"][0]["error"]
