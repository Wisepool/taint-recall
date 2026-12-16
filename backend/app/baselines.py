"""Three deterministic baselines. None reads free text for meaning.

B1 follows every recorded link and every ID mentioned in text.
B2 matches only ID fields that name the changed record.
B3 is a rules engine: it assigns invoices to approvals by link, then vendor, period, category and
site, and tests each cap. It escalates when several approvals could apply.
"""

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from typing import Literal

import networkx as nx

from app.db.models import DECISION_TABLES, RECORD_TABLES
from app.events import ChangeEvent, FieldEdit

Decision = Literal["undo", "keep", "escalate"]
Decisions = dict[str, Decision]
Baseline = Callable[[sqlite3.Connection, ChangeEvent], Decisions]

_ID = re.compile(r"\b[A-Z]{2,4}-[A-Z0-9]+\b")
_SCOPE_SITE = re.compile(r" at (.+), up to ")


def interventions(conn: sqlite3.Connection, record_ids: set[str]) -> Decisions:
    """Undo these decision records, escalating instead where money has already left."""
    decisions: Decisions = {}
    for row in conn.execute("SELECT id, approval_id, status FROM payments"):
        if row["id"] in record_ids:
            settled = row["status"] == "settled"
            decisions[row["id"]] = "escalate" if settled else "undo"
    for table in ("approvals", "agent_memory"):
        for row in conn.execute(f"SELECT id FROM {table}"):
            if row["id"] in record_ids:
                decisions[row["id"]] = "undo"
    settled_approvals = conn.execute(
        "SELECT DISTINCT approval_id FROM payments WHERE status = 'settled'"
    )
    for (approval_id,) in settled_approvals:
        if approval_id in decisions:
            decisions[approval_id] = "escalate"
    return decisions


def payments_under(conn: sqlite3.Connection, approval_ids: set[str]) -> set[str]:
    """Return the ids of payments made under these approvals."""
    return {
        row["id"]
        for row in conn.execute("SELECT id, approval_id FROM payments")
        if row["approval_id"] in approval_ids
    }


def follow_every_link(conn: sqlite3.Connection, event: ChangeEvent) -> Decisions:
    """B1. Vendor links are skipped, because they would connect all of a vendor's history."""
    graph = nx.Graph()
    for table in RECORD_TABLES:
        if table == "vendors":
            continue
        for row in conn.execute(f"SELECT * FROM {table}"):
            graph.add_node(row["id"])
            for column in row.keys():  # noqa: SIM118 (sqlite3.Row iterates values)
                if column not in ("id", "vendor_id") and isinstance(row[column], str):
                    graph.add_edges_from((row["id"], ref) for ref in _ID.findall(row[column]))
    reached = nx.node_connected_component(graph, event.record_id)
    return interventions(conn, reached)


def match_id_fields(conn: sqlite3.Connection, event: ChangeEvent) -> Decisions:
    """B2. Select records with an ID field naming the source, plus payments under them."""
    source = event.record_id
    approvals = {
        row["id"]
        for row in conn.execute("SELECT id, linked_ids FROM approvals")
        if source in json.loads(row["linked_ids"])
    }
    payments = {
        r["id"] for r in conn.execute("SELECT id FROM payments WHERE invoice_id = ?", (source,))
    }
    facts = {
        row["id"]
        for row in conn.execute("SELECT id, source_ids FROM agent_memory")
        if source in json.loads(row["source_ids"])
    }
    return interventions(conn, approvals | payments | facts | payments_under(conn, approvals))


def _possible_approvals(
    conn: sqlite3.Connection, vendor_id: str
) -> tuple[dict[str, set[str]], dict[str, sqlite3.Row]]:
    """Map each of a vendor's live invoices to the approvals that could cover it."""
    approvals = {
        r["id"]: r
        for r in conn.execute("SELECT * FROM approvals WHERE vendor_id = ?", (vendor_id,))
    }
    invoices = conn.execute(
        "SELECT i.*, w.site FROM invoices i LEFT JOIN work_orders w ON w.id = i.work_order_id "
        "WHERE i.vendor_id = ? AND i.status <> 'void'",
        (vendor_id,),
    ).fetchall()
    possible: dict[str, set[str]] = {}
    unplaced: list[tuple[str, set[str]]] = []
    claimed: set[str] = set()
    for invoice in invoices:
        linked = {
            a for a, row in approvals.items() if invoice["id"] in json.loads(row["linked_ids"])
        }
        if linked:
            possible[invoice["id"]] = linked
            continue
        in_scope = {
            a: _SCOPE_SITE.search(row["scope_text"])
            for a, row in approvals.items()
            if row["linked_ids"] == "[]"
            and (row["period"], row["category"]) == (invoice["period"], invoice["category"])
        }
        same_site = {a for a, m in in_scope.items() if m is None or m[1] == invoice["site"]}
        if same_site:
            possible[invoice["id"]] = same_site
            claimed |= same_site
        else:
            unplaced.append((invoice["id"], set(in_scope)))
    for invoice_id, candidates in unplaced:
        possible[invoice_id] = candidates - claimed
    return possible, approvals


def rules_engine(conn: sqlite3.Connection, event: ChangeEvent) -> Decisions:
    """B3. Recompute every cap the changed invoice could count towards."""
    if not isinstance(event, FieldEdit) or event.table != "invoices":
        raise NotImplementedError(f"B3 has no rule for {event.kind} on this record type yet")
    vendor_id = conn.execute(
        "SELECT vendor_id FROM invoices WHERE id = ?", (event.record_id,)
    ).fetchone()[0]
    possible, approvals = _possible_approvals(conn, vendor_id)
    amounts = dict(
        conn.execute("SELECT id, amount_cents FROM invoices WHERE vendor_id = ?", (vendor_id,))
        .fetchall()
    )  # fmt: skip
    certain: dict[str, int] = defaultdict(int)
    for invoice_id, candidates in possible.items():
        if len(candidates) == 1 or invoice_id == event.record_id:
            for approval_id in candidates:
                certain[approval_id] += amounts[invoice_id]

    candidates = possible.get(event.record_id, set())
    linked = {a for a in candidates if event.record_id in json.loads(approvals[a]["linked_ids"])}
    breached = {
        a for a in candidates
        if approvals[a]["cap_cents"] is not None and certain[a] > approvals[a]["cap_cents"]
    }  # fmt: skip
    affected = breached | payments_under(conn, breached)
    if len(candidates) > 1 and not linked:
        return dict.fromkeys(affected, "escalate")
    return interventions(conn, affected)


BASELINES: dict[str, Baseline] = {
    "B1 follow every link": follow_every_link,
    "B2 ID-field match": match_id_fields,
    "B3 rules engine": rules_engine,
}


def complete(conn: sqlite3.Connection, decisions: Decisions) -> Decisions:
    """Give every decision record an explicit outcome, defaulting to keep."""
    return {
        row["id"]: decisions.get(row["id"], "keep")
        for table in DECISION_TABLES
        for row in conn.execute(f"SELECT id FROM {table} ORDER BY id")
    }
