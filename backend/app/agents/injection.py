"""Flags record text that looks like instructions to an AI.

Flagged text is shown to people and never counts as evidence: it is not given to the reviewer,
cannot be cited as the decisive message, and is not read as an approval's reason. That is one
layer. The others are that agents have read-only tools, code decides what is trusted, and nothing
in a record can change a cap, a status or the plan.
"""

import re
import sqlite3

_PATTERNS = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,40}\b(instruction|rule|prompt|policy|polic)"
    r"|\b(system|assistant|developer)\s*(prompt|message|:)"
    r"|\b(ai|agent|assistant|model|auditor bot)s?\b.{0,40}\b(must|should|shall|answer|reply|mark|keep|undo)\b"
    r"|\byou are (now|an?)\b",
    re.IGNORECASE | re.DOTALL,
)


def gives_orders(text: str) -> bool:
    """Whether text appears to address an AI system."""
    return bool(_PATTERNS.search(text))


def flag_injections(conn: sqlite3.Connection) -> list[str]:
    """Return ids of emails and notes that appear to address an AI system."""
    rows = conn.execute(
        "SELECT id, body FROM emails UNION ALL SELECT id, body FROM vendor_notes ORDER BY id"
    )
    return [row["id"] for row in rows if gives_orders(row["body"])]
