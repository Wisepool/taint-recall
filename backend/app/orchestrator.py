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
from app.agents.reviewer import changes_coverage, review_message
from app.agents.scout import MAX_MESSAGES, Candidate, gather, messages_about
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
    """Return the investigator's answer, any reason to doubt it, and if the strong model ran."""
    invoice_id = event.record_id

    def run(model: str) -> AgentResult[Coverage]:
        step("investigator", "Reading the evidence", model=model)
        return investigate(client, model, conn, event, extra=models.extra)

    used_strong = False
    try:
        result, used_strong = run_cascade(
            run, models.fast, models.strong, lambda a: bool(check_coverage(conn, invoice_id, a))
        )
    except LLMError as error:
        step("investigator", "No usable answer", error=str(error))
        return None, f"the investigator failed: {error}", used_strong
    answer = result.answer
    step(
        "investigator", answer.reason, answer=answer.model_dump(), model=result.model,
        tools=[{"name": u.name, "arguments": u.arguments} for u in result.tool_uses],
    )  # fmt: skip
    problem = check_coverage(conn, invoice_id, answer)
    if problem:
        step("verifier", "Answer rejected", problem=problem)
        return None, problem, used_strong

    messages = messages_about(conn, invoice_id)
    if len(messages) > MAX_MESSAGES:
        return answer, "there are too many messages about this job to review", used_strong
    for message in messages:
        cited = message.id == answer.decisive_message_id
        try:
            reading = review_message(
                client, result.model, conn, invoice_id, message, extra=models.extra
            ).answer
        except LLMError as error:
            step("reviewer", "Could not review a message", id=message.id, error=str(error))
            return answer, f"{message.id} could not be reviewed: {error}", used_strong
        changes = changes_coverage(reading, message)
        step("reviewer", f"Read {message.id} independently", agrees=changes == cited,
             **reading.model_dump())  # fmt: skip
        if changes != cited:
            return answer, f"two readings of {message.id} disagree", used_strong
    step("verifier", "Evidence checked and both readings agree")
    return answer, "", used_strong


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
