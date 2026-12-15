"""Structured (JSON) results, so runs can feed a dashboard or other tools.

Every agent can describe its findings as plain data through
`Agent.structured()`. Those numbers come from the deterministic checks and
calculations, never from the model's wording, so two runs on the same input
give the same JSON and a dashboard never charts something a model made up.

`build_report()` wraps that data in a small, versioned envelope with where and
when the run happened.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from devops_agents import __version__
from devops_agents.core.agent import Agent, AgentResult

SCHEMA = "azure-devops-ai-agents/report/v1"
MODES = ("model", "rules", "demo")


def _pull_request_number(env: Mapping[str, str]) -> int | None:
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        return None
    try:
        event = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    number = (event.get("pull_request") or {}).get("number")
    return number if isinstance(number, int) else None


def ci_context(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Where the run happened. Only set inside GitHub Actions; empty elsewhere."""
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") != "true":
        return {}
    server = env.get("GITHUB_SERVER_URL", "https://github.com")
    repo = env.get("GITHUB_REPOSITORY", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    context: dict[str, Any] = {
        "repository": repo or None,
        "event": env.get("GITHUB_EVENT_NAME") or None,
        "ref": env.get("GITHUB_REF") or None,
        "commit": env.get("GITHUB_SHA") or None,
        "pull_request": _pull_request_number(env),
        "run_url": f"{server}/{repo}/actions/runs/{run_id}" if repo and run_id else None,
    }
    return {k: v for k, v in context.items() if v is not None}


def build_report(
    agent: Agent,
    result: AgentResult,
    mode: str,
    markdown: str = "",
    label: str | None = None,
    context: dict[str, Any] | None = None,
    generated_at: dt.datetime | None = None,
) -> dict[str, Any]:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    when = generated_at or dt.datetime.now(dt.UTC)
    data = agent.structured()
    return {
        "schema": SCHEMA,
        "agent": agent.name,
        "title": agent.title,
        "label": label,
        "generated_at": when.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "tool_version": __version__,
        "run": {
            "mode": mode,
            "model": result.model if mode == "model" else None,
            "turns": result.turns,
            "tool_calls": len(result.tool_calls),
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
        },
        "context": ci_context() if context is None else context,
        "summary": data["summary"],
        "details": data["details"],
        "report_markdown": markdown,
    }


def dumps(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


def load(path: str | Path) -> dict[str, Any]:
    """Read one report file and check it is ours."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError(f"{path}: not an azure-devops-ai-agents report ({SCHEMA})")
    for key in ("agent", "generated_at", "summary", "details"):
        if key not in data:
            raise ValueError(f"{path}: missing {key!r}")
    return data
