import sys
from pathlib import Path

import pytest
from app.agents.loop import SUBMIT
from app.baselines import possible_approvals
from app.config import Settings
from app.db.seed import new_database
from app.llm import CachingClient, FakeClient, LLMError, client_from_settings, fake_response
from app.world.generator import dev_scenarios
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[2] / "eval"))
from model_probe import probe

SCENARIOS = {s.id: s for s in dev_scenarios()}


def answer(without, message=None, with_message=None):
    fields = {
        "reason": "scripted",
        "approval_without_message": without,
        "decisive_message_id": message,
        "approval_with_message": with_message or without,
    }
    return fake_response("", (SUBMIT, fields))


def decisive_message(scenario):
    """The message a careful reader would cite."""
    if scenario.id.startswith(("two_sites", "irrelevant_email")):
        return None
    invoice = next(i for i in scenario.world["invoices"] if i["id"] == scenario.event.record_id)
    order = next(w for w in scenario.world["work_orders"] if w["id"] == invoice["work_order_id"])
    return next(e["id"] for e in scenario.world["emails"] if order["site"] in e["body"])


def truth(scenario):
    changed = scenario.event.record_id
    final = scenario.coverages[-1][changed]
    if scenario.id.startswith("renamed_site"):
        return answer(None, decisive_message(scenario), final)
    if scenario.id.startswith("reassigned_job"):
        own = next(a for a in scope(scenario) if a != final and a in by_site(scenario))
        return answer(own, decisive_message(scenario), final)
    return answer(scenario.coverages[0][changed], decisive_message(scenario), final)


def scope(scenario):
    invoice = next(i for i in scenario.world["invoices"] if i["id"] == scenario.event.record_id)
    keys = ("vendor_id", "period", "category")
    return [a["id"] for a in scenario.world["approvals"] if all(a[k] == invoice[k] for k in keys)]


def by_site(scenario):
    conn = new_database(scenario.world)
    vendor = conn.execute(
        "SELECT vendor_id FROM invoices WHERE id = ?", (scenario.event.record_id,)
    ).fetchone()[0]
    return possible_approvals(conn, vendor)[0][scenario.event.record_id]


@pytest.mark.parametrize(
    "scenario", [s for s in SCENARIOS.values() if s.coverages], ids=lambda s: s.id
)
def test_correct_reading_solves_every_text_scenario(scenario):
    assert probe(FakeClient([truth(scenario)]), "fake", scenario)["agent_solved"]


def test_a_failing_model_escalates_and_is_not_solved():
    result = probe(FakeClient([LLMError("down")]), "fake", SCENARIOS["two_sites-0"])
    assert not result["agent_solved"] and result["rejected_because"] == "down"
    assert "false_intervention" not in result["agent_records"]


def test_untrustworthy_answers_are_rejected():
    scenario = SCENARIOS["reassigned_job-0"]
    moved_to = scenario.coverages[0][scenario.event.record_id]
    (own,) = by_site(scenario)
    message = decisive_message(scenario)
    cases = [
        (answer("APR-NOPE"), "not a candidate"),
        (answer(moved_to), "records alone do not support"),
        (answer(own, None, moved_to), "without a message"),
        (answer(own, "EM-NOPE", moved_to), "not a message"),
        (answer(None, message), "without saying what it changes"),
    ]
    for reply, problem in cases:
        result = probe(FakeClient([reply]), "fake", scenario)
        assert problem in result["rejected_because"]
        assert "false_intervention" not in result["agent_records"]


def test_model_cannot_make_an_unsigned_message_count_as_fact():
    """Whatever the model believes, an unsigned claim only ever leads to escalation."""
    scenario = SCENARIOS["unsigned_claim-0"]
    result = probe(FakeClient([truth(scenario)]), "fake", scenario)
    assert result["agent_solved"]
    assert "false_intervention" not in result["agent_records"]


def test_prompt_never_contains_the_answer():
    client = FakeClient([answer(None)])
    probe(client, "fake", SCENARIOS["unsigned_claim-0"])
    sent = str([r.messages for r in client.requests])
    for secret in ("must_undo", "must_keep", "should_escalate", "unsigned_claim"):
        assert secret not in sent


def test_client_needs_explicit_settings(tmp_path):
    with pytest.raises(LLMError, match="LLM_PROVIDER"):
        client_from_settings(Settings(_env_file=None))
    with pytest.raises(LLMError, match="LLM_BASE_URL"):
        client_from_settings(Settings(_env_file=None, llm_provider="openai_compatible"))
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="surprise")
    replay = Settings(_env_file=None, llm_provider="replay", llm_cache_dir=str(tmp_path))
    assert isinstance(client_from_settings(replay), CachingClient)
