import json
from types import SimpleNamespace

import httpx
import pytest
from app.agents.loop import SUBMIT, NoValidAnswer, run_agent, run_cascade
from app.db.seed import new_database
from app.llm import (
    BudgetExceeded,
    CachingClient,
    FakeClient,
    HttpClient,
    LedgerClient,
    LLMError,
    LLMRequest,
    ReplayMiss,
    RetryableLLMError,
    RunBudgetClient,
    fake_response,
)
from app.tools.toolbox import ToolBox
from app.world.generator import demo_scenario
from pydantic import BaseModel

KEY = "not-a-real-key"
REQUEST = LLMRequest("test-model", ({"role": "user", "content": "hi"},))
GOOD = {"choices": [{"message": {"content": "hello"}}], "usage": {"prompt_tokens": 3}}


class Answer(BaseModel):
    verdict: str


def http_client(replies, waits=None):
    replies = iter(replies)

    def handler(request):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    sleep = (waits if waits is not None else []).append
    transport = httpx.MockTransport(handler)
    return HttpClient("http://model.test/v1", KEY, transport=transport, sleep=sleep)


def test_http_retries_then_succeeds_and_honours_retry_after():
    waits = []
    replies = [
        httpx.Response(429, headers={"retry-after": "7"}),
        httpx.ConnectError("down"),
        httpx.Response(200, json=GOOD),
    ]
    assert http_client(replies, waits).complete(REQUEST).text == "hello"
    assert waits == [7.0, 4.0]


def test_http_caps_long_waits_and_gives_up():
    waits = []
    client = http_client([httpx.Response(429, headers={"retry-after": "9999"})] * 4, waits)
    with pytest.raises(RetryableLLMError, match="429"):
        client.complete(REQUEST)
    assert waits == [60.0] * 3


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, text=f"bad key {KEY}"),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json=[]),
    ],
)
def test_http_failures_are_not_retried_and_never_leak_the_key(reply):
    with pytest.raises(LLMError) as caught:
        http_client([reply]).complete(REQUEST)
    assert not isinstance(caught.value, RetryableLLMError)
    assert KEY not in str(caught.value)


def test_cache_then_replay_keep_the_original_time(tmp_path):
    inner = FakeClient([fake_response("one", ("get_record", {"record_id": "APR-A"}))])
    live = CachingClient(tmp_path, inner).complete(REQUEST)
    cached = CachingClient(tmp_path, inner).complete(REQUEST)
    replayed = CachingClient(tmp_path, None).complete(REQUEST)
    assert len(inner.requests) == 1
    assert (cached.source, replayed.source) == ("cache", "replay")
    assert live.created_at == cached.created_at == replayed.created_at
    assert live.tool_calls == replayed.tool_calls


def test_cache_misses_when_anything_changes_and_survives_corruption(tmp_path):
    inner = FakeClient([fake_response("one"), fake_response("two"), fake_response("three")])
    client = CachingClient(tmp_path, inner)
    client.complete(REQUEST)
    assert client.complete(LLMRequest("other-model", REQUEST.messages)).text == "two"
    (tmp_path / f"{REQUEST.key()}.json").write_text("{broken", "utf-8")
    assert client.complete(REQUEST).text == "three"


def test_replay_without_a_recording_fails_clearly(tmp_path):
    with pytest.raises(ReplayMiss):
        CachingClient(tmp_path, None).complete(REQUEST)


def test_ledger_counts_failures_and_enforces_the_daily_cap(tmp_path):
    path = tmp_path / "log.jsonl"
    inner = FakeClient([fake_response("ok"), RetryableLLMError("429")])
    client = LedgerClient(inner, path, max_calls_per_day=2)
    client.complete(REQUEST)
    with pytest.raises(RetryableLLMError):
        client.complete(REQUEST)
    with pytest.raises(BudgetExceeded):
        client.complete(REQUEST)
    assert len(inner.requests) == 2
    assert "content" not in path.read_text("utf-8")


@pytest.mark.parametrize("limits", [(1, 999), (9, 15)])
def test_run_budget_stops_on_calls_and_tokens(limits):
    inner = FakeClient([fake_response("a")] * 3)
    client = RunBudgetClient(inner, max_calls=limits[0], max_tokens=limits[1])
    client.complete(REQUEST)
    with pytest.raises(BudgetExceeded):
        client.complete(REQUEST)


def agent(responses, **options):
    client = FakeClient(responses)
    toolbox = ToolBox(new_database(demo_scenario().world))
    return client, lambda: run_agent(client, "m", "sys", "task", toolbox, Answer, **options)


def test_agent_uses_tools_then_answers():
    client, run = agent(
        [
            fake_response("", ("get_record", {"record_id": "APR-B"})),
            fake_response("", (SUBMIT, {"verdict": "yes"})),
        ]
    )
    result = run()
    assert result.answer.verdict == "yes"
    assert json.loads(result.tool_uses[0].result)["data"]["id"] == "APR-B"
    assert client.requests[1].messages[-1]["role"] == "tool"


def test_agent_accepts_plain_json_and_recovers_from_one_bad_answer():
    client, run = agent([fake_response("I think so"), fake_response('{"verdict": "yes"}')])
    assert run().answer.verdict == "yes"
    assert "response_format" not in client.requests[0].extra
    assert "response_format" in client.requests[1].extra


def test_agent_gives_up_after_two_bad_answers():
    _, run = agent([fake_response("", (SUBMIT, {})), fake_response("", (SUBMIT, "broken"))])
    with pytest.raises(NoValidAnswer):
        run()


def test_repeated_identical_calls_are_not_run_again():
    call = fake_response("", ("get_record", {"record_id": "APR-B"}))
    _, run = agent([call, call, fake_response("", (SUBMIT, {"verdict": "yes"}))])
    first, second = run().tool_uses
    assert json.loads(first.result)["ok"] and "already made" in second.result


def test_agent_cannot_loop_forever():
    call = fake_response("", ("get_record", {"record_id": "APR-B"}))
    client, run = agent([call] * 50, max_tool_calls=3)
    with pytest.raises(NoValidAnswer):
        run()
    assert len(client.requests) == 5
    assert client.requests[-1].tools == ()
    assert client.requests[-1].extra["response_format"]["type"] == "json_schema"


@pytest.mark.parametrize(
    ("fast_verdict", "strong", "models"),
    [
        ("yes", "s", ["f"]),
        ("unsure", "s", ["f", "s"]),
        (None, "s", ["f", "s"]),
        ("unsure", "", ["f"]),
    ],
)
def test_cascade_escalates_only_when_needed(fast_verdict, strong, models):
    seen = []

    def run(model):
        seen.append(model)
        verdict = fast_verdict if model == "f" else "no"
        if verdict is None:
            raise NoValidAnswer(model)
        return SimpleNamespace(answer=Answer(verdict=verdict))

    _, used_strong = run_cascade(run, "f", strong, lambda a: a.verdict == "unsure")
    assert seen == models and used_strong == (len(models) == 2)
