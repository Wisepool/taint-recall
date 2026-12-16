"""Exact checks of every recorded approval condition. Shared by the agents and the rules engine.

Which approval covers an invoice can depend on free text, so spending caps take the answer as
input (find_breaches). Everything else is settled by the records alone (find_failures).
"""

import json
import re
import sqlite3
from collections.abc import Iterable

from app.events import ChangeEvent, FieldEdit, SourcePoisoned

_SCOPE_SITE = re.compile(r" at (.+), up to ")
UNRECORDED = '{"basis":"not recorded"}'
"""Conditions of an approval that nobody linked to the facts it relied on."""


def possible_approvals(
    conn: sqlite3.Connection, vendor_id: str, include: str = ""
) -> tuple[dict[str, set[str]], dict[str, sqlite3.Row]]:
    """Map each of a vendor's live invoices to the spending caps that could cover it.

    Pass include to keep one voided invoice in the result.
    """
    approvals = {
        r["id"]: r
        for r in conn.execute(
            "SELECT * FROM approvals WHERE vendor_id = ? AND type = 'spend_cap'", (vendor_id,)
        )
    }
    invoices = conn.execute(
        "SELECT i.*, w.site FROM invoices i LEFT JOIN work_orders w ON w.id = i.work_order_id "
        "WHERE i.vendor_id = ? AND (i.status <> 'void' OR i.id = ?)",
        (vendor_id, include),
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


def find_breaches(
    conn: sqlite3.Connection, invoice_id: str, approval_ids: set[str]
) -> dict[str, str]:
    """Map each spending cap that fails if it covers this invoice to the decisive check."""
    invoices = {row["id"]: row for row in conn.execute("SELECT * FROM invoices")}
    invoice = invoices[invoice_id]
    possible, approvals = possible_approvals(conn, invoice["vendor_id"], include=invoice_id)
    breaches = {}
    for approval_id in approval_ids:
        approval = approvals[approval_id]
        others = [
            invoices[other]["amount_cents"]
            for other, covering in possible.items()
            if other != invoice_id and covering == {approval_id}
        ]
        if invoice["status"] == "void":
            if not others:
                breaches[approval_id] = f"{approval_id} would cover only {invoice_id}, now void"
            continue
        if invoice["currency"] != approval["currency"]:
            breaches[approval_id] = (
                f"{approval_id} is in {approval['currency']} but would cover {invoice_id} "
                f"in {invoice['currency']}"
            )
            continue
        agreed = json.loads(approval["conditions_json"]).get("reconfirmed_total_cents", 0)
        cap = approval["cap_cents"]
        total = sum(others) + invoice["amount_cents"]
        if cap is not None and total > max(cap, agreed):
            breaches[approval_id] = (
                f"{approval_id} would cover {total} cents against a cap of {max(cap, agreed)} cents"
            )
    return breaches


def touched_invoices(conn: sqlite3.Connection, event: ChangeEvent) -> set[str]:
    """Return the invoices whose facts this change altered."""
    if isinstance(event, SourcePoisoned):
        return set()
    if isinstance(event, FieldEdit) and event.table == "purchase_orders":
        return {
            r[0]
            for r in conn.execute("SELECT id FROM invoices WHERE po_id = ?", (event.record_id,))
        }
    return {event.record_id}


def find_failures(conn: sqlite3.Connection, event: ChangeEvent) -> dict[str, str]:
    """Map approvals, payments and facts this change breaks, by the records alone, to why."""
    failures = _unsupported_facts(conn, event) if isinstance(event, SourcePoisoned) else {}
    invoices = {row["id"]: row for row in conn.execute("SELECT * FROM invoices")}
    touched = touched_invoices(conn, event)
    for approval in conn.execute("SELECT * FROM approvals ORDER BY id").fetchall():
        linked = json.loads(approval["linked_ids"])
        lost = [record_id for record_id in linked if record_id in failures]
        if lost:
            failures[approval["id"]] = f"{approval['id']} relied on {', '.join(lost)}"
            continue
        if approval["type"] == "spend_cap":
            continue
        if approval["type"] == "month_total":
            mine = [i for i in touched if _in_month(invoices[i], approval)]
        else:
            mine = [i for i in linked if i in touched]
        problem = _problem(conn, approval, [invoices[i] for i in mine])
        if problem:
            failures[approval["id"]] = problem
    for payment in conn.execute("SELECT * FROM payments ORDER BY id").fetchall():
        if payment["invoice_id"] not in touched:
            continue
        invoice = invoices[payment["invoice_id"]]
        due = invoice["amount_cents"] + invoice["tax_cents"]
        if invoice["status"] == "void":
            failures[payment["id"]] = f"{payment['id']} pays {invoice['id']}, which is void"
        elif payment["amount_cents"] not in (None, due):
            failures[payment["id"]] = (
                f"{payment['id']} would pay {payment['amount_cents']} cents but {invoice['id']} "
                f"is now {due} cents"
            )
    return failures


def _in_month(invoice: sqlite3.Row, approval: sqlite3.Row) -> bool:
    keys = ("vendor_id", "period")
    return all(invoice[key] == approval[key] for key in keys)


def _problem(conn: sqlite3.Connection, approval: sqlite3.Row, invoices: list[sqlite3.Row]) -> str:
    """Return why a condition no longer holds, or an empty string."""
    limits = json.loads(approval["conditions_json"])
    name, kind = approval["id"], approval["type"]
    if kind == "month_total" and invoices:
        total = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM invoices "
            "WHERE vendor_id = ? AND period = ? AND status <> 'void'",
            (approval["vendor_id"], approval["period"]),
        ).fetchone()[0]
        limit = limits["max_month_total_cents"]
        return f"{name} allows {limit} cents a month, now {total} cents" if total > limit else ""
    for invoice in invoices:
        ref, total = invoice["id"], invoice["amount_cents"] + invoice["tax_cents"]
        if invoice["status"] == "void":
            return f"{name} depends on {ref}, which is void"
        if kind == "early_discount" and invoice["due_date"] > limits["due_on_or_before"]:
            return (
                f"{name} needs a due date by {limits['due_on_or_before']}, now {ref} is due "
                + (invoice["due_date"])
            )
        if kind == "fx_rate" and invoice["currency"] != limits["currency"]:
            return (
                f"{name} fixes a rate for {limits['currency']}, now {ref} is in "
                + (invoice["currency"])
            )
        if kind == "budget_line" and invoice["category"] != limits["category"]:
            return f"{name} is for {limits['category']}, now {ref} is {invoice['category']}"
        if kind == "total_limit" and total > limits["max_with_tax_cents"]:
            limit = limits["max_with_tax_cents"]
            return f"{name} allows {limit} cents with tax, now {ref} is {total} cents"
        if kind == "three_way_match":
            ordered = conn.execute(
                "SELECT amount_cents FROM purchase_orders WHERE id = ?", (invoice["po_id"],)
            ).fetchone()[0]
            if invoice["amount_cents"] > ordered:
                return (
                    f"{name} needs {ref} to fit its order: {invoice['amount_cents']} cents billed, "
                    f"{ordered} cents ordered"
                )
    return ""


