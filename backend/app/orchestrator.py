"""Runs a recall from change to plan. Any doubt or failure ends in escalation, not a guess."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agents.decider import check_coverage, could_breach, decide, find_breaches, possible_truths
from app.agents.injection import flag_injections
from app.agents.investigator import Coverage, investigate
from app.agents.loop import AgentResult, run_cascade
from app.agents.remediator import Plan, build_plan
from app.agents.reviewer import Reading, changes_coverage, review_message, supports
from app.agents.scout import (
    MAX_MESSAGES,
    Candidate,
    Message,
    gather,
    job_site,
    messages_about,
)
from app.baselines import Decisions
from app.db.snapshot import take_snapshot
from app.events import ChangeEvent, FieldEdit, InvalidEvent, apply_event
from app.llm import Client, LLMError

Emit = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Models:
    """Model names and provider options for one run."""

    fast: str
    strong: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Recall:
    """Everything a finished run decided, ready to show, apply or score."""

    candidates: list[Candidate]
    decisions: Decisions
    evidence: dict[str, str]
    plan: Plan
    answer: Coverage | None
    doubt: str
    """Why the evidence was not settled, or an empty string."""
    used_model: bool
    used_strong: bool
    flagged: list[str]
    before: dict[str, str]
    """Record hashes taken before the change."""
    trace: list[dict[str, Any]]


def recall(
    conn: sqlite3.Connection,
    event: ChangeEvent,
    client: Client,
    models: Models,
    emit: Emit | None = None,
) -> Recall:
    """Write the change, work out what depends on it and build a plan. Applies nothing."""
    if not isinstance(event, FieldEdit) or event.table != "invoices":
        raise InvalidEvent("only invoice edits are supported so far")
    trace: list[dict[str, Any]] = []

    def step(agent: str, message: str, **data: Any) -> None:
        entry = {
            "at": datetime.now(UTC).isoformat(), "agent": agent, "message": message, "data": data,
        }  # fmt: skip
        trace.append(entry)
        if emit:
            emit(entry)

    before = take_snapshot(conn)
    old_value = apply_event(conn, event)
    invoice_id = event.record_id
    step(
        "change", f"{invoice_id}: {event.field} changed", old=old_value, new=event.new_value,
        records=len(before),
    )  # fmt: skip
    flagged = flag_injections(conn)
    if flagged:
        step("guard", "Some record text looks like instructions to an AI. Ignored.", ids=flagged)
    candidates = gather(conn, invoice_id)
    step("scout", f"Gathered {len(candidates)} records", ids=[c.record_id for c in candidates])

    answer: Coverage | None = None
    doubt, used_model, used_strong = "", False, False
    if could_breach(conn, invoice_id):
        used_model = True
        answer, doubt, used_strong = _read_evidence(conn, event, client, models, step)
    else:
        step("decider", "No cap breaks whichever approval covers this invoice. No model needed.")

    truths = possible_truths(conn, invoice_id, answer, trusted=not doubt)
    decisions = decide(conn, invoice_id, truths) if used_model else {}
    evidence = _explain(conn, invoice_id, decisions, truths, answer, doubt)
    plan = build_plan(conn, decisions, evidence)
    step(
        "remediator", f"Plan: {len(plan.changes)} to undo, {len(plan.escalations)} for a person",
        undo=[c.record_id for c in plan.changes], escalate=[e[0] for e in plan.escalations],
    )  # fmt: skip
    return Recall(
        candidates, decisions, evidence, plan, answer, doubt, used_model, used_strong, flagged,
        before, trace,
    )  # fmt: skip


def _read_evidence(
    conn: sqlite3.Connection, event: ChangeEvent, client: Client, models: Models, step: Any
) -> tuple[Coverage | None, str, bool]:
    """Return the investigator's answer, any reason to doubt it, and if the strong model ran.

    The reviewer reads every message about the job separately. If the two disagree, the
    investigator re-reads the messages once, without being told what the reviewer thought.
    """
    invoice_id = event.record_id
    messages = messages_about(conn, invoice_id)
    used_strong = False
    readings: dict[str, Reading] | None = None
    reread: dict[str, str] | None = None
    while True:

        def run(model: str, reread: dict[str, str] | None = reread) -> AgentResult[Coverage]:
            step("investigator", "Re-reading" if reread else "Reading the evidence", model=model)
            return investigate(client, model, conn, event, reread=reread, extra=models.extra)

        try:
            result, strong = run_cascade(
                run, models.fast, models.strong, lambda a: bool(check_coverage(conn, invoice_id, a))
            )
        except LLMError as error:
            step("investigator", "No usable answer", error=str(error))
            return None, f"the investigator failed: {error}", used_strong
        used_strong = used_strong or strong
        answer = result.answer
        step(
            "investigator", answer.reason, answer=answer.model_dump(), model=result.model,
            tools=[{"name": u.name, "arguments": u.arguments} for u in result.tool_uses],
        )  # fmt: skip
        problem = check_coverage(conn, invoice_id, answer)
        if problem:
            step("verifier", "Answer rejected", problem=problem)
            return None, problem, used_strong
        if readings is None:
            if len(messages) > MAX_MESSAGES:
                return answer, "there are too many messages about this job to review", used_strong
            try:
                readings = _review(conn, invoice_id, messages, client, result.model, models, step)
            except LLMError as error:
                step("reviewer", "Could not review the messages", error=str(error))
                return answer, f"the reviewer failed: {error}", used_strong
        disputed = _disputed(conn, invoice_id, messages, readings, answer)
        if not disputed:
            step("verifier", "Evidence checked and both readings agree")
            return answer, "", used_strong
        step("verifier", "The two readings disagree", ids=disputed)
        if reread:
            return answer, f"two readings of {', '.join(disputed)} disagree", used_strong
        reread = {m.id: m.body for m in messages}


def _review(
    conn: sqlite3.Connection, invoice_id: str, messages: list[Message], client: Client,
    model: str, models: Models, step: Any,
) -> dict[str, Reading]:  # fmt: skip
    readings = {}
    for message in messages:
        reading = review_message(
            client, model, conn, invoice_id, message, extra=models.extra
        ).answer
        step("reviewer", f"Read {message.id} independently", id=message.id, **reading.model_dump())
        readings[message.id] = reading
    return readings


def _disputed(
    conn: sqlite3.Connection, invoice_id: str, messages: list[Message],
    readings: dict[str, Reading], answer: Coverage,
) -> list[str]:  # fmt: skip
    """List messages the reviewer read differently, including a cited one it was never shown."""
    scopes = dict(conn.execute("SELECT id, scope_text FROM approvals").fetchall())
    site = job_site(conn, invoice_id) or ""
    cited = answer.decisive_message_id
    disputed = [] if cited is None or cited in readings else [cited]
    for message in messages:
        reading = readings[message.id]
        agrees = changes_coverage(reading, message, site) == (message.id == cited)
        if agrees and message.id == cited:
            agrees = supports(reading, scopes[answer.approval_with_message])
        if not agrees:
            disputed.append(message.id)
    return disputed


def _explain(
    conn: sqlite3.Connection, invoice_id: str, decisions: Decisions, truths: set[str],
    answer: Coverage | None, doubt: str,
) -> dict[str, str]:  # fmt: skip
    """Write the decisive arithmetic for every affected record."""
    breaches = find_breaches(conn, invoice_id, truths)
    approval_of = dict(conn.execute("SELECT id, approval_id FROM payments").fetchall())
    evidence = {}
    for record_id, decision in decisions.items():
        approval_id = approval_of.get(record_id, record_id)
        total, cap = breaches[approval_id]
        text = f"{approval_id} would cover {total} cents against a cap of {cap} cents"
        if answer and answer.decisive_message_id and approval_id == answer.approval_with_message:
            text += f", according to {answer.decisive_message_id}"
        if decision == "escalate":
            settled = len(truths) == 1
            text += (
                "; money has already left" if settled else "; which approval applies is unsettled"
            )
            text += f" ({doubt})" if doubt else ""
        evidence[record_id] = text + "."
    return evidence
