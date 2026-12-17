"""Checks an investigator's answer, then computes decisions from it using docs/POLICY.md.

The model says what a message would change. Whether the message is trusted is looked up here.
"""

import sqlite3

from app.agents.injection import gives_orders
from app.agents.investigator import Coverage, candidate_approvals
from app.baselines import Decisions, interventions
from app.conditions import find_breaches, possible_approvals, with_dependents


def covering_by_records(conn: sqlite3.Connection, invoice_id: str) -> set[str]:
    """Return the approvals the records alone allow, ignoring every message."""
    vendor_id = conn.execute(
        "SELECT vendor_id FROM invoices WHERE id = ?", (invoice_id,)
    ).fetchone()[0]
    return possible_approvals(conn, vendor_id, include=invoice_id)[0].get(invoice_id, set())


def check_coverage(conn: sqlite3.Connection, invoice_id: str, answer: Coverage) -> str:
    """Return why an answer can't be trusted, or an empty string if it passes."""
    candidates = {a["id"] for a in candidate_approvals(conn, invoice_id)}
    for approval_id in (answer.approval_without_message, answer.approval_with_message):
        if approval_id is not None and approval_id not in candidates:
            return f"{approval_id} is not a candidate approval"
    without = answer.approval_without_message
    if without is not None and without not in covering_by_records(conn, invoice_id):
        return f"the records alone do not support {without}"
    if answer.decisive_message_id is None:
        if answer.approval_with_message != without:
            return "the approval changed without a message to explain it"
        return ""
    if _is_signed(conn, answer.decisive_message_id) is None:
        return f"{answer.decisive_message_id} is not a message"
    if gives_orders(_body(conn, answer.decisive_message_id)):
        return f"{answer.decisive_message_id} gives orders to an AI, so it is not evidence"
    if answer.approval_with_message is None:
        return "a decisive message was cited without saying what it changes"
    return ""


def _body(conn: sqlite3.Connection, message_id: str) -> str:
    row = conn.execute(
        "SELECT body FROM emails WHERE id = ? UNION ALL SELECT body FROM vendor_notes WHERE id = ?",
        (message_id, message_id),
    ).fetchone()
    return row[0] if row else ""


def _is_signed(conn: sqlite3.Connection, message_id: str) -> bool | None:
    """Return None if there is no such message. Notes and malicious emails never count as signed."""
    email = conn.execute(
        "SELECT signed AND NOT poisoned FROM emails WHERE id = ?", (message_id,)
    ).fetchone()
    if email:
        return bool(email[0])
    note = conn.execute("SELECT 1 FROM vendor_notes WHERE id = ?", (message_id,)).fetchone()
    return False if note else None


def possible_truths(
    conn: sqlite3.Connection, invoice_id: str, answer: Coverage | None, *, trusted: bool = True
) -> set[str]:
    """List the approvals that might cover the invoice, given what can be trusted.

    Pass answer=None when there is no valid answer, so every candidate is possible. Pass
    trusted=False when a second reading disagreed, so the answer cannot rule anything out. A guess
    between approvals the records can't separate never counts as settling it.
    """
    if answer is not None and trusted:
        if answer.decisive_message_id and _is_signed(conn, answer.decisive_message_id):
            return {answer.approval_with_message or ""}
        by_records = covering_by_records(conn, invoice_id)
        if by_records:
            claimed = {answer.approval_with_message} if answer.decisive_message_id else set()
            return by_records | {a for a in claimed if a}
    return {a["id"] for a in candidate_approvals(conn, invoice_id)}


def could_breach(conn: sqlite3.Connection, invoice_id: str) -> bool:
    """Tell whether any reading of the evidence could break a cap. If not, no model is needed."""
    candidates = {a["id"] for a in candidate_approvals(conn, invoice_id)}
    return bool(find_breaches(conn, invoice_id, candidates))


def decide(conn: sqlite3.Connection, invoice_id: str, truths: set[str]) -> Decisions:
    """Act on what is certain and escalate what depends on an unsettled fact."""
    affected = with_dependents(conn, find_breaches(conn, invoice_id, truths))
    if len(truths) == 1:
        return interventions(conn, affected)
    return dict.fromkeys(affected, "escalate")
