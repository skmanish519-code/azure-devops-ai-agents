"""Build a static results dashboard from JSON reports.

The site is three static files plus the data, so it opens straight from disk
and can be published with GitHub Pages or any web server. Nothing in it calls
Azure, Claude or GitHub.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from collections.abc import Iterable
from importlib.resources import files
from pathlib import Path
from typing import Any

from devops_agents import __version__
from devops_agents.core import report as report_json
from devops_agents.dashboard.metrics import prometheus_text

STATIC = files("devops_agents.dashboard") / "static"
STATIC_FILES = ("index.html", "dashboard.css", "dashboard.js")
AGENTS = ("terraform-review", "aks-troubleshoot", "azure-cost")


def find_reports(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """Load report files; folders are searched for *.json. Other JSON is skipped."""
    reports = []
    for path in paths:
        if path.is_dir():
            for candidate in sorted(path.rglob("*.json")):
                try:
                    reports.append(report_json.load(candidate))
                except ValueError:
                    continue  # some other JSON file in the folder
        elif path.is_file():
            reports.append(report_json.load(path))
        else:
            raise ValueError(f"{path} does not exist")
    return reports


def _slim(report: dict[str, Any]) -> dict[str, Any]:
    """What the page needs. The Markdown text stays out of the public site."""
    return {k: v for k, v in report.items() if k != "report_markdown"}


def site_data(
    reports: list[dict[str, Any]], title: str = "Azure DevOps AI agents", demo: bool = False
) -> dict[str, Any]:
    ordered = sorted(reports, key=lambda r: (r["generated_at"], r["agent"]))
    return {
        "title": title,
        "demo": demo,
        "built_at": dt.datetime.now(dt.UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "tool_version": __version__,
        "reports": {a: [_slim(r) for r in ordered if r["agent"] == a] for a in AGENTS},
    }


def build_site(
    reports: list[dict[str, Any]],
    out: Path,
    title: str = "Azure DevOps AI agents",
    demo: bool = False,
) -> Path:
    """Write the page, its data and a Prometheus snapshot. Returns index.html."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "data").mkdir(exist_ok=True)
    for name in STATIC_FILES:
        with (STATIC / name).open("rb") as src, (out / name).open("wb") as dst:
            shutil.copyfileobj(src, dst)
    data = site_data(reports, title=title, demo=demo)
    text = json.dumps(data, indent=1, ensure_ascii=False)
    (out / "data" / "reports.json").write_text(text + "\n", encoding="utf-8")
    # A script copy lets index.html work when opened from disk (file:// blocks fetch).
    script = text.replace("</", "<\\/")
    (out / "data" / "reports.js").write_text(
        f"window.DASHBOARD_DATA = {script};\n", encoding="utf-8"
    )
    (out / "data" / "metrics.prom").write_text(prometheus_text(reports), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return out / "index.html"
