"""Live check: python e2e/live_check.py [URL]

Opens the deployed app in a fresh browser context with no stored data (like a private window),
runs the INV-104 preset once, and checks the plan, the integrity proof and that the run is
labelled honestly: live, recorded ("Recorded run from ..."), cached, or settled by rules.
Exits non-zero on any failure.
"""

from __future__ import annotations

import re
import sys

from demo_check import plan_rows
from playwright.sync_api import expect, sync_playwright

LIVE = "https://taint-recall.onrender.com/"
LABELS = re.compile(
    r"^(Live run|Recorded run from|Cached result of an identical run at|Settled by exact checks)"
)


def main() -> int:
    url = (sys.argv[1] if len(sys.argv) > 1 else LIVE).rstrip("/") + "/"
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(url, timeout=120_000)  # a sleeping free instance can take a minute to wake
        expect(page.get_by_role("heading", name="Taint Recall")).to_be_visible(timeout=120_000)
        page.get_by_label("Scenario").select_option("demo_inv104-0")
        page.wait_for_load_state("networkidle")
        page.get_by_role("button", name="Investigate", exact=True).last.click()
        expect(page.get_by_role("button", name="Apply plan")).to_be_visible(timeout=120_000)
        rows = plan_rows(page)
        if rows != {"APR-B": "undo", "PAY-B": "undo"}:
            failures.append(f"INV-104 plan should undo APR-B and hold PAY-B, got {rows}")
        label = page.locator("header > div").last.inner_text().strip()
        if not LABELS.match(label):
            failures.append(f"Run label is not one of the honest labels: {label!r}")
        page.get_by_role("button", name="Apply plan").click()
        proof = page.get_by_text(re.compile(r"Plan applied\. (\d+) of (\d+) unrelated"))
        expect(proof).to_be_visible()
        kept, total = re.findall(r"(\d+) of (\d+)", proof.inner_text())[0]
        if kept != total:
            failures.append(f"Only {kept} of {total} unrelated records unchanged")
        print(f"{url}: plan {rows}; label {label!r}; {kept} of {total} unrelated unchanged")
        context.close()
        browser.close()
    for failure in failures:
        print("FAIL", failure)
    print("Live check passed" if not failures else "Live check failed")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
