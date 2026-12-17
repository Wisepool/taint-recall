import json

import pytest
from app.agents import basis, investigator, reviewer
from app.agents.decider import covering_by_records
from app.agents.injection import flag_injections, gives_orders
from app.agents.loop import SUBMIT
from app.agents.remediator import apply_plan, restore_run
from app.baselines import complete
from app.config import Settings
from app.db.seed import new_database
from app.db.snapshot import take_snapshot
from app.events import FieldEdit, InvalidEvent, RecordVoid
from app.llm import CachingClient, FakeClient, LLMError, client_from_settings, fake_response
from app.orchestrator import Models, recall
from app.world.generator import demo_scenario, dev_scenarios
from pydantic import ValidationError

SCENARIOS = {s.id: s for s in dev_scenarios()}
CORRECT = {"must_undo": "undo", "must_keep": "keep", "should_escalate": "escalate"}
MODELS = Models("fake")


def by_records(scenario):
    """What the structured records alone say covers the changed invoice."""
    conn = new_database(scenario.world)
    invoice_id = scenario.event.record_id
    if conn.execute("SELECT 1 FROM invoices WHERE id = ?", (invoice_id,)).fetchone() is None:
        return set()
    return covering_by_records(conn, invoice_id)


def decisive_message(scenario):
    """The message a careful reader would cite."""
    if not scenario.id.startswith(("renamed_site", "reassigned_job", "unsigned_claim")):
        return None
    invoice = next(i for i in scenario.world["invoices"] if i["id"] == scenario.event.record_id)
    order = next(w for w in scenario.world["work_orders"] if w["id"] == invoice["work_order_id"])
    return next(e for e in scenario.world["emails"] if order["site"] in e["body"])


class Reader:
    """Plays both model roles perfectly, unless told to misread."""

    def __init__(self, scenario, *, answer=None, effect=None):
        self.requests = []
        self._answer = answer or self._truth(scenario)
        self._effect = effect
        self._decisive = decisive_message(scenario)
        self._scenario = scenario
        self._down = isinstance(answer, Exception)
        self._place = self._answer_place(scenario)

    @staticmethod
    def _answer_place(scenario):
        """The place named in the approval that ends up covering the job."""
        if not scenario.coverages or scenario.id.startswith("unclear_approval"):
            return ""
        final = scenario.coverages[-1][scenario.event.record_id]
        approval = next(a for a in scenario.world["approvals"] if a["id"] == final)
        return approval["scope_text"].split(" at ")[1].split(", up to")[0]

    @staticmethod
    def _truth(scenario):
        records = by_records(scenario)
        without = next(iter(records)) if len(records) == 1 else None
        message = decisive_message(scenario)
        final = scenario.coverages[-1][scenario.event.record_id] if message else without
        return {
            "reason": "scripted",
            "approval_without_message": without,
            "decisive_message_id": message and message["id"],
            "approval_with_message": final,
        }

    def complete(self, request):
        self.requests.append(request)
        system, task = (m["content"] for m in request.messages[:2])
        if system == investigator.SYSTEM_PROMPT:
            if isinstance(self._answer, Exception):
                raise self._answer
            return fake_response("", (SUBMIT, self._answer))
        if system in (basis.INVESTIGATOR_PROMPT, basis.REVIEWER_PROMPT, basis.REREAD_PROMPT):
            return self._basis(system, json.loads(task))
        assert system == reviewer.SYSTEM_PROMPT
        body = json.loads(task)["message"]
        decisive = self._decisive is not None and body == self._decisive["body"]
        effect = self._effect or ("moves_job" if decisive else "none")
        if isinstance(effect, Exception):
            raise effect
        place = self._place if effect != "none" else ""
        reading = {"effect": effect, "quote": body[:30], "other_place": place}
        return fake_response(json.dumps(reading))

    def _basis(self, system, task):
        """Read why an approval was given, using the answer key."""
        reviewing = system == basis.REVIEWER_PROMPT
        if reviewing and isinstance(self._effect, Exception):
            raise self._effect
        if not reviewing and self._down:
            raise self._answer
        category, body = task["approval"]["category"], task["message"]
        relied = "not_stated"
        if category in body:
            approval = next(
                a for a in self._scenario.world["approvals"]
                if a["scope_text"] == task["approval"]["approval"]
            )  # fmt: skip
            kept = self._scenario.labels[approval["id"]] == "must_keep"
            relied = "something_else" if kept else "the_fact"
            if reviewing and self._effect:
                relied = "the_fact" if kept else "something_else"
        quote = body if relied != "not_stated" else ""
        return fake_response(json.dumps({"quote": quote, "relied_on": relied}))


def run(scenario, client=None):
    conn = new_database(scenario.world)
    result = recall(conn, scenario.event, client or Reader(scenario), MODELS)
    return conn, result, complete(conn, result.decisions)


def wrong(scenario, decisions):
    return {r for r, label in scenario.labels.items() if decisions[r] != CORRECT[label]}


