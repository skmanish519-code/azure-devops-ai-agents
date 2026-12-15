"""Prometheus text format for the latest result of each agent.

Push it to a Pushgateway from CI, or drop it where node_exporter's textfile
collector reads, and the Grafana dashboard in grafana/ charts it over time.
"""

from __future__ import annotations

from typing import Any

PREFIX = "devops_agents"


def _escape(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _labels(**labels: Any) -> str:
    parts = [f'{k}="{_escape(v)}"' for k, v in labels.items() if v not in (None, "")]
    return "{" + ",".join(parts) + "}" if parts else ""


def _latest(reports: list[dict[str, Any]], agent: str) -> dict[str, Any] | None:
    mine = [r for r in reports if r.get("agent") == agent]
    return max(mine, key=lambda r: r["generated_at"]) if mine else None


def prometheus_text(reports: list[dict[str, Any]]) -> str:
    out: list[str] = []

    def metric(name: str, help_text: str, samples: list[tuple[dict[str, Any], float]]) -> None:
        if not samples:
            return
        full = f"{PREFIX}_{name}"
        out.append(f"# HELP {full} {help_text}")
        out.append(f"# TYPE {full} gauge")
        for labels, value in samples:
            out.append(f"{full}{_labels(**labels)} {value}")

    tf = _latest(reports, "terraform-review")
    if tf:
        s = tf["summary"]
        base = {"label": tf.get("label"), "repository": tf.get("context", {}).get("repository")}
        metric(
            "terraform_findings",
            "Findings in the latest Terraform plan review, by severity.",
            [({**base, "severity": k}, v) for k, v in s["findings_by_severity"].items()],
        )
        metric(
            "terraform_cost_delta_monthly_usd",
            "Estimated monthly cost change of the latest reviewed plan (USD).",
            [(base, s["cost_delta_monthly_usd"])],
        )
        metric(
            "terraform_blocked",
            "1 when the latest plan review verdict is block.",
            [(base, 1 if s["verdict"] == "block" else 0)],
        )

    aks = _latest(reports, "aks-troubleshoot")
    if aks:
        s = aks["summary"]
        base = {"label": aks.get("label"), "namespace": s["namespace"]}
        metric(
            "aks_unhealthy_pods",
            "Unhealthy pods at the latest AKS check.",
            [(base, s["unhealthy_pods"])],
        )
        metric(
            "aks_failing_workloads",
            "Failing workloads at the latest AKS check.",
            [(base, s["failing_workloads"])],
        )

    cost = _latest(reports, "azure-cost")
    if cost and cost["summary"].get("currency"):
        s = cost["summary"]
        base = {"label": cost.get("label"), "currency": s["currency"]}
        for key, help_text in (
            ("this_week", "Spend in the last 7 days of the latest cost report."),
            ("monthly_run_rate", "Monthly run-rate from the last 7 days."),
            ("idle_savings_monthly", "Estimated monthly saving from idle resources."),
            ("reservation_savings_monthly", "Estimated monthly saving from reservations."),
        ):
            metric(f"cost_{key}", help_text, [(base, s[key])])
        metric(
            "cost_idle_resources",
            "Idle resources found in the latest cost report.",
            [(base, s["idle_resources"])],
        )
        metric(
            "cost_untagged_share_pct",
            "Share of spend on resources missing required tags (percent).",
            [(base, s["untagged_share_pct"])],
        )
    return "\n".join(out) + ("\n" if out else "")