def _unsupported_facts(conn: sqlite3.Connection, event: SourcePoisoned) -> dict[str, str]:
    """Find facts left without any sound source. A fact built on an unsupported fact falls too."""
    facts = {
        row["id"]: json.loads(row["source_ids"])
        for row in conn.execute("SELECT id, source_ids FROM agent_memory ORDER BY id")
    }
    sound = {
        row[0]
        for row in conn.execute(
            "SELECT id FROM emails WHERE signed = 1 AND poisoned = 0 "
            "UNION ALL SELECT id FROM work_orders WHERE signed = 1"
        )
    }
    poisoned = {row[0] for row in conn.execute("SELECT id FROM emails WHERE poisoned = 1")}
    lost: dict[str, str] = {}
    while True:
        found = {
            fact: f"{fact} came from {', '.join(bad)}, which can't be trusted"
            for fact, sources in facts.items()
            if fact not in lost
            and (bad := [s for s in sources if s in poisoned or s in lost])
            and not any(s in sound or (s in facts and s not in lost) for s in sources)
        }
        if not found:
            return lost
        lost |= found


def poisoned_facts(conn: sqlite3.Connection, event: SourcePoisoned) -> list[sqlite3.Row]:
    """Return the facts that name this email as a source, supported elsewhere or not."""
    return [
        row
        for row in conn.execute("SELECT * FROM agent_memory ORDER BY id")
        if event.record_id in json.loads(row["source_ids"])
    ]


def unrecorded_approvals(
    conn: sqlite3.Connection, event: SourcePoisoned, failures: Iterable[str]
) -> dict[str, sqlite3.Row]:
    """Map approvals that don't say what they relied on to the failed fact they might rest on."""
    failed = set(failures)
    by_vendor = {
        json.loads(fact["claim_json"]).get("vendor_id"): fact
        for fact in poisoned_facts(conn, event)
        if fact["id"] in failed
    }
    return {
        row["id"]: by_vendor[row["vendor_id"]]
        for row in conn.execute(
            "SELECT id, vendor_id FROM approvals WHERE conditions_json = ? ORDER BY id",
            (UNRECORDED,),
        )
        if row["vendor_id"] in by_vendor
    }


def with_dependents(conn: sqlite3.Connection, record_ids: Iterable[str]) -> set[str]:
    """Add the payments made under these approvals, and bank entries queued for the payments."""
    affected = set(record_ids)
    for row in conn.execute("SELECT id, approval_id FROM payments"):
        if row["approval_id"] in affected:
            affected.add(row["id"])
    for row in conn.execute("SELECT id, payment_id FROM bank_entries"):
        if row["payment_id"] in affected:
            affected.add(row["id"])
    return affected
