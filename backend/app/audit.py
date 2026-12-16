"""Append-only audit log. Each entry's hash covers the previous one, so edits are detectable.

Cutting entries off the end leaves a valid shorter chain. To detect that, keep the head hash
returned by verify_chain somewhere outside this database and compare it later.
"""

import json
import sqlite3
from datetime import UTC, datetime

from app.db.snapshot import canonical_json, sha256

GENESIS = "0" * 64


class AuditError(RuntimeError):
    """The stored chain does not verify."""


def _entry_hash(seq: int, run_id: str, entry_json: str, prev_hash: str) -> str:
    return sha256(canonical_json([seq, run_id, entry_json, prev_hash]))


def append_entry(conn: sqlite3.Connection, run_id: str, entry: dict[str, object]) -> str:
    """Add one entry inside the caller's transaction and return its hash."""
    last = conn.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    seq, prev_hash = (last["seq"] + 1, last["hash"]) if last else (1, GENESIS)
    entry_json = canonical_json({"at": datetime.now(UTC).isoformat(), **entry})
    digest = _entry_hash(seq, run_id, entry_json, prev_hash)
    conn.execute(
        "INSERT INTO audit_log (seq, run_id, entry_json, prev_hash, hash) VALUES (?, ?, ?, ?, ?)",
        (seq, run_id, entry_json, prev_hash, digest),
    )
    return digest


def read_entries(conn: sqlite3.Connection, run_id: str) -> list[dict[str, object]]:
    """Return one run's entries in order."""
    rows = conn.execute("SELECT entry_json FROM audit_log WHERE run_id = ? ORDER BY seq", (run_id,))
    return [json.loads(row[0]) for row in rows]


def verify_chain(conn: sqlite3.Connection) -> str:
    """Recompute every hash and return the head, or raise AuditError."""
    prev_hash = GENESIS
    for expected_seq, row in enumerate(
        conn.execute("SELECT * FROM audit_log ORDER BY seq"), start=1
    ):
        digest = _entry_hash(row["seq"], row["run_id"], row["entry_json"], prev_hash)
        if (row["seq"], row["prev_hash"], row["hash"]) != (expected_seq, prev_hash, digest):
            raise AuditError(f"audit chain broken at entry {expected_seq}")
        prev_hash = digest
    return prev_hash
