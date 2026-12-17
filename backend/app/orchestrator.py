"""Runs a recall from change to plan. Any doubt or failure ends in escalation, not a guess."""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agents.basis import (
    INVESTIGATOR_PROMPT,
    REREAD_PROMPT,
    REVIEWER_PROMPT,
    Basis,
    Verdict,
    messages_for,
    needs_reread,
    read_basis,
    settle,
)
from app.agents.decider import check_coverage, could_breach, decide, possible_truths
from app.agents.injection import flag_injections, gives_orders
from app.agents.investigator import Coverage, candidate_approvals, investigate
from app.agents.loop import AgentResult, run_cascade
from app.agents.remediator import Plan, build_plan
from app.agents.reviewer import Reading, changes_coverage, review_message, supports
from app.agents.scout import (
    MAX_MESSAGES,
    Candidate,
    Message,
    all_messages,
    gather,
    job_site,
    messages_about,
)
from app.baselines import Decisions, interventions
from app.conditions import (
    find_breaches,
    find_failures,
    poisoned_facts,
    unrecorded_approvals,
    with_dependents,
)
from app.db.snapshot import take_snapshot
from app.events import ChangeEvent, FieldEdit, RecordVoid, SourcePoisoned, apply_event
from app.llm import Client, LLMError

Emit = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Models:
    """Model names and provider options for one run."""

    fast: str
    strong: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    review: bool = True
    """Set to False only to measure what the independent reviewer contributes."""
    implicit: bool = True
    """Set to False only to measure what finding approvals without a link contributes."""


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


@dataclass
class _Finding:
    """What the part of the run that reads text concluded."""

    decisions: Decisions = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    answer: Coverage | None = None
    doubt: str = ""
    used_model: bool = False
    used_strong: bool = False


def recall(
    conn: sqlite3.Connection,
    event: ChangeEvent,
    client: Client,
    models: Models,
    emit: Emit | None = None,
) -> Recall:
    """Write the change, work out what depends on it and build a plan. Applies nothing."""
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
    changed = event.field if isinstance(event, FieldEdit) else event.kind.replace("_", " ")
    step(
        "change", f"{event.record_id}: {changed}", old=old_value, records=len(before),
        new=event.new_value if isinstance(event, FieldEdit) else changed,
    )  # fmt: skip
    flagged = flag_injections(conn)
    if flagged:
        step(
            "guard", "Some record text gives orders to an AI. It is shown, never used as evidence.",
            ids=flagged,
        )  # fmt: skip
    candidates = gather(conn, event)
    step("scout", f"Gathered {len(candidates)} records", ids=[c.record_id for c in candidates])

    failures = find_failures(conn, event)
    step("decider", f"{len(failures)} recorded conditions fail", reasons=failures)
    if isinstance(event, SourcePoisoned):
        for fact in poisoned_facts(conn, event):
            if fact["id"] not in failures:
                step("decider", f"{fact['id']} has another sound source, so it stays. Flagged.")
        finding = _find_basis(conn, event, failures, client, models, step)
    elif isinstance(event, RecordVoid) or event.table == "invoices":
        finding = _find_coverage(conn, event, client, models, step)
    else:
        finding = _Finding()

    decisions = finding.decisions | interventions(conn, with_dependents(conn, failures))
    evidence = _explain(conn, decisions, finding.reasons | failures)
    plan = build_plan(conn, decisions, evidence)
    step(
        "remediator", f"Plan: {len(plan.changes)} to undo, {len(plan.escalations)} for a person",
        undo=[c.record_id for c in plan.changes], escalate=[e[0] for e in plan.escalations],
    )  # fmt: skip
    return Recall(
        candidates, decisions, evidence, plan, finding.answer, finding.doubt, finding.used_model,
        finding.used_strong, flagged, before, trace,
    )  # fmt: skip


def _find_coverage(
    conn: sqlite3.Connection, event: ChangeEvent, client: Client, models: Models, step: Any
) -> _Finding:
    """Work out which spending cap covers the invoice, and whether it still holds."""
    invoice_id = event.record_id
    if not models.implicit:
        linked = {
            a["id"]
            for a in candidate_approvals(conn, invoice_id)
            if invoice_id in json.loads(a["linked_ids"])
        }
        breaches = find_breaches(conn, invoice_id, linked)
        return _Finding(interventions(conn, with_dependents(conn, breaches)), dict(breaches))
    if not could_breach(conn, invoice_id):
        step("decider", "No cap breaks whichever approval covers this invoice. No model needed.")
        return _Finding()
    answer, doubt, used_strong = _read_evidence(conn, event, client, models, step)
    truths = possible_truths(conn, invoice_id, answer, trusted=not doubt)
    reasons = find_breaches(conn, invoice_id, truths)
    cited = answer.decisive_message_id if answer else None
    for approval_id in reasons:
        if answer and cited and approval_id == answer.approval_with_message:
            reasons[approval_id] += f", according to {cited}"
        if len(truths) > 1:
            reasons[approval_id] += "; which approval applies is unsettled"
            reasons[approval_id] += f" ({doubt})" if doubt else ""
    return _Finding(
        decide(conn, invoice_id, truths), reasons, answer, doubt, True, used_strong
    )  # fmt: skip


