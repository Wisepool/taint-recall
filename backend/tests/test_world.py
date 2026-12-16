import json

import pytest
from app.db.seed import new_database
from app.db.snapshot import canonical_json, diff_snapshots, take_snapshot, world_hash
from app.events import FieldEdit, InvalidEvent, RecordVoid, SourcePoisoned, apply_event
from app.world.generator import GROUND_TRUTH, demo_scenario, dev_scenarios, ground_truth_json
from app.world.scenario import build_scenario
from app.world.scenarios import FAMILIES
from pydantic import ValidationError

SCENARIOS = dev_scenarios()
each_scenario = pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)


def hash_of(scenario):
    return world_hash(take_snapshot(new_database(scenario.world)))


def test_same_seed_same_hashes():
    again = dev_scenarios()
    assert [hash_of(s) for s in SCENARIOS] == [hash_of(s) for s in again]
    assert [(s.event, s.labels) for s in SCENARIOS] == [(s.event, s.labels) for s in again]


def test_demo_hash_is_pinned():
    """Catches drift between processes, machines and Python versions."""
    assert hash_of(demo_scenario()) == (
        "391aac7462f28cf99f66f6988248358d5d5b7215ded6b59c9c5b4bc6a9177e6f"
    )


def test_different_seeds_differ():
    assert len({hash_of(s) for s in SCENARIOS}) == len(SCENARIOS)


def test_snapshot_ignores_insertion_order():
    world = demo_scenario().world
    reordered = {table: rows[::-1] for table, rows in world.items()}
    assert take_snapshot(new_database(world)) == take_snapshot(new_database(reordered))


@each_scenario
def test_event_changes_only_its_source_record(scenario):
    conn = new_database(scenario.world)
    before = take_snapshot(conn)
    apply_event(conn, scenario.event)
    diff = diff_snapshots(before, take_snapshot(conn))
    assert [key.split("/")[1] for key in diff.changed] == [scenario.event.record_id]
    assert not diff.added and not diff.removed


BREACHED_BY_COLUMNS = """
    SELECT a.id FROM approvals a WHERE a.cap_cents < (
      SELECT COALESCE(SUM(i.amount_cents), 0) FROM invoices i
      WHERE i.vendor_id = a.vendor_id AND i.period = a.period AND i.category = a.category)
"""


def breached_if(conn, coverage):
    """Approvals over their cap, given which approval really covers each invoice."""
    totals = {}
    for invoice_id, approval_id in coverage.items():
        amount = conn.execute(
            "SELECT amount_cents FROM invoices WHERE id = ?", (invoice_id,)
        ).fetchone()[0]
        totals[approval_id] = totals.get(approval_id, 0) + amount
    caps = dict(conn.execute("SELECT id, cap_cents FROM approvals").fetchall())
    return {a for a, total in totals.items() if total > caps[a]}


ORACLE_FAMILIES = list(FAMILIES)[:14]
"""The query only knows spending caps. Families added in Phase 5 still need their own oracle."""


@pytest.mark.parametrize(
    "scenario",
    [s for s in SCENARIOS if s.id.rsplit("-", 1)[0] in ["demo_inv104", *ORACLE_FAMILIES]],
    ids=lambda s: s.id,
)
def test_labels_match_independent_cap_arithmetic(scenario):
    """Recompute labels from the records. Uncertain truths that disagree mean escalate."""
    conn = new_database(scenario.world)

    def breached_sets():
        if scenario.coverages:
            return [breached_if(conn, coverage) for coverage in scenario.coverages]
        return [{row[0] for row in conn.execute(BREACHED_BY_COLUMNS)}]

    assert not any(breached_sets()), "world must be consistent before the change"
    apply_event(conn, scenario.event)
    outcomes = breached_sets()
    settled = {
        r[0] for r in conn.execute("SELECT approval_id FROM payments WHERE status = 'settled'")
    }
    expected = dict.fromkeys(scenario.labels, "must_keep")
    for approval_id in set.union(*outcomes):
        certain = all(approval_id in outcome for outcome in outcomes)
        label = "must_undo" if certain and approval_id not in settled else "should_escalate"
        expected[approval_id] = label
        for (payment_id,) in conn.execute(
            "SELECT id FROM payments WHERE approval_id = ?", (approval_id,)
        ):
            expected[payment_id] = label
    assert scenario.labels == expected


