"""Publish evaluation results: python eval/report.py.

Reads eval/results/held_out.json and dev.json (or baselines_dev.json), writes latest.json, puts a
table into README.md between the results markers, and draws charts into docs/. Every number shown
comes from those files.
"""

import json
from html import escape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
RESULTS = ROOT / "eval" / "results"
START, END = "<!-- results:start -->", "<!-- results:end -->"
INK, MUTED, BAR, SURFACE = "#191919", "#666666", "#257de0", "#ffffff"


def load() -> dict[str, dict[str, Any]]:
    """Return the available result files by split, held-out first."""
    found = {}
    for split, name in (("held_out", "held_out.json"), ("dev", "dev.json")):
        if (RESULTS / name).exists():
            found[split] = json.loads((RESULTS / name).read_text("utf-8"))
    if "dev" not in found:
        found["dev"] = {"split": "dev", **json.loads((RESULTS / "baselines_dev.json").read_text())}
        found["dev"].setdefault("systems", {k: v for k, v in found["dev"].items() if k != "split"})
    return found


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def table(result: dict[str, Any]) -> str:
    """One markdown table of the headline numbers per system."""
    rows = [
        (
            "| System | Scenarios solved | Text-only cases | Wrong undos | Misses | Undo precision "
            "| Undo recall | Unrelated records changed |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, s in result["systems"].items():
        rows.append(
            f"| {name} | {s['scenarios_solved']}/{s['scenarios']} | "
            f"{s['text_scenarios_solved']}/{s['text_scenarios']} | {s['false_interventions']} | "
            f"{s['misses']} | {_pct(s['undo_precision'])} | {_pct(s['undo_recall'])} | "
            f"{s['unrelated_records_changed']} of {s['unrelated_records']} |"
        )
    return "\n".join(rows)


def section(found: dict[str, dict[str, Any]]) -> str:
    """The README block: headline split first, clearly labelled."""
    parts = []
    names = {"held_out": "Held-out scenarios (never used to write prompts or rules)", "dev": "Development"}
    for split, result in found.items():
        about = ", ".join(
            f"{k}: {result[k]}"
            for k in ("model", "prompts", "code", "finished_at")
            if result.get(k)
        )
        parts.append(
            f"**{names[split]}**" + (f" ({about})" if about else "") + "\n\n" + table(result)
        )
        if split == "dev":
            parts.append(
                "Development scenarios were used to tune the prompts, so they flatter the agent."
            )
    charts = "![Scenarios solved](docs/solved.svg)\n![Wrong undos](docs/wrong_undos.svg)"
    return "\n\n".join([*parts, charts, "Regenerate: `python eval/report.py`."])


def bar_chart(title: str, values: list[tuple[str, int]], total: int | None) -> str:
    """A static horizontal bar chart, one hue, values at the bar ends."""
    width, left, row, top = 640, 190, 34, 44
    plot = width - left - 70
    height = top + row * len(values) + 16
    biggest = total or max((v for _, v in values), default=1) or 1
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}" '
            f'font-family="system-ui, sans-serif">'
        ),
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
        f'<text x="0" y="22" font-size="15" font-weight="600" fill="{INK}">{escape(title)}</text>',
        (
            f'<line x1="{left}" x2="{left}" y1="{top - 6}" y2="{height - 12}" stroke="{MUTED}" '
            'stroke-width="1"/>'
        ),
    ]
    for i, (name, value) in enumerate(values):
        y = top + i * row
        length = max(plot * value / biggest, 0)
        label = f"{value}/{total}" if total else str(value)
        out.append(
            f'<text x="{left - 10}" y="{y + 16}" font-size="13" fill="{INK}" '
            f'text-anchor="end">{escape(name)}</text>'
        )
        if length:
            out.append(
                f'<path d="M{left},{y + 4} h{max(length - 4, 0):.1f} a4,4 0 0 1 4,4 v12 '
                f'a4,4 0 0 1 -4,4 h{-max(length - 4, 0):.1f} z" fill="{BAR}">'
                f"<title>{escape(name)}: {label}</title></path>"
            )
        out.append(
            f'<text x="{left + length + 8:.1f}" y="{y + 16}" font-size="13" '
            f'fill="{INK}">{label}</text>'
        )
    return "\n".join([*out, "</svg>"]) + "\n"


def main() -> None:
    """Write latest.json, the charts and the README block."""
    found = load()
    split, headline = next(iter(found.items()))
    (RESULTS / "latest.json").write_text(
        json.dumps({"headline_split": split, **headline}, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )  # fmt: skip
    systems = headline["systems"]
    total = next(iter(systems.values()))["scenarios"]
    docs = ROOT / "docs"
    label = "held-out" if split == "held_out" else "development"
    solved = [(name, s["scenarios_solved"]) for name, s in systems.items()]
    wrong = [(name, s["false_interventions"]) for name, s in systems.items()]
    charts = {
        "solved.svg": bar_chart(f"Scenarios solved ({label} set)", solved, total),
        "wrong_undos.svg": bar_chart(f"Records wrongly undone ({label} set)", wrong, None),
    }
    for name, svg in charts.items():
        (docs / name).write_text(svg, encoding="utf-8", newline="\n")
    readme = ROOT / "README.md"
    text = readme.read_text("utf-8")
    if START not in text:
        text = text.rstrip() + f"\n\n## Results\n\n{START}\n{END}\n"
    before, rest = text.split(START, 1)
    after = rest.split(END, 1)[1]
    readme.write_text(f"{before}{START}\n{section(found)}\n{END}{after}", "utf-8", newline="\n")
    print(f"Published the {label} results to README.md, latest.json and docs/")


if __name__ == "__main__":
    main()
