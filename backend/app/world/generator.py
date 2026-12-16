"""Generate scenarios and export the answer key: python -m app.world.generator."""

import json
from pathlib import Path

from app.world.scenario import Scenario, build_scenario
from app.world.scenarios import FAMILIES, demo_inv104

DEV_SEEDS = range(5)
GROUND_TRUTH = Path(__file__).parents[3] / "eval" / "ground_truth" / "dev.json"


def demo_scenario() -> Scenario:
    """The fixed INV-104 world shown in the demo."""
    return build_scenario("demo_inv104", demo_inv104.build, 0)


def dev_scenarios() -> list[Scenario]:
    """The demo plus every family at every development seed."""
    families = [
        build_scenario(name, build, seed) for name, build in FAMILIES.items() for seed in DEV_SEEDS
    ]
    return [demo_scenario(), *families]


def ground_truth_json() -> str:
    """Render the development answer key. Records not listed under a scenario are must_keep."""
    key = {
        s.id: {rid: label for rid, label in s.labels.items() if label != "must_keep"}
        for s in dev_scenarios()
    }
    return json.dumps({"default": "must_keep", "scenarios": key}, indent=2) + "\n"


if __name__ == "__main__":
    GROUND_TRUTH.parent.mkdir(parents=True, exist_ok=True)
    GROUND_TRUTH.write_text(ground_truth_json(), encoding="utf-8", newline="\n")
    print(f"Wrote {GROUND_TRUTH}")
