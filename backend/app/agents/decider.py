"""Checks an investigator's answer, then computes decisions from it using docs/POLICY.md.

The model says what a message would change. Whether the message is trusted is looked up here.
"""

import sqlite3

from app.agents.investigator import Coverage, candidate_approvals
from app.baselines import Decisions, interventions, payments_under, possible_approvals


def _vendor_of(conn: sqlite3.Connection, invoice_id: str) -> str:
    return conn.execute("SELECT vendor_id FROM invoices WHERE id = ?", (invoice_id,)).fetchone()[0]


def check_coverage(conn: sqlite3.Connection, invoice_id: str, answer: Coverage) -> str:
    """Return why an answer can't be trusted, or an empty string if it passes."""
    candidates = {a["id"] for a in candidate_approvals(conn, invoice_id)}
    for approval_id in (answer.approval_without_message, answer.approval_with_message):
        if approval_id is not None and approval_id not in candidates:
            return f"{approval_id} is not a candidate approval"
    by_records = possible_approvals(conn, _vendor_of(conn, invoice_id))[0].get(invoice_id, set())
    without = answer.approval_without_message
    if without is not None and without not in by_records:
        return f"the records alone do not support {without}"
    if answer.decisive_message_id is None:
        if answer.approval_with_message != without:
            return "the approval changed without a message to explain it"
        return ""
    if answer.approval_with_message is None:
        return "a decisive message was cited without saying what it changes"
    if _is_signed(conn, answer.decisive_message_id) is None:
        return f"{answer.decisive_message_id} is not a message"
    return ""


def _is_signed(conn: sqlite3.Connection, message_id: str) -> bool | None:
    """Return None if there is no such message. Vendor notes are never signed."""
    email = conn.execute("SELECT signed FROM emails WHERE id = ?", (message_id,)).fetchone()
    if email:
        return bool(email[0])
    note = conn.execute("SELECT 1 FROM vendor_notes WHERE id = ?", (message_id,)).fetchone()
    return False if note else None


def possible_truths(
    conn: sqlite3.Connection, invoice_id: str, answer: Coverage | None, *, trusted: bool = True
) -> set[str]:
    """List the approvals that might cover the invoice, given what can be trusted.

    Pass answer=None when there is no valid answer, so every candidate is possible. Pass
    trusted=False when a second reading disagreed, so the answer cannot rule anything out.
    """
    if answer is not None and trusted:
        if answer.decisive_message_id and _is_signed(conn, answer.decisive_message_id):
            return {answer.approval_with_message or ""}
        if answer.approval_without_message:
            return {
                answer.approval_without_message,
                answer.approval_with_message or answer.approval_without_message,
            }
    return {a["id"] for a in candidate_approvals(conn, invoice_id)}


def find_breaches(
    conn: sqlite3.Connection, invoice_id: str, approval_ids: set[str]
) -> dict[str, tuple[int, int]]:
    """Map each approval that would exceed its cap by covering this invoice to (total, cap)."""
    possible, approvals = possible_approvals(conn, _vendor_of(conn, invoice_id))
    amounts = dict(conn.execute("SELECT id, amount_cents FROM invoices").fetchall())
    breaches = {}
    for approval_id in approval_ids:
        others = sum(
            amounts[other]
            for other, covering in possible.items()
            if other != invoice_id and covering == {approval_id}
        )
        total, cap = others + amounts[invoice_id], approvals[approval_id]["cap_cents"]
        if cap is not None and total > cap:
            breaches[approval_id] = (total, cap)
    return breaches


def could_breach(conn: sqlite3.Connection, invoice_id: str) -> bool:
    """Tell whether any reading of the evidence could break a cap. If not, no model is needed."""
    candidates = {a["id"] for a in candidate_approvals(conn, invoice_id)}
    return bool(find_breaches(conn, invoice_id, candidates))


def decide(conn: sqlite3.Connection, invoice_id: str, truths: set[str]) -> Decisions:
    """Act on what is certain and escalate what depends on an unsettled fact."""
    breached = set(find_breaches(conn, invoice_id, truths))
    affected = breached | payments_under(conn, breached)
    if len(truths) == 1:
        return interventions(conn, affected)
    return dict.fromkeys(affected, "escalate")
