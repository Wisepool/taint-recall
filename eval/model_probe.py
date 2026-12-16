"""Early test: can a free model solve the scenarios where the rules engine stops?

python eval/model_probe.py [--seeds 5] [--families renamed_site,two_sites]

Uses the provider set in .env, development seeds only. Writes eval/results/probe_coverage_<model>.json.
"""

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

from app.agents.decider import check_coverage, decide
from app.agents.investigator import investigate
from app.baselines import complete, rules_engine
from app.config import Settings
from app.db.seed import new_database
from app.events import apply_event
from app.llm import BudgetExceeded, Client, LLMError, client_from_settings
from app.world.scenario import FIRST_HELD_OUT_SEED, Scenario, build_scenario
from app.world.scenarios import FAMILIES
from run_eval import CORRECT, score

TEXT_FAMILIES = ("renamed_site", "reassigned_job", "unsigned_claim")
CONTROLS = ("two_sites", "irrelevant_email")
RESULTS = Path(__file__).parent / "results"


def probe(
    client: Client, model: str, scenario: Scenario, extra: dict[str, object] | None = None
) -> dict[str, object]:
    """Score the investigator and the rules engine on one scenario.

    A failed or untrustworthy answer becomes an escalation, never a pass by default.
    """
    conn = new_database(scenario.world)
    apply_event(conn, scenario.event)
    invoice_id = scenario.event.record_id
    started = time.perf_counter()
    answer, problem, tools = None, "", []
    try:
        result = investigate(client, model, conn, scenario.event, extra=extra)
        tools = [f"{use.name} {use.arguments}" for use in result.tool_uses]
        problem = check_coverage(conn, invoice_id, result.answer)
        answer = result.answer
    except BudgetExceeded:
        raise
    except LLMError as error:
        problem = str(error)
    decisions = complete(conn, decide(conn, invoice_id, None if problem else answer))
    agent = score(scenario, decisions)
    rules = score(scenario, complete(conn, rules_engine(conn, scenario.event)))
    conn.close()
    return {
        "scenario": scenario.id,
        "agent_solved": agent["correct"] == agent.total(),
        "rules_solved": rules["correct"] == rules.total(),
        "agent_records": dict(agent),
        "answer": answer.model_dump() if answer else None,
        "rejected_because": problem,
        "wrong_records": {
            r: [label, decisions[r]]
            for r, label in scenario.labels.items()
            if decisions[r] != CORRECT[label]
        },
        "tools": tools,
        "seconds": round(time.perf_counter() - started, 1),
    }


def main() -> None:
    """Run the probe and save every verdict, right or wrong."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--families", default=",".join(TEXT_FAMILIES + CONTROLS), help="or 'all'")
    parser.add_argument("--seeds", type=int, default=5)
    args = parser.parse_args()
    settings = Settings()
    client = client_from_settings(settings)
    seeds = range(min(args.seeds, FIRST_HELD_OUT_SEED))
    rows: list[dict[str, object]] = []
    families = FAMILIES if args.families == "all" else args.families.split(",")
    for family in families:
        for seed in seeds:
            scenario = build_scenario(family, FAMILIES[family], seed)
            row = probe(client, settings.model_fast, scenario, settings.llm_extra)
            rows.append(row)
            print(
                f"{row['scenario']:22} agent={row['agent_solved']!s:5} "
                f"rules={row['rules_solved']!s:5} {row['seconds']:5}s "
                f"{row['rejected_because']} {row['wrong_records'] or ''}",
                flush=True,
            )
    solved: dict[str, Counter[str]] = {}
    for row in rows:
        tally = solved.setdefault(str(row["scenario"]).rsplit("-", 1)[0], Counter())
        tally["agent"] += bool(row["agent_solved"])
        tally["rules"] += bool(row["rules_solved"])
        tally["scenarios"] += 1
    report = {"model": settings.model_fast, "design": "coverage", "solved": solved, "runs": rows}
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", settings.model_fast)
    (RESULTS / f"probe_coverage_{name}.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(solved, indent=2))


if __name__ == "__main__":
    main()
