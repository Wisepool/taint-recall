"""HTTP routes. Every request works on one visitor's sandbox, never on shared data."""

import json
import queue
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.agents.remediator import RemediationError, apply_plan, restore_run
from app.audit import read_entries, verify_chain
from app.baselines import BASELINES, complete
from app.config import Settings
from app.db.models import DECISION_TABLES, RECORD_TABLES
from app.db.seed import new_database
from app.events import ChangeEvent, InvalidEvent, apply_event
from app.llm import Client, LLMError, LLMRequest, LLMResponse, RunBudgetClient
from app.orchestrator import Models, Recall, recall
from app.sessions import PRESETS, Session, SessionStore

ROOT = Path(__file__).parents[2]
RESULTS = ROOT / "eval" / "results" / "latest.json"
STATIC = ROOT / "frontend" / "dist"
EVENT = TypeAdapter(ChangeEvent)
MAX_RECORDS = 300
log = structlog.get_logger("taint_recall")
"""One line per recall, apply and restore. Never logs record text, prompts or keys."""


@dataclass(frozen=True)
class Limits:
    """Public demo limits. Past any of them, runs use recordings instead of the live model."""

    live_runs_per_ip_per_hour: int = 5
    calls_per_run: int = 40
    tokens_per_run: int = 60_000
    concurrent_live_runs: int = 1


class SourceMeter:
    """Remembers where a run's answers came from, to label the run honestly."""

    def __init__(self, inner: Client) -> None:
        self._inner = inner
        self.sources: set[str] = set()
        self.oldest: str = ""

    def complete(self, request: LLMRequest) -> LLMResponse:
        response = self._inner.complete(request)
        self.sources.add(response.source)
        when = response.created_at[:16].replace("T", " ") + " UTC"
        if response.source != "live" and (not self.oldest or when < self.oldest):
            self.oldest = when
        return response

    def label(self, used_model: bool, used_live: bool) -> dict[str, str]:
        """Say exactly where the answers came from. Never call a recording live."""
        if not used_model:
            return {"mode": "rules", "text": "Settled by exact checks; no model was needed"}
        if not used_live:
            if "replay" in self.sources:
                return {"mode": "replay", "text": f"Recorded run from {self.oldest}"}
            return {
                "mode": "replay",
                "text": "No recording exists for this input and the live model is unavailable, "
                "so this answer rests on the records alone",
            }
        if self.sources <= {"live"}:
            return {"mode": "live", "text": "Live run"}
        return {"mode": "cached", "text": f"Cached result of an identical run at {self.oldest}"}


@dataclass
class Gate:
    """Per-IP hourly limit and a cap on simultaneous live runs."""

    limits: Limits
    seen: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.running = threading.BoundedSemaphore(self.limits.concurrent_live_runs)

    def allow(self, ip: str) -> bool:
        now = time.monotonic()
        with self.lock:
            runs = self.seen[ip]
            while runs and now - runs[0] > 3600:
                runs.popleft()
            if len(runs) >= self.limits.live_runs_per_ip_per_hour:
                return False
            runs.append(now)
            return True


class PresetRequest(BaseModel):
    preset: str


def _recorded_models(settings: Settings, models: Models) -> Models:
    """The model the recordings came from: REPLAY_MODEL, else replays/meta.json, else the live one."""
    if settings.replay_model:
        return Models(settings.replay_model, extra=settings.replay_extra)
    meta = ROOT / settings.replay_dir / "meta.json"
    if meta.is_file():
        data = json.loads(meta.read_text("utf-8"))
        return Models(data["model"], extra=data.get("extra", {}))
    return models


