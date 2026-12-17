"""Score the baselines, the agent pipeline and its ablations on seeded scenarios.

python eval/run_eval.py                      baselines only, development seeds, no model
python eval/run_eval.py --agent              adds the agent and ablations (needs the model in .env)
python eval/run_eval.py --agent --split held_out   the headline run; refuses to overwrite itself

Writes eval/results/<split>.json, or baselines_dev.json without --agent.
"""

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents import basis, investigator, reviewer
from app.agents.remediator import apply_plan, build_plan
from app.baselines import BASELINES, Decisions, complete
from app.config import Settings
from app.db.seed import new_database
from app.db.snapshot import diff_snapshots, take_snapshot
from app.events import apply_event
from app.llm import Client, LLMRequest, LLMResponse, client_from_settings
from app.orchestrator import Models, recall
from app.world.generator import dev_scenarios
from app.world.scenario import FIRST_HELD_OUT_SEED, Label, Scenario, build_scenario
from app.world.scenarios import FAMILIES

RESULTS = Path(__file__).parent / "results"
CORRECT = {"must_undo": "undo", "must_keep": "keep", "should_escalate": "escalate"}
HELD_OUT_SEEDS = range(FIRST_HELD_OUT_SEED, FIRST_HELD_OUT_SEED + 10)
TEXT_FAMILIES = (
    "renamed_site", "reassigned_job", "unsigned_claim", "reason_in_email", "reason_unsigned",
)  # fmt: skip
"""Families whose deciding fact appears only in free text."""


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


class Meter:
    """Counts the model use of one run, and whether any answer came from the cache."""

    def __init__(self, inner: Client) -> None:
        self._inner = inner
        self.calls = self.tokens = self.cached = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        response = self._inner.complete(request)
        self.tokens += response.input_tokens + response.output_tokens
        self.cached += response.source != "live"
        return response


@dataclass
class Tally:
    """Everything counted for one system."""

    records: Counter[str] = field(default_factory=Counter)
    undo: Counter[str] = field(default_factory=Counter)
    solved: Counter[str] = field(default_factory=Counter)
    sizes: Counter[str] = field(default_factory=Counter)
    unrelated: int = 0
    unrelated_changed: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)
    runs: list[dict[str, Any]] = field(default_factory=list)

    def add(self, scenario: Scenario, decisions: Decisions, changed: set[str], total: int) -> None:
        """Count one scenario. changed holds the ids that applying the plan really altered."""
        counts = score(scenario, decisions)
        family = scenario.id.rsplit("-", 1)[0]
        solved = counts["correct"] == counts.total()
        self.sizes[family] += 1
        self.solved[family] += solved
        self.records += counts
        for record_id, label in scenario.labels.items():
            wanted, did = label == "must_undo", decisions[record_id] == "undo"
            self.undo["true_positive"] += wanted and did
            self.undo["false_positive"] += did and not wanted
            self.undo["false_negative"] += wanted and not did
            self.undo["correct_escalations"] += (label, decisions[record_id]) == (
                "should_escalate", "escalate",
            )  # fmt: skip
            self.undo["needed_escalations"] += label == "should_escalate"
        should_change = {r for r, label in scenario.labels.items() if label == "must_undo"}
        self.unrelated += total - len(should_change)
        self.unrelated_changed += len(changed - should_change)
        if not solved:
            wrong = {
                r: [label, decisions[r]]
                for r, label in scenario.labels.items()
                if decisions[r] != CORRECT[label]
            }
            self.failures.append({"scenario": scenario.id, "wrong": wrong})

    def report(self) -> dict[str, Any]:
        """Turn the counts into the published numbers."""
        tp, fp, fn = (
            self.undo[k] for k in ("true_positive", "false_positive", "false_negative")
        )  # fmt: skip
        result: dict[str, Any] = {
            "scenarios_solved": self.solved.total(),
            "scenarios": self.sizes.total(),
            "text_scenarios_solved": sum(self.solved[f] for f in TEXT_FAMILIES),
            "text_scenarios": sum(self.sizes[f] for f in TEXT_FAMILIES),
            "false_interventions": self.records["false_intervention"],
            "misses": self.records["miss"],
            "unneeded_escalations": self.records["unneeded_escalation"],
            "unresolved": self.records["unresolved"],
            "correct_escalations": self.undo["correct_escalations"],
            "needed_escalations": self.undo["needed_escalations"],
            "undo_precision": _ratio(tp, tp + fp),
            "undo_recall": _ratio(tp, tp + fn),
            "undo_f1": _ratio(2 * tp, 2 * tp + fp + fn),
            "unrelated_records": self.unrelated,
            "unrelated_records_changed": self.unrelated_changed,
            "solved_by_family": {f: f"{self.solved[f]}/{n}" for f, n in self.sizes.items()},
            "failures": self.failures,
        }
        if self.runs:
            used = [r for r in self.runs if r["calls"]]
            live = [r["seconds"] for r in used if not r["cached"]]
            result["model_use"] = {
                "runs_without_model": len(self.runs) - len(used),
                "median_tokens_when_used": statistics.median(r["tokens"] for r in used)
                if used
                else 0,
                "total_tokens": sum(r["tokens"] for r in used),
                "fully_live_runs": len(live),
                "median_seconds_fully_live": round(statistics.median(live), 1) if live else None,
                "strong_model_runs": sum(r["strong"] for r in used),
            }
        return result


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