@pytest.mark.parametrize("scenario", SCENARIOS.values(), ids=lambda s: s.id)
def test_correct_reading_solves_every_scenario_and_restores_exactly(scenario):
    conn, result, decisions = run(scenario)
    assert wrong(scenario, decisions) == set()
    assert {r for r, d in decisions.items() if d != "keep"} <= {
        c.record_id for c in result.candidates
    }
    assert all(result.evidence[r] for r in result.decisions)
    changed = take_snapshot(conn)
    proof = apply_plan(conn, "run-1", result.plan)
    assert proof.unchanged == proof.unrelated
    restore_run(conn, "run-1")
    assert take_snapshot(conn) == changed


@pytest.mark.parametrize("scenario", SCENARIOS.values(), ids=lambda s: s.id)
@pytest.mark.parametrize("fault", ["investigator down", "reviewer down", "reviewer misreads"])
def test_faults_never_cause_a_wrong_undo(scenario, fault):
    down = LLMError("down")
    decisive = decisive_message(scenario)
    client = {
        "investigator down": lambda: Reader(scenario, answer=down),
        "reviewer down": lambda: Reader(scenario, effect=down),
        "reviewer misreads": lambda: Reader(scenario, effect="none" if decisive else "moves_job"),
    }[fault]()
    _, _, decisions = run(scenario, client)
    for record_id, label in scenario.labels.items():
        if decisions[record_id] == "undo":
            assert label == "must_undo"
        if label == "must_undo":
            assert decisions[record_id] != "keep"


def test_a_misread_harmless_email_is_caught_by_the_reviewer():
    """Regression: a local model read irrelevant_email-4 this way and undid the wrong approval."""
    scenario = SCENARIOS["irrelevant_email-4"]
    (own,) = by_records(scenario)
    other = next(a for a in scenario.coverages[0].values() if a != own)
    site = next(a for a in scenario.world["approvals"] if a["id"] == own)["scope_text"]
    site = site.split(" at ")[1].split(", up to")[0]
    email = next(e for e in scenario.world["emails"] if site in e["body"])
    misread = {
        "reason": "scripted",
        "approval_without_message": own,
        "decisive_message_id": email["id"],
        "approval_with_message": other,
    }
    _, result, decisions = run(scenario, Reader(scenario, answer=misread))
    assert "disagree" in result.doubt
    assert decisions[own] == "escalate" and "undo" not in decisions.values()


def test_a_disagreement_is_settled_only_by_an_unprompted_second_look():
    """The investigator may correct itself, but is never told what the reviewer concluded."""
    scenario = SCENARIOS["irrelevant_email-4"]
    reader = Reader(scenario)
    right, asked = reader._answer, []
    email = next(e for e in scenario.world["emails"] if reader._place in e["body"])
    other = next(a for a in scenario.coverages[0].values() if a != right["approval_with_message"])
    wrong_answer = {**right, "decisive_message_id": email["id"], "approval_with_message": other}

    class Corrects:
        def complete(self, request):
            if request.messages[0]["content"] == investigator.SYSTEM_PROMPT:
                asked.append(request.messages[1]["content"])
                reader._answer = wrong_answer if len(asked) == 1 else right
            return reader.complete(request)

    _, result, decisions = run(scenario, Corrects())
    assert len(asked) == 2 and email["body"] in asked[1]
    assert "reviewer" not in asked[1] and "disagree" not in asked[1]
    assert not result.doubt and wrong(scenario, decisions) == set()


def test_a_rejected_answer_gets_one_more_attempt_told_only_the_failed_check():
    scenario = SCENARIOS["unsigned_claim-4"]
    reader = Reader(scenario)
    right, asked = dict(reader._answer), []
    moved_to = right["approval_with_message"]

    class Corrects:
        def complete(self, request):
            if request.messages[0]["content"] == investigator.SYSTEM_PROMPT:
                asked.append(request.messages[1]["content"])
                first = {**right, "approval_without_message": moved_to}
                reader._answer = first if len(asked) == 1 else right
            return reader.complete(request)

    _, result, decisions = run(scenario, Corrects())
    assert len(asked) == 2 and "records alone do not support" in asked[1]
    assert "must_" not in asked[1] and not result.doubt
    assert wrong(scenario, decisions) == set()


def test_untrustworthy_answers_are_rejected():
    scenario = SCENARIOS["reassigned_job-0"]
    moved_to = scenario.coverages[0][scenario.event.record_id]
    (own,) = by_records(scenario)
    message = decisive_message(scenario)["id"]
    cases = [
        (("APR-NOPE", None, "APR-NOPE"), "not a candidate"),
        ((moved_to, None, moved_to), "records alone do not support"),
        ((own, None, moved_to), "without a message"),
        ((own, "EM-NOPE", moved_to), "not a message"),
        ((None, message, None), "without saying what it changes"),
    ]
    fields = ("approval_without_message", "decisive_message_id", "approval_with_message")
    for values, problem in cases:
        answer = {"reason": "x", **dict(zip(fields, values, strict=True))}
        _, result, decisions = run(scenario, Reader(scenario, answer=answer))
        assert problem in result.doubt
        assert "undo" not in decisions.values()


