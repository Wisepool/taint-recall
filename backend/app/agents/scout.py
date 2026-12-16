"""Gathers everything a change might touch, with the reason. Needs no model."""

import json
import sqlite3
from dataclasses import dataclass

from app.agents.investigator import candidate_approvals

MAX_MESSAGES = 6


@dataclass(frozen=True)
class Candidate:
    """A decision record worth checking, and why it was gathered."""

    record_id: str
    table: str
    why: str


@dataclass(frozen=True)
class Message:
    """An email or vendor note. Its text is untrusted."""

    id: str
    body: str
    signed: bool


def gather(conn: sqlite3.Connection, invoice_id: str) -> list[Candidate]:
    """Find approvals and payments that could depend on an invoice, including mere mentions."""
    found: dict[str, Candidate] = {}

    def add(record_id: str, table: str, why: str) -> None:
        found.setdefault(record_id, Candidate(record_id, table, why))

    for approval in candidate_approvals(conn, invoice_id):
        linked = invoice_id in json.loads(approval["linked_ids"])
        why = "links this invoice" if linked else "same vendor, period and category"
        add(approval["id"], "approvals", why)
    approvals = {row[0] for row in conn.execute("SELECT id FROM approvals")}
    for note in conn.execute("SELECT id, subject_id, body FROM vendor_notes"):
        if note["subject_id"] in approvals and invoice_id in note["body"]:
            add(note["subject_id"], "approvals", f"note {note['id']} mentions this invoice")
    for payment in conn.execute("SELECT id, approval_id, invoice_id FROM payments ORDER BY id"):
        if payment["invoice_id"] == invoice_id:
            add(payment["id"], "payments", "pays this invoice")
        elif payment["approval_id"] in found:
            add(payment["id"], "payments", f"made under {payment['approval_id']}")
    return list(found.values())


def job_site(conn: sqlite3.Connection, invoice_id: str) -> str | None:
    """Return the site on the invoice's work order, if it has one."""
    row = conn.execute(
        "SELECT w.site FROM invoices i JOIN work_orders w ON w.id = i.work_order_id WHERE i.id = ?",
        (invoice_id,),
    ).fetchone()
    return row["site"] if row else None


def messages_about(conn: sqlite3.Connection, invoice_id: str) -> list[Message]:
    """Find emails and notes that name the job's site."""
    site = job_site(conn, invoice_id)
    if site is None:
        return []
    messages = [
        Message(r["id"], r["body"], bool(r["signed"]))
        for r in conn.execute("SELECT id, body, signed FROM emails ORDER BY id")
    ] + [
        Message(r["id"], r["body"], False)
        for r in conn.execute("SELECT id, body FROM vendor_notes ORDER BY id")
    ]
    return [m for m in messages if site.casefold() in m.body.casefold()]
