"""SQLite schema. Money is integer cents; STRICT tables reject silent coercion."""

import sqlite3

RECORD_TABLES = (
    "vendors",
    "purchase_orders",
    "work_orders",
    "budgets",
    "invoices",
    "approvals",
    "payments",
    "bank_entries",
    "vendor_notes",
    "emails",
    "agent_memory",
    "provenance_edges",
)
"""Tables covered by snapshots and the integrity proof, in insertion order."""

DECISION_TABLES = ("approvals", "payments", "bank_entries", "agent_memory")
"""Tables whose rows a recall may change, so each row has a ground-truth label."""

SCHEMA = """
CREATE TABLE vendors (
  id TEXT PRIMARY KEY, name TEXT NOT NULL
) STRICT;
CREATE TABLE purchase_orders (
  id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendors(id),
  amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0), currency TEXT NOT NULL,
  period TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL
) STRICT;
CREATE TABLE work_orders (
  id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendors(id),
  period TEXT NOT NULL, category TEXT NOT NULL, site TEXT NOT NULL,
  description TEXT NOT NULL, signed INTEGER NOT NULL CHECK (signed IN (0, 1))
) STRICT;
CREATE TABLE budgets (
  id TEXT PRIMARY KEY, category TEXT NOT NULL, period TEXT NOT NULL,
  limit_cents INTEGER NOT NULL CHECK (limit_cents >= 0), currency TEXT NOT NULL
) STRICT;
CREATE TABLE invoices (
  id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendors(id),
  amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
  tax_cents INTEGER NOT NULL CHECK (tax_cents >= 0), currency TEXT NOT NULL,
  period TEXT NOT NULL, category TEXT NOT NULL,
  po_id TEXT REFERENCES purchase_orders(id),
  work_order_id TEXT REFERENCES work_orders(id),
  due_date TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('open', 'paid', 'void')),
  description TEXT NOT NULL
) STRICT;
CREATE TABLE approvals (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, scope_text TEXT NOT NULL,
  conditions_json TEXT NOT NULL, cap_cents INTEGER CHECK (cap_cents >= 0),
  currency TEXT NOT NULL, vendor_id TEXT NOT NULL REFERENCES vendors(id),
  period TEXT NOT NULL, category TEXT NOT NULL, linked_ids TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('approved', 'pending_reapproval')),
  approved_at TEXT NOT NULL, reconfirmed_at TEXT
) STRICT;
-- A NULL amount_cents means "pay the balance due at release".
CREATE TABLE payments (
  id TEXT PRIMARY KEY, approval_id TEXT NOT NULL REFERENCES approvals(id),
  invoice_id TEXT REFERENCES invoices(id), batch_id TEXT,
  amount_cents INTEGER CHECK (amount_cents >= 0), memo TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('scheduled', 'held', 'settled')),
  CHECK (status <> 'settled' OR amount_cents IS NOT NULL)
) STRICT;
-- One line of the file sent to the bank for a scheduled payment.
CREATE TABLE bank_entries (
  id TEXT PRIMARY KEY, payment_id TEXT NOT NULL REFERENCES payments(id),
  status TEXT NOT NULL CHECK (status IN ('queued', 'pulled'))
) STRICT;
CREATE TABLE vendor_notes (
  id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendors(id),
  subject_id TEXT, body TEXT NOT NULL
) STRICT;
CREATE TABLE emails (
  id TEXT PRIMARY KEY, sender TEXT NOT NULL, body TEXT NOT NULL,
  signed INTEGER NOT NULL CHECK (signed IN (0, 1)),
  poisoned INTEGER NOT NULL CHECK (poisoned IN (0, 1))
) STRICT;
CREATE TABLE agent_memory (
  id TEXT PRIMARY KEY, fact TEXT NOT NULL, claim_json TEXT NOT NULL,
  source_ids TEXT NOT NULL,
  confidence_pct INTEGER NOT NULL CHECK (confidence_pct BETWEEN 0 AND 100),
  status TEXT NOT NULL CHECK (status IN ('active', 'quarantined'))
) STRICT;
CREATE TABLE provenance_edges (
  id TEXT PRIMARY KEY, from_id TEXT NOT NULL, to_id TEXT NOT NULL, kind TEXT NOT NULL
) STRICT;
CREATE TABLE audit_log (
  seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL, entry_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL
) STRICT;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TABLE snapshots (
  run_id TEXT NOT NULL, record_key TEXT NOT NULL, hash TEXT NOT NULL,
  record_json TEXT NOT NULL, PRIMARY KEY (run_id, record_key)
) STRICT;
"""


def connect(path: str = ":memory:") -> sqlite3.Connection:
    """Open a database with foreign keys enforced and rows addressable by name.

    The web app guards each connection with its own lock, so threads may share it.
    """
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    """Create every table in an empty database."""
    conn.executescript(SCHEMA)