def create_app(
    settings: Settings, live: Client | None, replay: Client, limits: Limits = Limits()
) -> FastAPI:
    """Build the app. live is None when no model is configured: every run is then replayed."""
    app = FastAPI(title="Taint Recall")
    store, gate = SessionStore(), Gate(limits)
    models = Models(settings.model_fast or "none", settings.model_strong, extra=settings.llm_extra)
    recorded = _recorded_models(settings, models)

    def session_of(session_id: str) -> Session:
        session = store.get(session_id)
        if session is None:
            raise HTTPException(404, "This sandbox expired. Load a preset again.")
        return session

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return {
            "live_model": settings.model_fast if live else None,
            "limits": limits.__dict__,
        }

    @app.get("/api/presets")
    def presets() -> list[dict[str, str]]:
        return [{"id": k, "title": t, "description": d} for k, (t, d) in PRESETS.items()]

    @app.post("/api/sessions")
    def new_session(body: PresetRequest) -> dict[str, Any]:
        try:
            session_id = store.create(body.preset)
        except KeyError:
            raise HTTPException(404, "unknown preset") from None
        scenario = session_of(session_id).scenario
        return {"session": session_id, "preset": body.preset, "suggested_event": _dump(scenario)}

    @app.get("/api/sessions/{session_id}/records")
    def records(session_id: str, q: str = "", table: str = "") -> dict[str, Any]:
        if table and table not in RECORD_TABLES:
            raise HTTPException(400, "unknown table")
        session = session_of(session_id)
        words = q.casefold().split()
        found: list[dict[str, Any]] = []
        with session.lock:
            for name in (table,) if table else RECORD_TABLES:
                for row in session.conn.execute(f"SELECT * FROM {name} ORDER BY id"):
                    record = {"table": name, **dict(row)}
                    text = json.dumps(record, ensure_ascii=False).casefold()
                    if all(w in text for w in words):
                        found.append(record)
        return {"total": len(found), "records": found[:MAX_RECORDS]}

    @app.post("/api/sessions/{session_id}/recall")
    async def start_recall(session_id: str, request: Request) -> StreamingResponse:
        session = session_of(session_id)
        try:
            event = EVENT.validate_json(await request.body())
        except ValidationError as error:
            raise HTTPException(422, error.errors()[0]["msg"]) from None
        if session.recall is not None:
            raise HTTPException(409, "This sandbox already ran a recall. Load the preset again.")
        ip = request.client.host if request.client else "unknown"
        wanted_live = live is not None and gate.allow(ip)
        return StreamingResponse(
            _stream(session, event, wanted_live), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )  # fmt: skip

    def _stream(session: Session, event: ChangeEvent, wanted_live: bool) -> Iterator[str]:
        events: queue.Queue[tuple[str, Any] | None] = queue.Queue()

        def work() -> None:
            got_slot = wanted_live and gate.running.acquire(timeout=120)
            use_live = bool(got_slot and live)
            inner = live if use_live else replay
            budget = RunBudgetClient(
                inner, max_calls=limits.calls_per_run, max_tokens=limits.tokens_per_run
            )
            meter = SourceMeter(budget)
            run_id, began = f"run-{secrets.token_hex(6)}", time.monotonic()
            context = {"run_id": run_id, "change": event.kind, "record_id": event.record_id}
            try:
                with session.lock:
                    if session.recall is not None:
                        raise InvalidEvent("this sandbox already ran a recall")
                    result = recall(
                        session.conn,
                        event,
                        meter,
                        models if use_live else recorded,
                        emit=lambda e: events.put(("step", e)),
                    )
                    session.recall, session.event, session.run_id = result, event, run_id
                label = meter.label(result.used_model, bool(got_slot))
                if wanted_live and not got_slot:
                    label["text"] += " (the live model was busy)"
                log.info(
                    "recall",
                    **context,
                    mode=label["mode"],
                    undo=len(result.plan.changes),
                    escalate=len(result.plan.escalations),
                    model_calls=budget.calls,
                    tokens=budget.tokens,
                    seconds=round(time.monotonic() - began, 2),
                )
                events.put(("result", {"run_id": run_id, **_result(session, result, label)}))
            except (InvalidEvent, LLMError) as error:
                log.warning("recall_failed", **context, error=str(error))
                events.put(("failed", {"error": str(error)}))
            except Exception:
                log.exception("recall_crashed", **context)
                events.put(
                    ("failed", {"error": f"internal error in {run_id}; no plan was applied"})
                )
            finally:
                if got_slot:
                    gate.running.release()
                events.put(None)

        threading.Thread(target=work, daemon=True).start()
        while (item := events.get()) is not None:
            kind, data = item
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    @app.post("/api/sessions/{session_id}/apply")
    def apply(session_id: str) -> dict[str, Any]:
        session = session_of(session_id)
        with session.lock:
            if session.recall is None or session.applied:
                raise HTTPException(409, "Run a recall first; each plan is applied once.")
            try:
                proof = apply_plan(session.conn, session.run_id, session.recall.plan)
            except RemediationError as error:
                log.warning("apply_failed", run_id=session.run_id, error=str(error))
                raise HTTPException(409, str(error)) from None
            session.applied = True
            log.info(
                "apply", run_id=session.run_id, unchanged=proof.unchanged, unrelated=proof.unrelated
            )
            return {"proof": _proof(proof), "audit_head": verify_chain(session.conn)}

    @app.post("/api/sessions/{session_id}/restore")
    def restore(session_id: str) -> dict[str, Any]:
        session = session_of(session_id)
        with session.lock:
            if not session.applied or session.restored:
                raise HTTPException(409, "Apply the plan first; each run is restored once.")
            try:
                proof = restore_run(session.conn, session.run_id)
            except RemediationError as error:
                log.warning("restore_failed", run_id=session.run_id, error=str(error))
                raise HTTPException(409, str(error)) from None
            session.restored = True
            log.info(
                "restore",
                run_id=session.run_id,
                unchanged=proof.unchanged,
                unrelated=proof.unrelated,
            )
            return {"proof": _proof(proof), "audit_head": verify_chain(session.conn)}

    @app.get("/api/sessions/{session_id}/audit")
    def audit(session_id: str) -> dict[str, Any]:
        session = session_of(session_id)
        with session.lock:
            done = session.applied
            entries = read_entries(session.conn, session.run_id) if done else []
            return {"entries": entries, "head": verify_chain(session.conn)}

    @app.get("/api/sessions/{session_id}/compare")
    def compare(session_id: str) -> dict[str, Any]:
        """Run the baselines on a fresh copy with the same change, for side-by-side display."""
        session = session_of(session_id)
        if session.recall is None:
            raise HTTPException(409, "Run a recall first.")
        event = session.event
        systems = {"Taint Recall": session.recall.decisions}
        for name, baseline in BASELINES.items():
            conn = new_database(session.scenario.world)
            apply_event(conn, event)
            systems[name] = complete(conn, baseline(conn, event))
            conn.close()
        relevant = {
            record_id for decisions in systems.values()
            for record_id, decision in decisions.items() if decision != "keep"
        }  # fmt: skip
        return {
            "records": sorted(relevant),
            "systems": {
                name: {r: decisions.get(r, "keep") for r in sorted(relevant)}
                for name, decisions in systems.items()
            },
        }

    @app.get("/api/results")
    def results() -> Any:
        if not RESULTS.exists():
            raise HTTPException(404, "No published results yet.")
        return json.loads(RESULTS.read_text("utf-8"))

    if STATIC.exists():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(STATIC / "index.html")

        @app.get("/favicon.svg", include_in_schema=False)
        def favicon() -> FileResponse:
            return FileResponse(STATIC / "favicon.svg")

    return app


