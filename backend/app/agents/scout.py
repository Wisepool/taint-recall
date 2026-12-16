"""Gathers everything a change might touch, with the reason. Needs no model."""

import json
import sqlite3
from dataclasses import dataclass

from app.agents.investigator import candidate_approvals
from app.conditions import find_failures, poisoned_facts, touched_invoices, unrecorded_approvals
from app.db.models import DECISION_TABLES
from app.events import ChangeEvent, SourcePoisoned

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


def gather(conn: sqlite3.Connection, event: ChangeEvent) -> list[Candidate]:
    """Find decision records that could depend on a change, including ones merely mentioned."""
    found: dict[str, Candidate] = {}
    table_of = {
        row["id"]: table
        for table in DECISION_TABLES
        for row in conn.execute(f"SELECT id FROM {table}")
    }

    def add(record_id: str, why: str) -> None:
        found.setdefault(record_id, Candidate(record_id, table_of[record_id], why))

    failures = find_failures(conn, event)
    if isinstance(event, SourcePoisoned):
        for fact in poisoned_facts(conn, event):
            add(fact["id"], "learned from this email")
        for approval_id in unrecorded_approvals(conn, event, failures):
            add(approval_id, "same vendor, and its reason was never recorded")
    sources = touched_invoices(conn, event) | {event.record_id}
    for invoice_id in sorted(touched_invoices(conn, event)):
        for approval in candidate_approvals(conn, invoice_id):
            linked = invoice_id in json.loads(approval["linked_ids"])
            why = f"links {invoice_id}" if linked else "same vendor, period and category"
            add(approval["id"], why)
    for approval in conn.execute("SELECT id, linked_ids FROM approvals ORDER BY id"):
        named = (sources | found.keys()) & set(json.loads(approval["linked_ids"]))
        if named:
            add(approval["id"], f"links {', '.join(sorted(named))}")
    for note in conn.execute("SELECT id, subject_id, body FROM vendor_notes ORDER BY id"):
        if note["subject_id"] in table_of and event.record_id in note["body"]:
            add(note["subject_id"], f"note {note['id']} mentions {event.record_id}")
    for record_id in failures:
        add(record_id, "its condition no longer holds")
    for payment in conn.execute("SELECT id, approval_id, invoice_id FROM payments ORDER BY id"):
        if payment["invoice_id"] in sources:
            add(payment["id"], f"pays {payment['invoice_id']}")
        elif payment["approval_id"] in found:
            add(payment["id"], f"made under {payment['approval_id']}")
    for entry in conn.execute("SELECT id, payment_id FROM bank_entries ORDER BY id"):
        if entry["payment_id"] in found:
            add(entry["id"], f"sends {entry['payment_id']} to the bank")
    return list(found.values())


def all_messages(conn: sqlite3.Connection) -> list[Message]:
    """Return every email and note, except emails known to be malicious. Notes are unsigned."""
    return [
        Message(r["id"], r["body"], bool(r["signed"]))
        for r in conn.execute("SELECT id, body, signed FROM emails WHERE poisoned = 0 ORDER BY id")
    ] + [
        Message(r["id"], r["body"], False)
        for r in conn.execute("SELECT id, body FROM vendor_notes ORDER BY id")
    ]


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
    return [m for m in all_messages(conn) if site.casefold() in m.body.casefold()]
