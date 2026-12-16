"""Early test: can a free model solve the scenarios where the rules engine stops?

python eval/model_probe.py [--seeds 5] [--families renamed_site,two_sites]

Uses the provider set in .env, development seeds only. Writes eval/results/probe_<model>.json.
"""

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

from app.agents.investigator import investigate
from app.baselines import Decisions, complete, interventions, payments_under, rules_engine
from app.config import Settings
from app.db.seed import new_database
from app.events import apply_event
from app.llm import BudgetExceeded, Client, LLMError, client_from_settings
from app.world.scenario import FIRST_HELD_OUT_SEED, Scenario, build_scenario
from app.world.scenarios import FAMILIES
from run_eval import score

TEXT_FAMILIES = ("renamed_site", "reassigned_job", "unsigned_claim")
CONTROLS = ("two_sites", "irrelevant_email")
RESULTS = Path(__file__).parent / "results"


def probe(
    client: Client, model: str, scenario: Scenario, extra: dict[str, object] | None = None
) -> dict[str, object]:
    """Score the model and the rules engine on one scenario.

    Only approvals in the changed invoice's vendor, period and category are investigated, standing
    in for the Scout until Phase 4. Any model failure counts as an escalation, never as a pass.
    """
    conn = new_database(scenario.world)
    old_value = apply_event(conn, scenario.event)
    candidates = conn.execute(
        "SELECT a.id FROM approvals a JOIN invoices i ON i.vendor_id = a.vendor_id "
        "AND i.period = a.period AND i.category = a.category WHERE i.id = ? ORDER BY a.id",
        (scenario.event.record_id,),
    ).fetchall()
    decisions: Decisions = {}
    details: list[dict[str, object]] = []
    for (approval_id,) in candidates:
        affected = {approval_id} | payments_under(conn, {approval_id})
        started = time.perf_counter()
        try:
            result = investigate(
                client, model, conn, scenario.event, old_value, approval_id, extra=extra
            )
            verdict, reason = result.answer.verdict, result.answer.reason
            tools = [use.name for use in result.tool_uses]
        except BudgetExceeded:
            raise
        except LLMError as error:
            verdict, reason, tools = "ERROR", str(error), []
        if verdict == "BROKEN":
            decisions |= interventions(conn, affected)
        elif verdict != "HOLDS":
            decisions |= dict.fromkeys(affected, "escalate")
        details.append(
            {
                "approval": approval_id,
                "label": scenario.labels[approval_id],
                "verdict": verdict,
                "reason": reason,
                "tools": tools,
                "seconds": round(time.perf_counter() - started, 1),
            }
        )
    agent = score(scenario, complete(conn, decisions))
    rules = score(scenario, complete(conn, rules_engine(conn, scenario.event)))
    conn.close()
    return {
        "scenario": scenario.id,
        "agent_solved": agent["correct"] == agent.total(),
        "rules_solved": rules["correct"] == rules.total(),
        "agent_records": dict(agent),
        "approvals": details,
    }


def main() -> None:
    """Run the probe and save every verdict, right or wrong."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--families", default=",".join(TEXT_FAMILIES + CONTROLS))
    parser.add_argument("--seeds", type=int, default=5)
    args = parser.parse_args()
    settings = Settings()
    client = client_from_settings(settings)
    seeds = range(min(args.seeds, FIRST_HELD_OUT_SEED))
    rows: list[dict[str, object]] = []
    for family in args.families.split(","):
        for seed in seeds:
            scenario = build_scenario(family, FAMILIES[family], seed)
            row = probe(client, settings.model_fast, scenario, settings.llm_extra)
            rows.append(row)
            verdicts = [f"{a['verdict']}({a['label']})" for a in row["approvals"]]
            print(f"{row['scenario']:22} agent={row['agent_solved']!s:5}", *verdicts, flush=True)
    solved: dict[str, Counter[str]] = {}
    for row in rows:
        tally = solved.setdefault(str(row["scenario"]).rsplit("-", 1)[0], Counter())
        tally["agent"] += bool(row["agent_solved"])
        tally["rules"] += bool(row["rules_solved"])
        tally["scenarios"] += 1
    report = {"model": settings.model_fast, "solved": solved, "runs": rows}
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", settings.model_fast)
    (RESULTS / f"probe_{name}.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(solved, indent=2))


if __name__ == "__main__":
    main()
