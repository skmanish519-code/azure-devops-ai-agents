"""Terraform review agent: reads a plan and writes a PR review comment."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from devops_agents.core.agent import Agent
from devops_agents.core.tools import Tool, no_args_schema, object_schema
from devops_agents.terraform_review import cost
from devops_agents.terraform_review.checks import DEFAULT_REQUIRED_TAGS, run_checks
from devops_agents.terraform_review.plan import Plan

COMMENT_MARKER = "<!-- devops-agents:terraform-review -->"

SYSTEM_PROMPT = """
You are a senior Azure platform engineer reviewing a Terraform plan on a pull
request. Your reader is the engineer who opened the PR and the reviewer who
must approve it. They want to know, in under two minutes, whether this plan is
safe to apply and what to fix first.

Work like this:
1. Call get_plan_summary, run_security_checks and estimate_cost_delta.
2. Look closer with list_resource_changes and get_resource_change where a
   finding or a large change needs context (for example, why a resource is
   replaced). Do not dump every resource.
3. Write the review in GitHub Markdown, at most about 400 words:
   - First line: a verdict, one of "🛑 Block", "⚠️ Needs changes" or
     "✅ Looks safe", with one sentence on why.
   - "What changes": one or two sentences.
   - "Risks": a table (Severity | Resource | Issue | Suggested fix), highest
     severity first. Merge duplicates. Use the check results as evidence, and
     add your own judgement where the plan shows something the checks missed.
   - "Cost": the monthly delta and the biggest lines, noting it is an estimate.
   - "Before you apply": at most three concrete steps.
Be direct and specific. Name resources by their Terraform address.
"""


class TerraformReviewAgent(Agent):
    name = "terraform-review"
    title = "Terraform plan review"
    default_effort = "high"
    system_prompt = SYSTEM_PROMPT

    def __init__(self, plan: Plan, required_tags: tuple[str, ...] = DEFAULT_REQUIRED_TAGS):
        self.plan = plan
        self.required_tags = required_tags

    @classmethod
    def from_file(cls, path: str | Path, **kwargs: Any) -> TerraformReviewAgent:
        return cls(Plan.load(path), **kwargs)

    # --- tools ---------------------------------------------------------
    def tools(self) -> list[Tool]:
        return [
            Tool(
                "get_plan_summary",
                "Change counts by action, and which resource types change.",
                no_args_schema(),
                lambda: self.plan.summary(),
            ),
            Tool(
                "list_resource_changes",
                "List changed resources for one action (or 'all'): address, type, action and "
                "the names of attributes that change.",
                object_schema(
                    {
                        "action": {
                            "type": "string",
                            "enum": ["all", "create", "update", "replace", "delete"],
                        }
                    }
                ),
                self._list_changes,
            ),
            Tool(
                "get_resource_change",
                "Before and after attributes of one resource by Terraform address. Sensitive "
                "values are masked.",
                object_schema({"address": {"type": "string"}}),
                self._get_change,
            ),
            Tool(
                "run_security_checks",
                "Run deterministic checks (network exposure, TLS, RBAC, purge protection, "
                "destructive changes to stateful resources, privileged roles, required tags).",
                no_args_schema(),
                lambda: [f.as_dict() for f in run_checks(self.plan, self.required_tags)],
            ),
            Tool(
                "estimate_cost_delta",
                "Approximate monthly cost change in USD from list prices.",
                no_args_schema(),
                lambda: cost.estimate(self.plan),
            ),
        ]

    def _list_changes(self, action: str) -> list[dict[str, Any]]:
        return [
            {
                "address": c.address,
                "type": c.type,
                "action": c.action,
                "changed_attributes": c.changed_attributes() if c.action == "update" else [],
            }
            for c in self.plan.by_action(action)
        ]

    def _get_change(self, address: str) -> dict[str, Any]:
        c = self.plan.get(address)
        return {
            "address": c.address,
            "type": c.type,
            "action": c.action,
            "replace_paths": c.replace_paths,
            "changed_attributes": c.changed_attributes(),
            "before": c.safe_before,
            "after": c.safe_after,
        }

    # --- demo ----------------------------------------------------------
    def demo_step(self, task: str, results: dict[str, list[Any]]) -> list[tuple[str, dict]]:
        if not results:
            return [
                ("get_plan_summary", {}),
                ("run_security_checks", {}),
                ("estimate_cost_delta", {}),
            ]
        if "get_resource_change" not in results:
            replaced = [c.address for c in self.plan.by_action("replace")]
            return [("get_resource_change", {"address": a}) for a in replaced[:2]]
        return []

    def offline_report(self, task: str, results: dict[str, list[Any]]) -> str:
        summary = results["get_plan_summary"][0]
        findings = results["run_security_checks"][0]
        costs = results["estimate_cost_delta"][0]
        counts = summary["counts"]
        high = [f for f in findings if f["severity"] == "HIGH"]
        medium = [f for f in findings if f["severity"] == "MEDIUM"]

        if high:
            verdict = f"🛑 **Block**: {len(high)} high-severity issue(s) must be fixed first."
        elif medium:
            verdict = f"⚠️ **Needs changes**: {len(medium)} medium-severity issue(s)."
        else:
            verdict = "✅ **Looks safe**: no high or medium issues found."

        lines = [f"### {self.title}", "", verdict, "", "**What changes**", ""]
        lines.append(
            f"{counts['create']} to create, {counts['update']} to update, "
            f"{counts['replace']} to replace and {counts['delete']} to delete "
            f"(Terraform {summary['terraform_version']})."
        )
        if findings:
            lines += [
                "",
                "**Risks**",
                "",
                "| Severity | Resource | Issue | Suggested fix |",
                "|---|---|---|---|",
            ]
            icon = {"HIGH": "🔴 High", "MEDIUM": "🟠 Medium", "LOW": "🟡 Low"}
            for f in findings:
                issue = f"{f['title']}. {f['detail']}".replace("|", "\\|")
                lines.append(
                    f"| {icon[f['severity']]} | `{f['address']}` | {issue} | "
                    f"{f['fix'].replace('|', chr(92) + '|')} |"
                )
        total = costs["total_delta_monthly_usd"]
        sign = "+" if total >= 0 else "-"
        lines += [
            "",
            "**Cost** (estimate)",
            "",
            f"About **{sign}${abs(total):,.2f}/month** from list prices.",
        ]
        for line in costs["lines"][:4]:
            d = line["delta_monthly_usd"]
            lines.append(
                f"- `{line['address']}` ({line['action']}): {'+' if d >= 0 else '-'}${abs(d):,.2f}"
            )
        if costs["usage_based_not_estimated"]:
            lines.append(
                f"- Usage-based, not estimated: {len(costs['usage_based_not_estimated'])} "
                "resource(s)."
            )
        steps = []
        if any(f["rule"] == "TF001" for f in findings):
            steps.append("Take or confirm a restorable backup before any replace of a data store.")
        if any(f["rule"].startswith(("NET", "AKS003")) for f in findings):
            steps.append("Close internet-facing access; use Bastion or private endpoints.")
        if any(f["rule"] == "IAM001" for f in findings):
            steps.append("Scope the pipeline identity down to the resource groups it deploys.")
        if steps:
            lines += ["", "**Before you apply**", ""]
            lines += [f"{i}. {s}" for i, s in enumerate(steps[:3], 1)]
        return "\n".join(lines)