def _find_basis(
    conn: sqlite3.Connection, event: SourcePoisoned, failures: dict[str, str], client: Client,
    models: Models, step: Any,
) -> _Finding:  # fmt: skip
    """Check approvals that never recorded what they relied on against the emails about them."""
    finding = _Finding()
    for approval_id, fact in unrecorded_approvals(conn, event, failures).items():
        if not models.implicit:
            break
        verdict, why = _settle_basis(conn, approval_id, fact["fact"], client, models, step, finding)
        step("verifier", f"{approval_id}: {verdict.replace('_', ' ')}", why=why)
        affected = with_dependents(conn, {approval_id})
        if verdict == "the_fact":
            finding.decisions |= interventions(conn, affected)
            finding.reasons[approval_id] = f"{approval_id} relied on {fact['id']}, {why}"
        elif verdict == "unsettled":
            finding.decisions |= dict.fromkeys(affected, "escalate")
            finding.reasons[approval_id] = (
                f"{approval_id} may have relied on {fact['id']}, but this is unsettled ({why})"
            )
            finding.doubt = why
    return finding


def _settle_basis(
    conn: sqlite3.Connection, approval_id: str, fact: str, client: Client, models: Models,
    step: Any, finding: _Finding,
) -> tuple[Verdict, str]:  # fmt: skip
    messages = [m for m in messages_for(conn, approval_id) if not gives_orders(m.body)]
    if len(messages) > MAX_MESSAGES:
        return "unsettled", "there are too many messages about this vendor to review"
    readings = []
    for message in messages:
        finding.used_model = True
        pair: list[Basis | None] = []
        roles = [("investigator", INVESTIGATOR_PROMPT), ("reviewer", REVIEWER_PROMPT)]
        for role, prompt in roles if models.review else roles[:1]:
            try:
                reading = read_basis(
                    client, models.fast, prompt, conn, approval_id, fact, message,
                    extra=models.extra,
                )  # fmt: skip
            except LLMError as error:
                step(role, "No usable answer", id=message.id, error=str(error))
                return "unsettled", f"the {role} failed: {error}"
            shown = reading.model_dump() if reading else {"rejected": True}
            step(role, f"Read {message.id} for {approval_id}", id=message.id, **shown)
            pair.append(reading)
        reread = None
        if needs_reread(pair):
            try:
                reread = read_basis(
                    client, models.fast, REREAD_PROMPT, conn, approval_id, fact, message,
                    extra=models.extra,
                )  # fmt: skip
            except LLMError as error:
                step("reviewer", "No usable re-read", id=message.id, error=str(error))
                return "unsettled", f"the re-read failed: {error}"
            shown = reread.model_dump() if reread else {"rejected": True}
            step("reviewer", f"Re-read {message.id} for {approval_id}", id=message.id, **shown)
        readings.append((message, pair, reread))
    return settle(readings)


def _read_evidence(
    conn: sqlite3.Connection, event: ChangeEvent, client: Client, models: Models, step: Any
) -> tuple[Coverage | None, str, bool]:
    """Return the investigator's answer, any reason to doubt it, and if the strong model ran.

    An answer that fails a code check gets one more attempt, told only which check failed.
    The reviewer reads every message about the job separately. If the two disagree, the
    investigator re-reads the messages once, without being told what the reviewer thought.
    """
    invoice_id = event.record_id
    messages = [m for m in messages_about(conn, invoice_id) if not gives_orders(m.body)]
    used_strong = False
    readings: dict[str, Reading] | None = None
    reread: dict[str, str] | None = None
    rejected = ""
    while True:

        def run(
            model: str, reread: dict[str, str] | None = reread, rejected: str = rejected
        ) -> AgentResult[Coverage]:
            note = (
                "Trying again" if rejected else "Re-reading" if reread else "Reading the evidence"
            )
            step("investigator", note, model=model)
            return investigate(
                client, model, conn, event, reread=reread, rejected=rejected, extra=models.extra
            )

        try:
            result, strong = run_cascade(
                run, models.fast, models.strong, lambda a: bool(check_coverage(conn, invoice_id, a))
            )
        except LLMError as error:
            step("investigator", "No usable answer", error=str(error))
            return None, f"the investigator failed: {error}", used_strong
        used_strong = used_strong or strong
        answer = _without_planted_citation(conn, result.answer, step)
        step(
            "investigator", answer.reason, answer=answer.model_dump(), model=result.model,
            tools=[{"name": u.name, "arguments": u.arguments} for u in result.tool_uses],
        )  # fmt: skip
        problem = check_coverage(conn, invoice_id, answer)
        if problem:
            step("verifier", "Answer rejected", problem=problem)
            if rejected:
                return None, problem, used_strong
            rejected = problem
            continue
        if not models.review:
            return answer, "", used_strong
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


def _without_planted_citation(conn: sqlite3.Connection, answer: Coverage, step: Any) -> Coverage:
    """Drop a cited message that gives orders to an AI: it is never evidence, so the answer falls
    back to what the records alone support, which code then checks like any other answer.
    """
    cited = answer.decisive_message_id
    if cited is None or not any(
        m.id == cited and gives_orders(m.body) for m in all_messages(conn)
    ):  # fmt: skip
        return answer
    step("verifier", f"Ignored {cited}: it gives orders to an AI, so it is not evidence")
    return answer.model_copy(
        update={
            "decisive_message_id": None,
            "approval_with_message": answer.approval_without_message,
        }
    )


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
    conn: sqlite3.Connection, decisions: Decisions, reasons: dict[str, str]
) -> dict[str, str]:
    """Give every affected record the decisive reason, inherited from what it depends on."""
    parents = dict(conn.execute("SELECT id, approval_id FROM payments").fetchall())
    parents |= dict(conn.execute("SELECT id, payment_id FROM bank_entries").fetchall())
    paid = {row[0] for row in conn.execute("SELECT id FROM payments WHERE status = 'settled'")}
    paid |= {parents[payment_id] for payment_id in paid}
    evidence = {}
    for record_id, decision in decisions.items():
        source = record_id
        while source not in reasons:
            source = parents[source]
        left = decision == "escalate" and bool({record_id, source} & paid)
        evidence[record_id] = reasons[source] + ("; money has already left." if left else ".")
    return evidence
