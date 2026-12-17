"""Capture the README screenshots from the real page: python e2e/screenshots.py

Uses the same replay-mode server as demo_check.py and writes PNGs to docs/screenshots/.
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_check import URL, investigate, start_server

OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    server = start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            investigate(page, "demo_inv104-0")
            page.get_by_test_id("rf__node-APR-B").click()
            page.get_by_role("button", name="Apply plan").click()
            page.get_by_text("Plan applied.").wait_for()
            page.screenshot(path=OUT / "investigate.png", full_page=True)
            page.get_by_role("button", name="Compare").click()
            page.get_by_text("Same change, four systems").wait_for()
            page.screenshot(path=OUT / "compare.png")
            page.get_by_role("button", name="Results").click()
            page.locator("table").wait_for()
            page.screenshot(path=OUT / "results.png")
            page.goto(URL)
            page.get_by_label("Scenario").select_option("injection_keep-0")
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="Investigate", exact=True).last.click()
            page.get_by_role("button", name="Apply plan").wait_for(timeout=60_000)
            page.screenshot(path=OUT / "injection.png")
            browser.close()
    finally:
        server.terminate()
    for path in sorted(OUT.glob("*.png")):
        print(path.relative_to(OUT.parent.parent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