def _dump(scenario: Any) -> dict[str, Any]:
    return EVENT.dump_python(scenario.event, mode="json")


def _proof(proof: Any) -> dict[str, Any]:
    return {
        "unrelated": proof.unrelated, "unchanged": proof.unchanged,
        "changed": {k: {"before": b, "after": a} for k, (b, a) in proof.changed.items()},
    }  # fmt: skip


def _result(session: Session, result: Recall, label: dict[str, str]) -> dict[str, Any]:
    """Everything the page shows after a run: decisions, evidence, plan and graph."""
    conn = session.conn
    decision_ids = {
        row[0] for table in DECISION_TABLES for row in conn.execute(f"SELECT id FROM {table}")
    }
    return {
        "label": label,
        "decisions": result.decisions,
        "evidence": result.evidence,
        "doubt": result.doubt,
        "flagged": result.flagged,
        "candidates": [c.__dict__ for c in result.candidates],
        "plan": {
            "changes": [c.__dict__ for c in result.plan.changes],
            "escalations": [{"record_id": r, "reason": w} for r, w in result.plan.escalations],
        },
        "graph": _graph(conn, result, decision_ids),
        "records_total": len(result.before),
    }


def _graph(conn: Any, result: Recall, decision_ids: set[str]) -> dict[str, Any]:
    """Nodes and links around the change: the changed record, candidates and what links them."""
    source = result.trace[0]["message"].split(":")[0]  # "INV-104: amount_cents"
    ids = {source} | {c.record_id for c in result.candidates}
    edges: set[tuple[str, str, str]] = set()
    for row in conn.execute("SELECT id, linked_ids FROM approvals"):
        for linked in json.loads(row["linked_ids"]):
            if row["id"] in ids or linked == source:
                edges.add((linked, row["id"], "approved with"))
    for candidate in result.candidates:
        direct = any(e[:2] == (source, candidate.record_id) for e in edges)
        if candidate.table == "approvals" and not direct:
            edges.add((source, candidate.record_id, candidate.why))
    for row in conn.execute("SELECT id, approval_id, invoice_id FROM payments"):
        if row["id"] in ids:
            edges.add((row["approval_id"], row["id"], "pays under"))
            if row["invoice_id"]:
                edges.add((row["invoice_id"], row["id"], "pays"))
    for row in conn.execute("SELECT id, payment_id FROM bank_entries"):
        if row["id"] in ids:
            edges.add((row["payment_id"], row["id"], "sent to bank"))
    for row in conn.execute("SELECT id, source_ids FROM agent_memory"):
        if row["id"] in ids:
            edges.update((s, row["id"], "learned from") for s in json.loads(row["source_ids"]))
    nodes = ids | {a for a, _, _ in edges} | {b for _, b, _ in edges}
    status = {
        n: result.decisions.get(n, "keep") if n in decision_ids else "source" if n == source
        else "context"
        for n in nodes
    }  # fmt: skip
    why = {c.record_id: c.why for c in result.candidates}
    return {
        "nodes": [
            {
                "id": n,
                "status": status[n],
                "why": why.get(n, ""),
                "evidence": result.evidence.get(n, ""),
            }
            for n in sorted(nodes)
        ],
        "edges": [{"from": a, "to": b, "label": k} for a, b, k in sorted(edges)],
    }
