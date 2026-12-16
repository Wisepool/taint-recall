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


CAP_FAMILIES = ["demo_inv104", *list(FAMILIES)[:14]]
HELD_OUT = [build_scenario(n, f, seed) for n, f in FAMILIES.items() for seed in range(1000, 1010)]


def family_of(scenario):
    return scenario.id.rsplit("-", 1)[0]


def condition_holds(a, rule, live, orders, lost_facts):
    net = sum(i["amount_cents"] for i in live)
    match a["type"]:
        case "spend_cap":
            limit = max(a["cap_cents"] or 0, rule.get("reconfirmed_total_cents", 0))
            return net <= limit and all(i["currency"] == a["currency"] for i in live)
        case "early_discount":
            return all(i["due_date"] <= rule["due_on_or_before"] for i in live)
        case "fx_rate":
            return {i["currency"] for i in live} <= {rule["currency"]}
        case "budget_line":
            return {i["category"] for i in live} <= {rule["category"]}
        case "month_total":
            return net <= rule["max_month_total_cents"]
        case "total_limit":
            return net + sum(i["tax_cents"] for i in live) <= rule["max_with_tax_cents"]
        case "three_way_match":
            return all(i["amount_cents"] <= orders[i["po_id"]]["amount_cents"] for i in live)
        case "terms":
            return not lost_facts
    raise AssertionError(a["type"])


def broken_now(conn, coverage=None):
    """Check every condition in the whole database, sharing no code with app.conditions."""
    rows = {
        table: {r["id"]: dict(r) for r in conn.execute(f"SELECT * FROM {table}")}
        for table in scenario_tables(conn)
    }
    invoices, broken = rows["invoices"], set()
    lost = set()
    for _ in rows["agent_memory"]:
        for fact in rows["agent_memory"].values():
            good = [
                s for s in json.loads(fact["source_ids"])
                if rows["work_orders"].get(s, {}).get("signed")
                or (s in rows["agent_memory"] and s not in lost)
                or (s in rows["emails"] and not rows["emails"][s]["poisoned"])
            ]  # fmt: skip
            if not good:
                lost.add(fact["id"])
    for a in rows["approvals"].values():
        named = set(json.loads(a["linked_ids"]))
        rule = json.loads(a["conditions_json"])
        mine = [i for i in invoices.values() if i["id"] in named]
        if a["type"] == "month_total":
            mine = [i for i in invoices.values() if i["vendor_id"] == a["vendor_id"]]
            mine = [i for i in mine if i["period"] == a["period"]]
        elif (
            coverage
            and a["type"] == "spend_cap"
            and a["vendor_id"] in {invoices[i]["vendor_id"] for i in coverage}
        ):
            mine = [invoices[i] for i, approval in coverage.items() if approval == a["id"]]
        elif a["type"] == "spend_cap" and not named:
            keys = ("vendor_id", "period", "category")
            mine = [i for i in invoices.values() if all(i[k] == a[k] for k in keys)]
        live = [i for i in mine if i["status"] != "void"]
        holds = condition_holds(a, rule, live, rows["purchase_orders"], named & lost)
        if not holds or (mine and not live):
            broken.add(a["id"])
    for p in rows["payments"].values():
        paid_for = invoices.get(p["invoice_id"])
        if paid_for and p["status"] == "scheduled":
            due = paid_for["amount_cents"] + paid_for["tax_cents"]
            if paid_for["status"] == "void" or (p["amount_cents"] or due) != due:
                broken.add(p["id"])
    broken |= {p["id"] for p in rows["payments"].values() if p["approval_id"] in broken}
    broken |= {e["id"] for e in rows["bank_entries"].values() if e["payment_id"] in broken}
    return broken | lost


def scenario_tables(conn):
    names = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    return [r[0] for r in names if r[0] not in ("audit_log", "snapshots")]


@pytest.mark.parametrize("scenario", [*SCENARIOS, *HELD_OUT], ids=lambda s: s.id)
def test_labels_match_a_separate_check_of_every_condition(scenario):
    """Held-out worlds are checked too. No model or system under test runs here."""
    conn = new_database(scenario.world)
    truths = scenario.coverages or (None,)
    assert not any(broken_now(conn, t) for t in truths), "consistent before the change"
    apply_event(conn, scenario.event)
    outcomes = [broken_now(conn, t) for t in truths]
    paid = {r[0] for r in conn.execute("SELECT id FROM payments WHERE status = 'settled'")}
    paid |= {
        r[0] for r in conn.execute("SELECT approval_id FROM payments WHERE status = 'settled'")
    }
    expected = {}
    for record_id in scenario.labels:
        hits = sum(record_id in outcome for outcome in outcomes)
        certain = hits == len(outcomes) and record_id not in paid
        expected[record_id] = "must_undo" if certain else "should_escalate"
        if not hits:
            expected[record_id] = "must_keep"
    differs = {r for r, label in scenario.labels.items() if label != expected[r]}
    if not family_of(scenario).startswith("reason_"):
        assert not differs
        return
    # Only an email says why these approvals were given, so records alone must not explain them.
    approvals = {r for r in differs if r.startswith("APR")}
    assert len(approvals) == 1
    for approval_id in approvals:
        row = conn.execute("SELECT conditions_json FROM approvals WHERE id = ?", (approval_id,))
        assert json.loads(row.fetchone()[0]) == {"basis": "not recorded"}


@pytest.mark.parametrize(
    "scenario", [s for s in SCENARIOS if family_of(s) in CAP_FAMILIES], ids=lambda s: s.id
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
