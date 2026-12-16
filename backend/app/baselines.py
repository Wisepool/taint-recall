"""Three deterministic baselines. None reads free text for meaning.

B1 follows every recorded link and every ID mentioned in text.
B2 matches only ID fields that name the changed record.
B3 is a rules engine: it checks every recorded condition with the same code the agents use. It
assigns invoices to spending caps by link, then vendor, period, category and site, and escalates
when the records don't settle which approval applies.
"""

import json
import re
import sqlite3
from collections.abc import Callable
from typing import Literal

import networkx as nx

from app.conditions import (
    find_breaches,
    find_failures,
    possible_approvals,
    unrecorded_approvals,
    with_dependents,
)
from app.db.models import DECISION_TABLES, RECORD_TABLES
from app.events import ChangeEvent, RecordVoid, SourcePoisoned

Decision = Literal["undo", "keep", "escalate"]
Decisions = dict[str, Decision]
Baseline = Callable[[sqlite3.Connection, ChangeEvent], Decisions]

_ID = re.compile(r"\b[A-Z]{2,4}-[A-Z0-9]+\b")


def interventions(conn: sqlite3.Connection, record_ids: set[str]) -> Decisions:
    """Undo these decision records, escalating instead where money has already left."""
    decisions: Decisions = {
        row["id"]: "undo"
        for table in DECISION_TABLES
        for row in conn.execute(f"SELECT id FROM {table}")
        if row["id"] in record_ids
    }
    payments = conn.execute("SELECT id, approval_id, status FROM payments").fetchall()
    paid_under = {p["approval_id"] for p in payments if p["status"] == "settled"}
    for payment in payments:
        paid = payment["status"] == "settled"
        broken_and_paid = payment["approval_id"] in paid_under & decisions.keys()
        if payment["id"] in decisions and (paid or broken_and_paid):
            for record_id in with_dependents(conn, {payment["id"]}):
                decisions[record_id] = "escalate"
    for approval_id in paid_under & decisions.keys():
        decisions[approval_id] = "escalate"
    return decisions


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
    return interventions(conn, with_dependents(conn, approvals | payments | facts))


def rules_engine(conn: sqlite3.Connection, event: ChangeEvent) -> Decisions:
    """B3. Check every recorded condition, and every cap the invoice could count towards."""
    failures = find_failures(conn, event)
    decisions = interventions(conn, with_dependents(conn, failures))
    unsettled: set[str] = set()
    if isinstance(event, SourcePoisoned):
        unsettled = set(unrecorded_approvals(conn, event, failures))
    elif isinstance(event, RecordVoid) or event.table == "invoices":
        invoice_id = event.record_id
        vendor_id = conn.execute(
            "SELECT vendor_id FROM invoices WHERE id = ?", (invoice_id,)
        ).fetchone()[0]
        possible, approvals = possible_approvals(conn, vendor_id, include=invoice_id)
        candidates = possible.get(invoice_id, set())
        breached = set(find_breaches(conn, invoice_id, candidates))
        linked = any(invoice_id in json.loads(approvals[a]["linked_ids"]) for a in candidates)
        if len(candidates) == 1 or linked:
            decisions |= interventions(conn, with_dependents(conn, breached))
        else:
            unsettled = breached
    return dict.fromkeys(with_dependents(conn, unsettled), "escalate") | decisions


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
