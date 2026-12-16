import json

import pytest
from app.db.seed import new_database
from app.db.snapshot import take_snapshot
from app.tools.toolbox import ToolBox
from app.world.generator import demo_scenario, dev_scenarios


@pytest.fixture
def conn():
    return new_database(demo_scenario().world)


@pytest.fixture
def box(conn):
    return ToolBox(conn)


def data(box, name, **args):
    result = json.loads(box.call(name, json.dumps(args)))
    assert result["ok"], result
    return result["data"]


def test_get_record(box):
    record = data(box, "get_record", record_id="APR-B")
    assert record["table"] == "approvals" and record["cap_cents"] == 120_000


def test_list_related_finds_mentions_both_ways(box):
    related = {r["id"] for r in data(box, "list_related", record_id="APR-A")}
    assert {"INV-109", "PAY-A"} <= related and "APR-B" not in related
    assert any(r.startswith("NOTE-") for r in related)


def test_search_finds_the_renaming_email():
    scenario = next(s for s in dev_scenarios() if s.id == "renamed_site-0")
    box = ToolBox(new_database(scenario.world))
    invoice = data(box, "get_record", record_id=scenario.event.record_id)
    site = data(box, "get_record", record_id=invoice["work_order_id"])["site"]
    hits = data(box, "search_records", query=site, table="emails")
    assert site in hits[0]["body"]


def test_search_with_no_match_is_empty(box):
    assert data(box, "search_records", query="zzzz") == []
    assert data(box, "search_records", query="!!!") == []


def test_sum_in_scope(box):
    scope = data(box, "sum_in_scope", vendor_id="VEN-7", period="2026-03", category="cleaning")
    assert scope["total_cents"] == 100_000
    assert [i["id"] for i in scope["invoices"]] == ["INV-104"]


@pytest.mark.parametrize(
    ("operator", "holds"), [("<=", True), ("<", False), ("==", True), (">=", True), (">", False)]
)
def test_evaluate_condition(box, operator, holds):
    result = data(
        box, "evaluate_condition", amounts_cents=[100, 20], operator=operator, limit_cents=120
    )
    assert result["total_cents"] == 120 and result["holds"] is holds


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("drop_tables", "{}"),
        ("get_record", "not json"),
        ("get_record", "[]"),
        ("get_record", "{}"),
        ("get_record", '{"record_id": "NOPE-1"}'),
        ("get_record", '{"record_id": "APR-A", "sql": "DELETE"}'),
        ("get_record", '{"record_id": 7}'),
        ("list_related", '{"record_id": "x\' OR 1=1 --"}'),
        ("search_records", '{"query": "x", "table": "audit_log"}'),
        ("evaluate_condition", '{"amounts_cents": [1.5], "limit_cents": 1}'),
        ("evaluate_condition", '{"amounts_cents": [true], "limit_cents": 1}'),
        ("evaluate_condition", '{"amounts_cents": [-5], "limit_cents": 1}'),
    ],
)
def test_bad_calls_return_readable_errors(box, name, arguments):
    result = json.loads(box.call(name, arguments))
    assert result["ok"] is False and result["error"]


def test_writes_are_blocked_during_a_tool_call(conn, box):
    before = take_snapshot(conn)
    args_type = box._tools["get_record"][0]
    box._tools["get_record"] = (
        args_type,
        lambda args: conn.execute("UPDATE vendors SET name = 'x'"),
    )
    assert json.loads(box.call("get_record", '{"record_id": "APR-A"}'))["ok"] is False
    assert take_snapshot(conn) == before
    conn.execute("UPDATE vendors SET name = name")


def test_definitions_are_json_schema(box):
    for definition in box.definitions():
        function = definition["function"]
        assert function["description"] and function["parameters"]["type"] == "object"
        json.dumps(definition)
