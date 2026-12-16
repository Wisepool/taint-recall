"""Canonical hashes of every record, used to prove what did and did not change."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from app.db.models import RECORD_TABLES


def canonical_json(value: object) -> str:
    """Serialise to one stable JSON form. NaN and infinity are rejected."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def take_snapshot(conn: sqlite3.Connection) -> dict[str, str]:
    """Map "table/id" to the SHA-256 of that record."""
    return {
        f"{table}/{row['id']}": sha256(canonical_json({"table": table, "record": dict(row)}))
        for table in RECORD_TABLES
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")
    }


def world_hash(snapshot: dict[str, str]) -> str:
    """Collapse a snapshot into one hash."""
    return sha256(canonical_json(snapshot))


@dataclass(frozen=True)
class SnapshotDiff:
    """Record keys that differ between two snapshots."""

    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]
    unchanged: tuple[str, ...]


def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> SnapshotDiff:
    """Compare two snapshots record by record."""
    shared = sorted(before.keys() & after.keys())
    return SnapshotDiff(
        added=tuple(sorted(after.keys() - before.keys())),
        removed=tuple(sorted(before.keys() - after.keys())),
        changed=tuple(k for k in shared if before[k] != after[k]),
        unchanged=tuple(k for k in shared if before[k] == after[k]),
    )
