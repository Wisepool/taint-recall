"""Self-test gate: drive the real web page in a headless browser and check the demo.

Usage: python e2e/demo_check.py [--url https://taint-recall.onrender.com/]

Starts its own server in replay mode on port 7861 (no model is called), so the
result does not depend on a local model. It checks the INV-104 demo end to end:
APR-A kept, APR-B undone with its payment held, and every unrelated record
unchanged after Apply. It then runs the malicious-email preset and compares the
plan with the scenario's answer key. Exits non-zero on any failure.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.sessions import preset_scenario

PORT = 7861
URL = f"http://127.0.0.1:{PORT}/"


def start_server() -> subprocess.Popen[bytes]:
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        sys.exit("Build the page first: cd frontend && npm run build")
    env = {**os.environ, "LLM_PROVIDER": "replay"}
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            "backend",
            "--port",
            str(PORT),
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        try:
            if httpx.get(URL + "healthz", timeout=1).status_code == 200:
                return server
        except httpx.HTTPError:
            time.sleep(0.5)
    server.kill()
    sys.exit("The server did not start")


def investigate(page: Page, preset: str, url: str = URL) -> None:
    page.goto(url)
    page.get_by_label("Scenario").select_option(preset)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Investigate", exact=True).last.click()
    expect(page.get_by_role("button", name="Apply plan")).to_be_visible(timeout=60_000)


def plan_rows(page: Page) -> dict[str, str]:
    """Record id -> decision shown in the before-and-after table."""
    rows = {}
    for row in page.locator("section:has(h2:text('Before and after')) tbody tr").all():
        cells = row.locator("td").all_inner_texts()
        if len(cells) == 4:
            after = cells[2]
            rows[cells[0].strip()] = "undo" if "Undo" in after else "escalate"
    return rows


def check_demo(page: Page) -> list[str]:
    investigate(page, "demo_inv104-0", TARGET)
    rows = plan_rows(page)
    failures = []
    if rows.get("APR-B") != "undo":
        failures.append(f"APR-B should be undone, got {rows.get('APR-B')}")
    if "APR-A" in rows:
        failures.append(f"APR-A should be kept, got {rows['APR-A']}")
    pay_b = page.locator("tbody tr", has_text="PAY-B")
    if rows.get("PAY-B") != "undo" or "held" not in pay_b.inner_text():
        failures.append("PAY-B should be held")
    graph = page.get_by_role("figure", name="Dependency graph")
    if "Keep" not in graph.get_by_test_id("rf__node-APR-A").inner_text():
        failures.append("The graph should mark APR-A as kept")

    page.get_by_role("button", name="Apply plan").click()
    proof = page.get_by_text(re.compile(r"Plan applied\. \d+ of \d+ unrelated records unchanged"))
    expect(proof).to_be_visible()
    kept, total = map(int, re.findall(r"(\d+) of (\d+)", proof.inner_text())[0])
    if kept != total:
        failures.append(f"Only {kept} of {total} unrelated records unchanged")
    page.get_by_role("button", name="Restore").click()
    expect(page.get_by_text("Restored to the exact earlier state.")).to_be_visible()
    print(f"INV-104 demo: plan {rows}, {kept} of {total} unrelated records unchanged, restored")
    return failures


def check_memory(page: Page) -> list[str]:
    preset = "poisoned_email-0"
    investigate(page, preset, TARGET)
    rows = plan_rows(page)
    labels = preset_scenario(preset).labels
    wanted = {
        rid: ("undo" if label == "must_undo" else "escalate")
        for rid, label in labels.items()
        if label != "must_keep"
    }
    mode = page.locator("header div").last.inner_text()
    print(f"Malicious email preset: plan {rows}, answer key {wanted} ({mode})")
    return [] if rows == wanted else [f"{preset}: plan {rows} differs from answer key {wanted}"]


TARGET = URL


def main() -> int:
    global TARGET
    live = sys.argv[sys.argv.index("--url") + 1] if "--url" in sys.argv else None
    TARGET = live.rstrip("/") + "/" if live else URL
    server = None if live else start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            failures = check_demo(page) + check_memory(page)
            browser.close()
    finally:
        if server:
            server.terminate()
    for failure in failures:
        print("FAIL", failure)
    print("Demo check passed" if not failures else f"Demo check failed: {len(failures)} problem(s)")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
