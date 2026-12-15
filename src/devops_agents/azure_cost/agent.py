"""Azure cost agent: a weekly look at spend, waste and savings."""

from __future__ import annotations

from typing import Any

from devops_agents.azure_cost import analysis
from devops_agents.azure_cost.backends import CostBackend
from devops_agents.core.agent import Agent
from devops_agents.core.tools import Tool, no_args_schema, object_schema

SYSTEM_PROMPT = """
You are a FinOps engineer for an Azure platform team. Each week you write a
short cost report for the team lead, who wants to know: are we spending
more, why, and what can we save without risk?

Work like this:
1. Call get_cost_summary, get_cost_trend, find_idle_resources,
   find_reservation_candidates and check_tagging. Use get_top_resources when
   you need resource-level detail behind a trend.
2. Write the report in Markdown, at most about 400 words:
   - First line: weekly spend, the change from last week, and the total
     monthly saving you found.
   - "What changed": the one to three biggest movers and the likely reason.
     Say plainly when the data shows the change but not its cause.
   - "Savings": a table (Action | Resource | Est. saving/month | Risk), the
     safest and largest first. Only actions backed by tool output.
   - "Tagging": one line on spend you cannot attribute to an owner.
   - "Next steps": at most three, each with a command or portal path.
Estimates come from recent run-rates; label them as estimates. You only read
data: every action is a suggestion for a person to approve.
"""


class AzureCostAgent(Agent):
    name = "azure-cost"
    title = "Weekly Azure cost report"
    default_effort = "medium"
    system_prompt = SYSTEM_PROMPT

    def __init__(
        self,
        backend: CostBackend,
        days: int = 28,
        required_tags: tuple[str, ...] = analysis.DEFAULT_REQUIRED_TAGS,
    ):
        self.backend = backend
        self.days = days
        self.required_tags = required_tags
        self._records = None
        self._inventory = None

    @property
    def records(self):
        if self._records is None:
            self._records = self.backend.records(self.days)
        return self._records

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = self.backend.inventory()
        return self._inventory

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "get_cost_summary",
                "Total, daily average, monthly run-rate, and cost by service and resource group.",
                no_args_schema(),
                lambda: analysis.summary(self.records),
            ),
            Tool(
                "get_cost_trend",
                "This week against last week, by service.",
                no_args_schema(),
                lambda: analysis.trend(self.records),
            ),
            Tool(
                "get_top_resources",
                "The most expensive resources with their monthly run-rate.",
                object_schema({"limit": {"type": "integer"}}),
                lambda limit: analysis.top_resources(self.records, limit),
            ),
            Tool(
                "find_idle_resources",
                "Unattached disks, old snapshots, unused public IPs, stopped-but-allocated VMs "
                "and empty App Service plans, with estimated monthly savings.",
                no_args_schema(),
                lambda: analysis.idle_resources(self.records, self.inventory),
            ),
            Tool(
                "find_reservation_candidates",
                "VMs and scale sets with steady 24x7 cost that suit a reservation or savings plan.",
                no_args_schema(),
                lambda: analysis.reservation_candidates(self.records, self.inventory),
            ),
            Tool(
                "check_tagging",
                "Resources missing required tags and their share of spend.",
                no_args_schema(),
                lambda: analysis.tagging(self.records, self.inventory, self.required_tags),
            ),
        ]

    # --- demo ----------------------------------------------------------
    def demo_step(self, task: str, results: dict[str, list[Any]]) -> list[tuple[str, dict]]:
        if results:
            return []
        return [
            ("get_cost_summary", {}),
            ("get_cost_trend", {}),
            ("find_idle_resources", {}),
            ("find_reservation_candidates", {}),
            ("check_tagging", {}),
            ("get_top_resources", {"limit": 5}),
        ]

    def offline_report(self, task: str, results: dict[str, list[Any]]) -> str:
        s = results["get_cost_summary"][0]
        t = results["get_cost_trend"][0]
        idle = results["find_idle_resources"][0]
        reserve = results["find_reservation_candidates"][0]
        tags = results["check_tagging"][0]
        cur = "$" if s.get("currency", "USD") == "USD" else s.get("currency", "") + " "
        idle_total = sum(i["monthly_saving_estimate"] for i in idle)
        reserve_total = sum(r["monthly_run_rate"] for r in reserve) * 0.3
        pct = t["change_pct"]
        direction = "up" if (pct or 0) >= 0 else "down"
        lines = [
            f"### {self.title}",
            "",
            f"**Spend was {cur}{t['this_week_total']:,.2f} this week, {direction} "
            f"{abs(pct or 0):.1f}% on last week. I found about {cur}{idle_total:,.0f}/month of "
            f"low-risk savings, plus about {cur}{reserve_total:,.0f}/month from reservations.**",
            "",
            f"Period: {s['period']}. Monthly run-rate: {cur}{s['monthly_run_rate']:,.2f}.",
            "",
            "**What changed**",
            "",
        ]
        for row in [r for r in t["by_service"] if abs(r["change"]) >= 1][:3]:
            pct_text = f" ({row['change_pct']:+.1f}%)" if row["change_pct"] is not None else ""
            lines.append(
                f"- {row['service']}: {cur}{row['last_week']:,.2f} → "
                f"{cur}{row['this_week']:,.2f}{pct_text}. The data shows the jump, "
                "not its cause; check ingestion by table and recent diagnostic settings."
                if row["service"] == "Log Analytics"
                else f"- {row['service']}: {cur}{row['last_week']:,.2f} → "
                f"{cur}{row['this_week']:,.2f}{pct_text}."
            )
        lines += [
            "",
            "**Savings** (estimates from the last 7 days' run-rate)",
            "",
            "| Action | Resource | Est. saving/month | Risk |",
            "|---|---|---|---|",
        ]
        for i in idle:
            lines.append(
                f"| {i['suggested_action']} | `{i['resource']}`: {i['issue']} | "
                f"{cur}{i['monthly_saving_estimate']:,.2f} | {i['risk']} |"
            )
        for r in reserve:
            lines.append(
                f"| 1-year reservation or savings plan | `{r['resource']}` "
                f"({r['days_running']} days steady) | ~{cur}{r['monthly_run_rate'] * 0.3:,.2f} "
                "| commitment |"
            )
        lines += [
            "",
            "**Tagging**",
            "",
            f"{tags['resources_missing_tags']} resources ({tags['share_of_spend_pct']}% of "
            f"spend) are missing one of: {', '.join(tags['required_tags'])}.",
        ]
        lines += [
            "",
            "**Next steps**",
            "",
            "1. Approve the low-risk clean-up above; for disks, snapshot first: "
            "`az snapshot create --source <disk-id> ...`.",
            "2. Deallocate stopped VMs: `az vm deallocate -g <rg> -n <vm>`.",
            "3. Review Azure Advisor > Cost for the reservation sizing.",
        ]
        return "\n".join(lines)
