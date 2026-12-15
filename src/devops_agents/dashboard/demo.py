"""A demo history for the dashboard, built from the bundled samples.

One sample per agent is a single point in time, and a dashboard needs a
history. This module makes one: twelve pull requests that each change part of
the sample plan, nine weekly cost reports over a spend history extended back
from the sample export, and six AKS checks where different workloads fail.

The inputs are synthetic, but every number on the page still comes from the
real agents: each point is a full demo-mode run (real tools, real checks,
scripted model), exactly as `--demo --json-output` would produce. The page
labels it as demo data.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import random
import statistics
from importlib.resources import files
from pathlib import Path
from typing import Any

from devops_agents.aks_troubleshoot import AksTroubleshootAgent, FixtureBackend
from devops_agents.aks_troubleshoot import diagnose as dx
from devops_agents.azure_cost import AzureCostAgent, CostExportBackend, analysis
from devops_agents.azure_cost.backends import CostRecord
from devops_agents.core.agent import Agent, run_agent
from devops_agents.core.llm import Settings
from devops_agents.core.mock import DemoClient
from devops_agents.core.report import build_report
from devops_agents.terraform_review import TerraformReviewAgent
from devops_agents.terraform_review.plan import Plan

SAMPLES = Path(str(files("devops_agents") / "samples"))
DEMO_REPO = "demo/landing-zone"
LATEST = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)


def _run(agent: Agent, task: str, when: dt.datetime, context: dict[str, Any]) -> dict[str, Any]:
    settings = Settings.from_env(effort=agent.default_effort, max_turns=15)
    result = run_agent(agent, task, DemoClient(agent, task), settings, log=lambda _m: None)
    return build_report(
        agent,
        result,
        "demo",
        markdown=result.text,
        label="demo",
        context=context,
        generated_at=when,
    )


# --- Terraform: twelve pull requests ------------------------------------------
def _terraform_history() -> list[dict[str, Any]]:
    base = json.loads((SAMPLES / "terraform" / "plan.json").read_text(encoding="utf-8"))
    changes = base["resource_changes"]

    def plan_of(subset: list[dict[str, Any]]) -> dict[str, Any]:
        plan = copy.deepcopy(base)
        plan["resource_changes"] = subset
        return plan

    # Changes that trip a high-severity check on their own.
    risky = {
        j
        for j, c in enumerate(changes)
        if TerraformReviewAgent(Plan.parse(plan_of([c]))).structured()["summary"][
            "findings_by_severity"
        ]["high"]
    }
    reports = []
    for i in range(12):
        rng = random.Random(1000 + i)  # noqa: S311 (repeatable demo data, not security)
        # The story: once the review runs on every pull request, risky changes get
        # fixed before review more often, so later pull requests carry fewer of them.
        keep_risky = 0.85 - 0.075 * i
        picked = [
            c for j, c in enumerate(changes) if rng.random() < (keep_risky if j in risky else 0.55)
        ] or [changes[rng.randrange(len(changes))]]
        agent = TerraformReviewAgent(Plan.parse(plan_of(picked)))
        when = LATEST - dt.timedelta(days=3 * (11 - i), hours=rng.randint(0, 6))
        context = {"repository": DEMO_REPO, "pull_request": 101 + i, "event": "pull_request"}
        reports.append(
            _run(agent, "Review this Terraform plan for the pull request.", when, context)
        )
    return reports


# --- Cost: nine weekly reports -----------------------------------------------
class _MemoryCostBackend:
    def __init__(self, records: list[CostRecord], inventory: list[dict[str, Any]], end: dt.date):
        self._records = records
        self._inventory = inventory
        self._end = end

    def records(self, days: int) -> list[CostRecord]:
        start = self._end - dt.timedelta(days=days - 1)
        return [r for r in self._records if start <= r.date <= self._end]

    def inventory(self) -> list[dict[str, Any]]:
        return self._inventory


def _long_cost_history(sample: list[CostRecord]) -> list[CostRecord]:
    """Extend the 28-day sample back 56 days, a little cheaper the further back.

    The sample's last-week Log Analytics jump is kept only in the newest copy,
    so the history shows it once, as it happened.
    """
    first = min(r.date for r in sample)
    baseline: dict[str, float] = {}
    for rid in {r.resource_id for r in sample if r.service == "Log Analytics"}:
        early = [r.cost for r in sample if r.resource_id == rid and (r.date - first).days < 21]
        baseline[rid] = statistics.median(early) if early else 0.0
    out = []
    for copy_index, scale in ((2, 0.86), (1, 0.93), (0, 1.0)):
        shift = dt.timedelta(days=28 * copy_index)
        for r in sample:
            cost = r.cost
            if copy_index and r.resource_id in baseline:
                cost = min(cost, baseline[r.resource_id])
            out.append(
                CostRecord(
                    r.date - shift,
                    r.resource_id,
                    r.resource_group,
                    r.service,
                    round(cost * scale, 4),
                    r.currency,
                )
            )
    return out


def _cost_history() -> list[dict[str, Any]]:
    sample_backend = CostExportBackend(
        SAMPLES / "cost" / "cost-export.csv", SAMPLES / "cost" / "inventory.json"
    )
    sample = sample_backend.records(10_000)
    inventory = sample_backend.inventory()
    records = _long_cost_history(sample)
    idle_ids = [i["resource_id"].lower() for i in analysis.idle_resources(sample, inventory)]
    end = max(r.date for r in records)
    reports = []
    for weeks_back in range(8, -1, -1):
        # Idle resources pile up over time: older reports see fewer of them.
        visible = max(1, round(len(idle_ids) * (9 - weeks_back) / 9))
        hidden = set(idle_ids[visible:])
        inv = [item for item in inventory if item["id"].lower() not in hidden]
        report_end = end - dt.timedelta(days=7 * weeks_back)
        agent = AzureCostAgent(_MemoryCostBackend(records, inv, report_end))
        when = dt.datetime.combine(report_end + dt.timedelta(days=1), dt.time(7, 0), dt.UTC)
        reports.append(_run(agent, "Write this week's Azure cost report.", when, {}))
    return reports


# --- AKS: six checks -----------------------------------------------------------
def _healthy(pod: dict[str, Any]) -> dict[str, Any]:
    """The same pod, running and ready."""
    pod = copy.deepcopy(pod)
    containers = pod.get("spec", {}).get("containers", [])
    pod["status"] = {
        "phase": "Running",
        "conditions": [{"type": "Ready", "status": "True"}],
        "containerStatuses": [
            {"name": c.get("name"), "ready": True, "restartCount": 0, "state": {"running": {}}}
            for c in containers
        ],
    }
    spec = pod.setdefault("spec", {})
    if not spec.get("nodeName"):
        spec["nodeName"] = "aks-system-12345678-vmss000000"
    return pod


class _HealWorkloads:
    """Fixture backend where some failing workloads are shown as healthy."""

    def __init__(self, inner: FixtureBackend, heal: set[str]):
        self.inner = inner
        self.heal = heal

    def get(self, kind: str, namespace: str | None, name: str | None = None) -> dict[str, Any]:
        data = self.inner.get(kind, namespace, name)
        if kind != "pods":
            return data
        if name is not None:
            return _healthy(data) if dx.owner_name(data) in self.heal else data
        return {
            "items": [_healthy(p) if dx.owner_name(p) in self.heal else p for p in data["items"]]
        }

    def logs(self, *args: Any) -> str:
        return self.inner.logs(*args)


def _aks_history() -> list[dict[str, Any]]:
    fixtures = FixtureBackend(SAMPLES / "aks")
    failing = sorted(
        {
            dx.owner_name(p)
            for p in fixtures.get("pods", "payments")["items"]
            if not dx.is_healthy(dx.pod_summary(p))
        }
    )
    plans = [
        set(failing[:1]),
        set(),
        set(failing[:2]),
        set(failing[1:3]),
        set(failing[:3]),
        set(failing),
    ]
    reports = []
    for i, shown in enumerate(plans):
        backend = _HealWorkloads(fixtures, set(failing) - shown)
        agent = AksTroubleshootAgent(backend, namespace="payments")
        when = LATEST - dt.timedelta(days=2 * (len(plans) - 1 - i), hours=1)
        task = "Namespace: payments\nQuestion: Is anything in the payments namespace failing?"
        reports.append(_run(agent, task, when, {}))
    return reports


def demo_history() -> list[dict[str, Any]]:
    return _terraform_history() + _cost_history() + _aks_history()