System = Callable[[Any, Scenario], tuple[Decisions, dict[str, Any]]]


def baseline_system(name: str) -> System:
    """Wrap a baseline so it is scored exactly like the agent."""

    def run(conn: Any, scenario: Scenario) -> tuple[Decisions, dict[str, Any]]:
        apply_event(conn, scenario.event)
        return BASELINES[name](conn, scenario.event), {}

    return run


def agent_system(client: Client, models: Models) -> System:
    """Run the whole pipeline and record its model use and timeline."""

    def run(conn: Any, scenario: Scenario) -> tuple[Decisions, dict[str, Any]]:
        meter = Meter(client)
        started = time.perf_counter()
        result = recall(conn, scenario.event, meter, models)
        details = {
            "scenario": scenario.id, "calls": meter.calls, "tokens": meter.tokens,
            "cached": meter.cached, "strong": result.used_strong, "doubt": result.doubt,
            "flagged": result.flagged, "seconds": round(time.perf_counter() - started, 1),
            "trace": [{k: v for k, v in e.items() if k != "at"} for e in result.trace],
        }  # fmt: skip
        return result.decisions, details

    return run


def evaluate(
    systems: dict[str, System], scenarios: list[Scenario], *, verbose: bool = False
) -> dict[str, Tally]:
    """Run every system on every scenario, apply its plan and count what really changed."""
    tallies = {name: Tally() for name in systems}
    for number, scenario in enumerate(scenarios, 1):
        for name, system in systems.items():
            conn = new_database(scenario.world)
            decisions, details = system(conn, scenario)
            before = take_snapshot(conn)
            apply_plan(conn, "eval", build_plan(conn, decisions))
            changed = diff_snapshots(before, take_snapshot(conn)).changed
            full = complete(conn, decisions)
            conn.close()
            tallies[name].add(scenario, full, {k.split("/")[1] for k in changed}, len(before))
            if details:
                tallies[name].runs.append(details)
        if verbose:
            agent = tallies["Taint Recall"]
            failed = agent.failures and agent.failures[-1]["scenario"] == scenario.id
            print(
                f"{number}/{len(scenarios)} {scenario.id} {'WRONG' if failed else 'ok'} "
                f"{agent.runs[-1]['seconds']}s {agent.runs[-1]['doubt']}",
                flush=True,
            )
    return tallies


def prompt_fingerprint() -> str:
    """Identify the exact prompts a result was measured with."""
    prompts = (
        investigator.SYSTEM_PROMPT, reviewer.SYSTEM_PROMPT, basis.INVESTIGATOR_PROMPT,
        basis.REVIEWER_PROMPT, basis.REREAD_PROMPT,
    )  # fmt: skip
    return hashlib.sha256("\0".join(prompts).encode()).hexdigest()[:12]


def _commit() -> str:
    git = ["git", "describe", "--always", "--dirty", "--exclude=*"]
    return subprocess.run(git, capture_output=True, text=True, check=False).stdout.strip()


def main() -> int:
    """Run the chosen evaluation and save every number, good or bad."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--agent", action="store_true")
    parser.add_argument("--split", choices=("dev", "held_out"), default="dev")
    args = parser.parse_args()
    if args.split == "held_out" and not args.agent:
        parser.error("held-out seeds are only for the full run; add --agent")
    path = RESULTS / (f"{args.split}.json" if args.agent else "baselines_dev.json")
    if args.split == "held_out" and path.exists():
        print(f"{path} already exists. Held-out seeds are scored once per frozen design.")
        return 1
    if args.split == "dev":
        scenarios = dev_scenarios()
    else:
        scenarios = [build_scenario(n, f, seed) for n, f in FAMILIES.items()
                     for seed in HELD_OUT_SEEDS]  # fmt: skip

    systems = {name: baseline_system(name) for name in BASELINES}
    about: dict[str, Any] = {"split": args.split}
    if args.agent:
        settings = Settings()
        client = client_from_settings(settings)
        models = Models(settings.model_fast, settings.model_strong, extra=settings.llm_extra)
        systems |= {
            "Taint Recall": agent_system(client, models),
            "Without reviewer": agent_system(client, replace(models, review=False)),
            "Without implicit search": agent_system(client, replace(models, implicit=False)),
        }
        about |= {
            "model": settings.model_fast, "strong_model": settings.model_strong or None,
            "prompts": prompt_fingerprint(), "code": _commit(),
            "finished_at": None,
        }  # fmt: skip
    tallies = evaluate(systems, scenarios, verbose=args.agent)
    if args.agent:
        about["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    report = {**about, "systems": {name: tally.report() for name, tally in tallies.items()}}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.agent:
        runs = RESULTS / f"{args.split}_runs.json"
        kept = {name: tally.runs for name, tally in tallies.items() if tally.runs}
        runs.write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8", newline="\n")
    for name, result in report["systems"].items():
        print(
            f"{name:24} solved {result['scenarios_solved']}/{result['scenarios']}  text "
            f"{result['text_scenarios_solved']}/{result['text_scenarios']}  wrong undos "
            f"{result['false_interventions']}  misses {result['misses']}  "
            f"precision {result['undo_precision']}  recall {result['undo_recall']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