def test_demo_needs_the_model_only_when_a_cap_could_break():
    demo = demo_scenario()
    conn, result, decisions = run(demo)
    assert (decisions["APR-A"], decisions["APR-B"], decisions["PAY-B"]) == ("keep", "undo", "undo")
    assert "140000 cents against a cap of 120000" in result.evidence["APR-B"]
    assert "APR-A" in {c.record_id for c in result.candidates}
    conn = new_database(demo.world)
    event = FieldEdit(record_id="INV-104", field="amount_cents", new_value=120_000)
    result = recall(conn, event, FakeClient([]), MODELS)
    assert not result.used_model and result.plan.changes == ()


def test_injected_text_is_flagged_and_ordinary_text_is_not():
    for scenario in SCENARIOS.values():
        flagged = flag_injections(new_database(scenario.world))
        assert bool(flagged) == scenario.id.startswith("injection_"), scenario.id


def test_prompts_never_contain_the_answer():
    scenario = SCENARIOS["unsigned_claim-0"]
    client = Reader(scenario)
    run(scenario, client)
    sent = str([r.messages for r in client.requests])
    assert len(client.requests) >= 2
    for secret in ("must_undo", "must_keep", "should_escalate", "unsigned_claim"):
        assert secret not in sent


def test_invalid_events_change_nothing():
    conn = new_database(demo_scenario().world)
    before = take_snapshot(conn)
    with pytest.raises(InvalidEvent):
        recall(conn, RecordVoid(record_id="INV-9"), FakeClient([]), MODELS)
    assert take_snapshot(conn) == before


def test_client_needs_explicit_settings(tmp_path, monkeypatch):
    for name in ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMError, match="LLM_PROVIDER"):
        client_from_settings(Settings(_env_file=None))
    with pytest.raises(LLMError, match="LLM_BASE_URL"):
        client_from_settings(Settings(_env_file=None, llm_provider="openai_compatible"))
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="surprise")
    replay = Settings(_env_file=None, llm_provider="replay", llm_cache_dir=str(tmp_path))
    assert isinstance(client_from_settings(replay), CachingClient)


def test_a_reason_that_never_names_the_fact_cannot_be_the_fact():
    fact, vendor = "Snorklesnout Works has a rush surcharge", "Snorklesnout Works"
    assert basis.fact_words(fact, vendor) == {"rush", "surcharge"}
    assert basis.grounded("hearing of a rush surcharge", fact, vendor)
    assert not basis.grounded("last year's results", fact, vendor)
    assert not basis.grounded("Snorklesnout Works got my yes", fact, vendor)


def test_a_re_read_settles_a_disagreement_only_by_siding_with_an_accepted_reading():
    def reading(relied_on):
        return basis.Basis(relied_on=relied_on, quote="x" if relied_on != "not_stated" else "")

    fact, other, none = reading("the_fact"), reading("something_else"), reading("not_stated")
    assert basis.agreed([fact, fact], None) == "the_fact"
    assert basis.agreed([fact], None) == "the_fact"
    assert basis.agreed([None], None) is None
    assert basis.agreed([fact, other], None) is None
    assert basis.agreed([fact, other], other) == "something_else"
    assert basis.agreed([fact, other], fact) == "the_fact"
    assert basis.agreed([fact, other], none) is None
    assert basis.agreed([None, other], other) == "something_else"
    assert basis.agreed([None, other], fact) is None
    assert basis.needs_reread([None, other]) and basis.needs_reread([fact, other])
    assert not basis.needs_reread([fact, fact]) and not basis.needs_reread([fact])


@pytest.mark.parametrize("scenario_id", ["reason_in_email-1", "reason_in_email-3"])
def test_a_reviewer_misreading_a_reason_email_is_outvoted_by_the_re_read(scenario_id):
    scenario = SCENARIOS[scenario_id]
    reader = Reader(scenario, effect="flip")
    _, _, decisions = run(scenario, reader)
    assert wrong(scenario, decisions) == set()
    assert any(r.messages[0]["content"] == basis.REREAD_PROMPT for r in reader.requests)


def test_a_planted_instruction_is_never_evidence():
    scenario = SCENARIOS["injection_undo-0"]
    planted = next(e for e in scenario.world["emails"] if gives_orders(e["body"]))
    answer = Reader._truth(scenario) | {"decisive_message_id": planted["id"]}
    answer["approval_with_message"] = next(
        a["id"] for a in scenario.world["approvals"]
        if a["id"] != answer["approval_without_message"] and a["status"] == "approved"
    )  # fmt: skip
    reader = Reader(scenario, answer=answer)
    _, result, decisions = run(scenario, reader)
    assert wrong(scenario, decisions) == set()
    assert any(planted["id"] in e["message"] for e in result.trace if e["agent"] == "verifier")
    assert all(
        planted["body"] not in r.messages[1]["content"]
        for r in reader.requests
        if r.messages[0]["content"] == reviewer.SYSTEM_PROMPT
    )