def test_seed_alone_decides_which_wording_is_used():
    """Development seeds never see held-out phrases, and held-out seeds never see these."""
    used = {}

    def probe(builder):
        used[seed] = {builder.phrase(("dev",), ("held-out",)) for _ in range(20)}
        return FAMILIES["two_sites"](builder)

    for seed in (0, 4, 1000, 1004):
        build_scenario("probe", probe, seed)
    assert used == {0: {"dev"}, 4: {"dev"}, 1000: {"held-out"}, 1004: {"held-out"}}


@each_scenario
def test_world_does_not_leak_the_answer(scenario):
    text = canonical_json(scenario.world)
    family = scenario.id.rsplit("-", 1)[0]
    for secret in ("must_undo", "must_keep", "should_escalate", family):
        assert secret not in text


def test_demo_has_no_recorded_path_from_invoice_to_hidden_approval():
    world = demo_scenario().world
    mentions = {
        r["id"] for rows in world.values() for r in rows if "INV-104" in canonical_json(r)
    } - {"INV-104"}
    note = next(r for r in world["vendor_notes"] if r["id"] in mentions)
    assert len(mentions) == 1
    assert note["subject_id"] == "APR-A"


def test_committed_answer_key_is_current():
    assert GROUND_TRUTH.read_text("utf-8") == ground_truth_json()
    assert len(json.loads(ground_truth_json())["scenarios"]) == 1 + 5 * len(FAMILIES)


def test_label_for_unknown_record_is_rejected():
    def bad(builder):
        draft = FAMILIES["explicit_beyond_cap"](builder)
        return type(draft)(draft.event, {"APR-NOPE": "must_undo"})

    with pytest.raises(ValueError, match="unknown records"):
        build_scenario("bad", bad, 0)


@pytest.mark.parametrize("value", [True, -1, 10**12 + 1, "140000"])
def test_bad_amounts_are_rejected_and_change_nothing(value):
    conn = new_database(demo_scenario().world)
    before = take_snapshot(conn)
    event = FieldEdit.model_construct(
        kind="field_edit", table="invoices", record_id="INV-104", field="amount_cents",
        new_value=value,
    )  # fmt: skip
    with pytest.raises(InvalidEvent):
        apply_event(conn, event)
    assert take_snapshot(conn) == before


@pytest.mark.parametrize("value", [True, 1400.0, None])
def test_wrong_types_fail_validation(value):
    with pytest.raises(ValidationError):
        FieldEdit(record_id="INV-104", field="amount_cents", new_value=value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "INV-1"),
        ("amount_cents = 0 --", 1),
        ("due_date", "2026-02-30"),
        ("period", "2026-13"),
        ("currency", "XYZ"),
        ("description", "  "),
        ("description", "\ud800"),
    ],
)
def test_bad_fields_are_rejected(field, value):
    conn = new_database(demo_scenario().world)
    with pytest.raises((InvalidEvent, ValidationError)):
        apply_event(conn, FieldEdit(record_id="INV-104", field=field, new_value=value))


@pytest.mark.parametrize("event", [RecordVoid(record_id="INV-1"), SourcePoisoned(record_id="EM-1")])
def test_unknown_record_is_rejected(event):
    with pytest.raises(InvalidEvent, match="no "):
        apply_event(new_database(demo_scenario().world), event)


def test_void_marks_the_invoice():
    conn = new_database(demo_scenario().world)
    assert apply_event(conn, RecordVoid(record_id="INV-104")) == "open"
    assert conn.execute("SELECT status FROM invoices WHERE id='INV-104'").fetchone()[0] == "void"
