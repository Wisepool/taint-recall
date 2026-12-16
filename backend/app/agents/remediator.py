"""Turns decisions into a plan, applies it in one transaction, and can restore it exactly."""

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

from app.audit import append_entry
from app.baselines import Decision
from app.db.models import DECISION_TABLES
from app.db.snapshot import canonical_json, take_snapshot
from app.integrity import IntegrityProof, prove_only_changed

UNDO_STATUS = {
    "approvals": ("approved", "pending_reapproval"),
    "payments": ("scheduled", "held"),
    "bank_entries": ("queued", "pulled"),
    "agent_memory": ("active", "quarantined"),
}
"""The only status change an undo may make in each table."""


class RemediationError(RuntimeError):
    """The plan cannot be built, applied or restored safely. Nothing was changed."""


@dataclass(frozen=True)
class PlannedChange:
    """One row of the dry-run diff."""

    table: str
    record_id: str
    old_status: str
    new_status: str
    before_hash: str
    evidence: str

    @property
    def key(self) -> str:
        return f"{self.table}/{self.record_id}"


@dataclass(frozen=True)
class Plan:
    """What would change, and what a person must look at."""

    changes: tuple[PlannedChange, ...]
    escalations: tuple[tuple[str, str], ...]
    """Record id and reason. Escalated records are not modified."""


def build_plan(
    conn: sqlite3.Connection,
    decisions: Mapping[str, Decision],
    evidence: Mapping[str, str] | None = None,
) -> Plan:
    """Dry run: describe every change without writing anything."""
    evidence = evidence or {}
    hashes = take_snapshot(conn)
    changes: list[PlannedChange] = []
    escalations: list[tuple[str, str]] = []
    remaining = dict(decisions)
    for table in DECISION_TABLES:
        for row in conn.execute(f"SELECT id, status FROM {table} ORDER BY id"):
            record_id = row["id"]
            decision = remaining.pop(record_id, "keep")
            reason = evidence.get(record_id, "")
            if decision == "escalate":
                escalations.append((record_id, reason))
            elif decision == "undo":
                old, new = UNDO_STATUS[table]
                if row["status"] == new:
                    continue
                if row["status"] != old:
                    raise RemediationError(f"{record_id} is {row['status']} and cannot be undone")
                key = f"{table}/{record_id}"
                changes.append(PlannedChange(table, record_id, old, new, hashes[key], reason))
            elif decision != "keep":
                raise RemediationError(f"unknown decision for {record_id}")
    if remaining:
        raise RemediationError(f"decisions for unknown records: {sorted(remaining)}")
    return Plan(tuple(changes), tuple(escalations))


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Hold the write lock throughout, and roll everything back on any error."""
    if conn.in_transaction:
        raise RemediationError("another transaction is already open")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _run_actions(conn: sqlite3.Connection, run_id: str) -> set[str]:
    rows = conn.execute("SELECT entry_json FROM audit_log WHERE run_id = ?", (run_id,))
    return {json.loads(row[0])["action"] for row in rows}


def apply_plan(conn: sqlite3.Connection, run_id: str, plan: Plan) -> IntegrityProof:
    """Apply every change or none. Refuses if a planned record changed since the dry run."""
    with _transaction(conn):
        if _run_actions(conn, run_id):
            raise RemediationError(f"run {run_id} was already applied")
        before = take_snapshot(conn)
        append_entry(conn, run_id, {"action": "apply", "changes": len(plan.changes)})
        for change in plan.changes:
            if before.get(change.key) != change.before_hash:
                raise RemediationError(f"{change.record_id} changed after the plan was made")
            if (change.old_status, change.new_status) != UNDO_STATUS.get(change.table):
                raise RemediationError(f"{change.record_id} has a change that is not allowed")
            row = conn.execute(
                f"SELECT * FROM {change.table} WHERE id = ?", (change.record_id,)
            ).fetchone()
            conn.execute(
                "INSERT INTO snapshots (run_id, record_key, hash, record_json) VALUES (?, ?, ?, ?)",
                (run_id, change.key, change.before_hash, canonical_json(dict(row))),
            )
            conn.execute(
                f"UPDATE {change.table} SET status = ? WHERE id = ?",
                (change.new_status, change.record_id),
            )
        after = take_snapshot(conn)
        proof = prove_only_changed(before, after, {c.key for c in plan.changes})
        for change in plan.changes:
            append_entry(
                conn, run_id,
                {
                    "action": "undo", "record": change.key, "evidence": change.evidence,
                    "old_status": change.old_status, "new_status": change.new_status,
                    "before_hash": change.before_hash, "after_hash": after[change.key],
                },
            )  # fmt: skip
        for record_id, reason in plan.escalations:
            append_entry(
                conn, run_id, {"action": "escalate", "record": record_id, "evidence": reason}
            )
    return proof


def restore_run(conn: sqlite3.Connection, run_id: str) -> IntegrityProof:
    """Return every record a run changed to its exact earlier content.

    Refuses if any of them changed since, so later human decisions are never overwritten.
    """
    with _transaction(conn):
        actions = _run_actions(conn, run_id)
        if "apply" not in actions:
            raise RemediationError(f"run {run_id} was never applied")
        if "restore" in actions:
            raise RemediationError(f"run {run_id} was already restored")
        before = take_snapshot(conn)
        applied = {
            entry["record"]: entry["after_hash"]
            for (text,) in conn.execute(
                "SELECT entry_json FROM audit_log WHERE run_id = ?", (run_id,)
            )
            if (entry := json.loads(text))["action"] == "undo"
        }
        saved = conn.execute("SELECT * FROM snapshots WHERE run_id = ?", (run_id,)).fetchall()
        for row in saved:
            key = row["record_key"]
            if before.get(key) != applied.get(key):
                raise RemediationError(f"{key} changed after the recall was applied")
            table, record_id = key.split("/", 1)
            record = json.loads(row["record_json"])
            columns = ", ".join(f"{column} = ?" for column in record)
            conn.execute(
                f"UPDATE {table} SET {columns} WHERE id = ?", (*record.values(), record_id)
            )
        after = take_snapshot(conn)
        proof = prove_only_changed(before, after, set(applied))
        if any(after[row["record_key"]] != row["hash"] for row in saved):
            raise RemediationError("restored records do not match their saved hashes")
        append_entry(conn, run_id, {"action": "restore", "records": sorted(applied)})
    return proof
