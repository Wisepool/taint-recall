import sys
from pathlib import Path

import pytest
from app.agents.loop import SUBMIT
from app.config import Settings
from app.llm import CachingClient, FakeClient, LLMError, client_from_settings, fake_response
from app.world.generator import dev_scenarios
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[2] / "eval"))
from model_probe import probe

VERDICT = {"must_undo": "BROKEN", "must_keep": "HOLDS", "should_escalate": "UNSURE"}


def answer(verdict):
    fields = {"covered_invoice_ids": [], "evidence_ids": [], "reason": "scripted"}
    return fake_response("", (SUBMIT, {"verdict": verdict, **fields}))


def scenario(name):
    return next(s for s in dev_scenarios() if s.id == name)


def site_approvals(s):
    """Approvals competing for the changed invoice, in the order the probe visits them."""
    invoice = next(i for i in s.world["invoices"] if i["id"] == s.event.record_id)
    scope = ("vendor_id", "period", "category")
    return [a["id"] for a in s.world["approvals"] if all(a[k] == invoice[k] for k in scope)]


@pytest.mark.parametrize("name", ["renamed_site-0", "reassigned_job-0", "unsigned_claim-0"])
def test_perfect_verdicts_solve_what_the_rules_engine_cannot(name):
    s = scenario(name)
    replies = [answer(VERDICT[s.labels[a]]) for a in site_approvals(s)]
    result = probe(FakeClient(replies), "fake", s)
    assert len(replies) == 3
    assert result["agent_solved"] and not result["rules_solved"]


def test_a_failing_model_is_never_scored_as_solved():
    result = probe(FakeClient([LLMError("down")] * 3), "fake", scenario("renamed_site-0"))
    assert not result["agent_solved"]
    assert [a["verdict"] for a in result["approvals"]] == ["ERROR"] * 3


def test_prompt_never_contains_the_answer():
    s = scenario("unsigned_claim-0")
    client = FakeClient([answer("HOLDS")] * 3)
    probe(client, "fake", s)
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
