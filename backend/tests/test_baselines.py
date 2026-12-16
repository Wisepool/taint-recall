import pytest
from app.baselines import BASELINES, complete, follow_every_link, match_id_fields, rules_engine
from app.db.seed import new_database
from app.db.snapshot import take_snapshot
from app.events import RecordVoid, apply_event
from app.world.generator import demo_scenario, dev_scenarios

CORRECT = {"must_undo": "undo", "must_keep": "keep", "should_escalate": "escalate"}
TEXT_FAMILIES = ("renamed_site", "reassigned_job", "unsigned_claim")


def decide(baseline, scenario):
    conn = new_database(scenario.world)
    apply_event(conn, scenario.event)
    before = take_snapshot(conn)
    decisions = complete(conn, baseline(conn, scenario.event))
    assert take_snapshot(conn) == before, "baselines must be read-only"
    return decisions


def demo_approvals(baseline):
    decisions = decide(baseline, demo_scenario())
    return decisions["APR-A"], decisions["APR-B"], decisions["PAY-B"]


def test_following_links_gets_both_demo_approvals_wrong():
    assert demo_approvals(follow_every_link) == ("undo", "keep", "keep")


def test_id_match_misses_the_hidden_dependency():
    assert demo_approvals(match_id_fields) == ("keep", "keep", "keep")


def test_rules_engine_solves_the_demo():
    assert demo_approvals(rules_engine) == ("keep", "undo", "undo")


@pytest.mark.parametrize("scenario", dev_scenarios(), ids=lambda s: s.id)
def test_rules_engine_solves_exactly_the_families_without_decisive_text(scenario):
    decisions = decide(rules_engine, scenario)
    solved = decisions == {r: CORRECT[label] for r, label in scenario.labels.items()}
    assert solved == (not scenario.id.startswith(TEXT_FAMILIES))


def test_money_already_paid_is_never_undone():
    for scenario in dev_scenarios():
        settled = {p["id"] for p in scenario.world["payments"] if p["status"] == "settled"}
        for baseline in BASELINES.values():
            decisions = decide(baseline, scenario)
            assert all(decisions[p] != "undo" for p in settled)


def test_rules_engine_says_so_when_it_has_no_rule():
    conn = new_database(demo_scenario().world)
    with pytest.raises(NotImplementedError):
        rules_engine(conn, RecordVoid(record_id="INV-104"))
