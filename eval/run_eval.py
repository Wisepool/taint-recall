"""Score the baselines on the development scenarios: python eval/run_eval.py.

Writes eval/results/baselines_dev.json. The agent pipeline joins in Phase 5.
"""

import json
from collections import Counter, defaultdict
from pathlib import Path

from app.baselines import BASELINES, Decisions, complete
from app.db.seed import new_database
from app.events import apply_event
from app.world.generator import dev_scenarios
from app.world.scenario import Label, Scenario

RESULTS = Path(__file__).parent / "results" / "baselines_dev.json"
CORRECT = {"must_undo": "undo", "must_keep": "keep", "should_escalate": "escalate"}


def outcome(label: Label, decision: str) -> str:
    """Name what one decision got right or wrong."""
    if decision == CORRECT[label]:
        return "correct"
    if decision == "undo":
        return "false_intervention"
    if decision == "keep":
        return "miss"
    return "unneeded_escalation" if label == "must_keep" else "unresolved"


def score(scenario: Scenario, decisions: Decisions) -> Counter[str]:
    """Count outcomes over every decision record in one scenario."""
    assert decisions.keys() == scenario.labels.keys()
    return Counter(outcome(scenario.labels[r], d) for r, d in decisions.items())


def evaluate(scenarios: list[Scenario]) -> dict[str, object]:
    """Run every baseline on every scenario."""
    report: dict[str, object] = {}
    for name, baseline in BASELINES.items():
        totals: Counter[str] = Counter()
        solved: dict[str, int] = defaultdict(int)
        sizes: Counter[str] = Counter()
        for scenario in scenarios:
            conn = new_database(scenario.world)
            apply_event(conn, scenario.event)
            counts = score(scenario, complete(conn, baseline(conn, scenario.event)))
            conn.close()
            family = scenario.id.rsplit("-", 1)[0]
            sizes[family] += 1
            solved[family] += counts["correct"] == counts.total()
            totals += counts
        report[name] = {
            "scenarios_solved": sum(solved.values()),
            "scenarios": len(scenarios),
            "records": dict(sorted(totals.items())),
            "solved_by_family": {f: f"{solved[f]}/{n}" for f, n in sizes.items()},
        }
    return report


if __name__ == "__main__":
    results = evaluate(dev_scenarios())
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(results, indent=2))
