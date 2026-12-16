import dataclasses
import sqlite3

import pytest
from app.agents.remediator import RemediationError, apply_plan, build_plan, restore_run
from app.audit import AuditError, read_entries, verify_chain
from app.db.seed import new_database
from app.db.snapshot import take_snapshot
from app.events import apply_event
from app.integrity import IntegrityError, prove_only_changed
from app.world.generator import demo_scenario, dev_scenarios

DECISION = {"must_undo": "undo", "must_keep": "keep", "should_escalate": "escalate"}


def prepared(scenario=None):
    scenario = scenario or demo_scenario()
    conn = new_database(scenario.world)
    apply_event(conn, scenario.event)
    plan = build_plan(conn, {r: DECISION[label] for r, label in scenario.labels.items()})
    return conn, plan


def status(conn, table, record_id):
    return conn.execute(f"SELECT status FROM {table} WHERE id = ?", (record_id,)).fetchone()[0]


def test_demo_apply_changes_only_the_plan():
    conn, plan = prepared()
    total = len(take_snapshot(conn))
    proof = apply_plan(conn, "run-1", plan)
    assert status(conn, "approvals", "APR-A") == "approved"
    assert status(conn, "approvals", "APR-B") == "pending_reapproval"
    assert status(conn, "payments", "PAY-B") == "held"
    assert proof.unchanged == proof.unrelated == total - 2
    assert set(proof.changed) == {"approvals/APR-B", "payments/PAY-B"}


@pytest.mark.parametrize("scenario", dev_scenarios(), ids=lambda s: s.id)
def test_restore_returns_exact_hashes(scenario):
    conn, plan = prepared(scenario)
    before = take_snapshot(conn)
    apply_plan(conn, "run-1", plan)
    restore_run(conn, "run-1")
    assert take_snapshot(conn) == before
    verify_chain(conn)


def test_dry_run_and_escalation_write_nothing():
    scenario = next(s for s in dev_scenarios() if s.id == "settled_breach-0")
    conn, plan = prepared(scenario)
    before = take_snapshot(conn)
    assert plan.changes == () and len(plan.escalations) == 2
    apply_plan(conn, "run-1", plan)
    assert take_snapshot(conn) == before
    assert [e["action"] for e in read_entries(conn, "run-1")] == ["apply", "escalate", "escalate"]


def test_failure_midway_rolls_back_everything():
    conn, plan = prepared()
    conn.execute(
        "CREATE TRIGGER boom BEFORE UPDATE ON payments BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )
    before = take_snapshot(conn)
    with pytest.raises(sqlite3.IntegrityError, match="boom"):
        apply_plan(conn, "run-1", plan)
    assert take_snapshot(conn) == before
    assert read_entries(conn, "run-1") == []


def test_hidden_side_effect_is_caught_and_rolled_back():
    conn, plan = prepared()
    conn.execute(
        "CREATE TRIGGER sneaky AFTER UPDATE ON approvals "
        "BEGIN UPDATE vendors SET name = 'Changed' WHERE id = 'VEN-7'; END"
    )
    before = take_snapshot(conn)
    with pytest.raises(IntegrityError, match="VEN-7"):
        apply_plan(conn, "run-1", plan)
    assert take_snapshot(conn) == before


def test_stale_plan_is_refused():
    conn, plan = prepared()
    with conn:
        conn.execute("UPDATE approvals SET reconfirmed_at = '2026-04-01' WHERE id = 'APR-B'")
    with pytest.raises(RemediationError, match="changed after the plan"):
        apply_plan(conn, "run-1", plan)


def test_restore_never_overwrites_a_later_human_decision():
    conn, plan = prepared()
    apply_plan(conn, "run-1", plan)
    with conn:
        conn.execute("UPDATE approvals SET status = 'approved' WHERE id = 'APR-B'")
    before = take_snapshot(conn)
    with pytest.raises(RemediationError, match="changed after the recall"):
        restore_run(conn, "run-1")
    assert take_snapshot(conn) == before


def test_runs_apply_and_restore_once():
    conn, plan = prepared()
    with pytest.raises(RemediationError, match="never applied"):
        restore_run(conn, "run-1")
    apply_plan(conn, "run-1", plan)
    with pytest.raises(RemediationError, match="already applied"):
        apply_plan(conn, "run-1", plan)
    restore_run(conn, "run-1")
    with pytest.raises(RemediationError, match="already restored"):
        restore_run(conn, "run-1")


def test_unsafe_plans_are_refused():
    conn, plan = prepared()
    with pytest.raises(RemediationError, match="unknown records"):
        build_plan(conn, {"APR-NOPE": "undo"})
    settled = conn.execute("SELECT id FROM payments WHERE status = 'settled'").fetchone()[0]
    with pytest.raises(RemediationError, match="cannot be undone"):
        build_plan(conn, {settled: "undo"})
    forged = dataclasses.replace(plan.changes[0], new_status="approved")
    with pytest.raises(RemediationError, match="not allowed"):
        apply_plan(conn, "run-1", dataclasses.replace(plan, changes=(forged,)))


def test_audit_log_is_append_only_and_tampering_is_detected():
    conn, plan = prepared()
    apply_plan(conn, "run-1", plan)
    head = verify_chain(conn)
    assert len(head) == 64
    for statement in ("DELETE FROM audit_log", "UPDATE audit_log SET run_id = 'x'"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(statement)
        conn.rollback()
    conn.execute("DROP TRIGGER audit_log_no_update")
    conn.execute("UPDATE audit_log SET entry_json = '{}' WHERE seq = 2")
    with pytest.raises(AuditError, match="entry 2"):
        verify_chain(conn)


def test_integrity_proof_rejects_missing_records():
    with pytest.raises(IntegrityError, match="removed"):
        prove_only_changed({"a/1": "x", "a/2": "y"}, {"a/1": "x"}, set())
