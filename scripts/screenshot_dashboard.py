"""Open the built dashboard in Chrome, fail on script errors, save screenshots.

Used by CI (the runner's preinstalled Chrome, no browser download):

    python scripts/screenshot_dashboard.py site screenshots
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def main(site: str, out: str) -> int:
    index = Path(site).resolve() / "index.html"
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        for scheme in ("light", "dark"):
            page = browser.new_page(
                viewport={"width": 1280, "height": 900},
                device_scale_factor=2,
                color_scheme=scheme,
            )
            page.on("pageerror", lambda exc: problems.append(f"page error: {exc}"))
            page.on(
                "console",
                lambda msg: (
                    problems.append(f"console {msg.type}: {msg.text}")
                    if msg.type == "error"
                    else None
                ),
            )
            page.goto(index.as_uri())
            page.wait_for_selector("#chart-daily svg")
            charts = page.locator(".chart svg").count()
            if charts < 6:
                problems.append(f"{scheme}: expected 6 charts, found {charts}")
            page.screenshot(path=str(target / f"dashboard-{scheme}.png"), full_page=True)
            # A tighter crop of the top of the page for the README.
            page.screenshot(
                path=str(target / f"dashboard-{scheme}-top.png"),
                clip={"x": 0, "y": 0, "width": 1280, "height": 1250},
            )
            page.close()
        browser.close()
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
