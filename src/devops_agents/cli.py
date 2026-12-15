"""Command-line entry point: `devops-agents <agent> ...`."""

from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files
from pathlib import Path

from devops_agents import __version__
from devops_agents.core import report as report_json
from devops_agents.core.agent import Agent, AgentError, run_agent
from devops_agents.core.llm import EFFORT_LEVELS, Settings, make_client
from devops_agents.core.mock import DemoClient

SAMPLES = files("devops_agents") / "samples"
DEFAULT_AKS_QUESTION = "Several workloads in the payments namespace are not healthy. What is wrong?"
DEFAULT_COST_TASK = "Write this week's Azure cost report."
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--demo",
        action="store_true",
        help="run on bundled sample data with a scripted model (no API key, no cloud)",
    )
    p.add_argument("--model", help="Claude model id (default: claude-opus-5-5)")
    p.add_argument("--effort", choices=EFFORT_LEVELS, help="reasoning effort")
    p.add_argument("--max-turns", type=int, default=15)
    p.add_argument("--output", "-o", type=Path, help="also write the report to this file")
    p.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="what to print and write with --output (default: markdown)",
    )
    p.add_argument(
        "--json-output",
        type=Path,
        help="also write the structured JSON result to this file (for the dashboard)",
    )
    p.add_argument("--label", help="free-text tag stored in the JSON, for example dev or prod")
    p.add_argument("--quiet", "-q", action="store_true", help="do not print tool calls")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="devops-agents",
        description="Read-only AI agents for Azure platform teams.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    tf = sub.add_parser("terraform-review", help="review a Terraform plan (JSON)")
    tf.add_argument("--plan", type=Path, help="output of `terraform show -json tfplan`")
    tf.add_argument("--required-tags", default="environment,owner,cost_center")
    tf.add_argument(
        "--fail-on",
        choices=["none", "high", "medium", "low"],
        default="none",
        help="exit 2 if the deterministic checks find issues at this severity or above",
    )
    _common(tf)

    aks = sub.add_parser("aks-troubleshoot", help="ask why something in AKS is failing")
    aks.add_argument("question", nargs="?", default=DEFAULT_AKS_QUESTION)
    aks.add_argument("--namespace", "-n", default="payments")
    aks.add_argument("--context", help="kubeconfig context (live mode)")
    aks.add_argument("--fixtures", type=Path, help="folder of saved kubectl JSON instead of live")
    _common(aks)

    cost = sub.add_parser("cost-report", help="weekly Azure cost and savings report")
    cost.add_argument("--subscription", default=os.environ.get("AZURE_SUBSCRIPTION_ID"))
    cost.add_argument("--export", type=Path, help="Cost Management CSV export instead of live")
    cost.add_argument("--inventory", type=Path, help="Resource Graph JSON (with --export)")
    cost.add_argument("--days", type=int, default=28)
    cost.add_argument("--required-tags", default="environment,owner,cost_center")
    _common(cost)

    dash = sub.add_parser(
        "dashboard",
        help="build the static results dashboard from JSON reports",
        description="Collect JSON reports (from --json-output) into a static site you can "
        "open locally or publish with GitHub Pages.",
    )
    dash.add_argument(
        "reports",
        nargs="*",
        type=Path,
        help="JSON report files, or folders to search for them",
    )
    dash.add_argument("--out", type=Path, default=Path("dashboard-site"), help="output folder")
    dash.add_argument(
        "--demo",
        action="store_true",
        help="add a generated demo history built from the bundled samples",
    )
    dash.add_argument("--title", default="Azure DevOps AI agents", help="page heading")
    return parser


def _tags(value: str) -> tuple[str, ...]:
    return tuple(t.strip() for t in value.split(",") if t.strip())


def make_agent(args: argparse.Namespace) -> tuple[Agent, str]:
    if args.command == "terraform-review":
        from devops_agents.terraform_review import TerraformReviewAgent

        plan = args.plan or (SAMPLES / "terraform" / "plan.json" if args.demo else None)
        if plan is None:
            raise SystemExit("terraform-review needs --plan (or --demo)")
        agent = TerraformReviewAgent.from_file(str(plan), required_tags=_tags(args.required_tags))
        return agent, "Review this Terraform plan for the pull request."

    if args.command == "aks-troubleshoot":
        from devops_agents.aks_troubleshoot import (
            AksTroubleshootAgent,
            FixtureBackend,
            KubectlBackend,
        )

        if args.fixtures or args.demo:
            backend = FixtureBackend(args.fixtures or Path(str(SAMPLES / "aks")))
        else:
            backend = KubectlBackend(context=args.context)
        agent = AksTroubleshootAgent(backend, namespace=args.namespace)
        return agent, f"Namespace: {args.namespace}\nQuestion: {args.question}"

    from devops_agents.azure_cost import AzureCostAgent, AzureRestBackend, CostExportBackend

    if args.demo:
        backend = CostExportBackend(
            Path(str(SAMPLES / "cost" / "cost-export.csv")),
            Path(str(SAMPLES / "cost" / "inventory.json")),
        )
    elif args.export:
        backend = CostExportBackend(args.export, args.inventory)
    elif args.subscription:
        backend = AzureRestBackend(args.subscription)
    else:
        raise SystemExit("cost-report needs --subscription, --export or --demo")
    agent = AzureCostAgent(backend, days=args.days, required_tags=_tags(args.required_tags))
    return agent, DEFAULT_COST_TASK


def _gate(args: argparse.Namespace, agent: Agent) -> int:
    if args.command != "terraform-review" or args.fail_on == "none":
        return 0
    from devops_agents.terraform_review.checks import run_checks

    limit = SEVERITY_RANK[args.fail_on]
    hits = [
        f
        for f in run_checks(agent.plan, agent.required_tags)
        if SEVERITY_RANK[f.severity.lower()] <= limit
    ]
    if hits:
        print(
            f"fail-on={args.fail_on}: {len(hits)} finding(s) at or above that severity",
            file=sys.stderr,
        )
        return 2
    return 0


def _dashboard(args: argparse.Namespace) -> int:
    from devops_agents.dashboard import build_site, find_reports

    try:
        reports = find_reports(args.reports)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.demo:
        from devops_agents.dashboard.demo import demo_history

        reports = demo_history() + reports
    if not reports:
        print("error: no reports found; pass JSON files or folders, or use --demo", file=sys.stderr)
        return 1
    index = build_site(reports, args.out, title=args.title, demo=args.demo)
    print(f"Dashboard with {len(reports)} report(s) written to {index}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "dashboard":
        return _dashboard(args)
    agent, task = make_agent(args)
    settings = Settings.from_env(
        model=args.model, effort=args.effort or None, max_turns=args.max_turns
    )
    if args.effort is None and "DEVOPS_AGENTS_EFFORT" not in os.environ:
        settings = Settings.from_env(
            model=args.model, effort=agent.default_effort, max_turns=args.max_turns
        )

    log = (lambda _msg: None) if args.quiet else (lambda m: print(m, file=sys.stderr))
    if args.demo:
        client = DemoClient(agent, task)
        log(f"[{agent.name}] demo mode: scripted model, real tools, bundled sample data")
    else:
        client = make_client()
        log(f"[{agent.name}] model {settings.model}, effort {settings.effort}")

    try:
        result = run_agent(agent, task, client, settings, log=log)
    except AgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if type(exc).__module__.startswith("anthropic"):
            print(
                f"error calling the Claude API: {exc}\nSet ANTHROPIC_API_KEY (or run "
                "`ant auth login`), or try --demo.",
                file=sys.stderr,
            )
            return 1
        raise

    own_input = any(getattr(args, a, None) for a in ("plan", "fixtures", "export"))
    if not args.demo:
        mode, origin = "model", f"Written by {result.model}"
    elif own_input:
        mode, origin = "rules", "Rule-based review without a model (no API key)"
    else:
        mode, origin = "demo", "Demo mode: scripted model with real checks on sample data"
    report = (
        f"{result.text}\n\n<sub>{origin} · {len(result.tool_calls)} read-only tool calls · "
        f"azure-devops-ai-agents {__version__} · suggestions only, nothing was changed</sub>\n"
    )
    structured = None
    if args.format == "json" or args.json_output:
        structured = report_json.dumps(
            report_json.build_report(agent, result, mode, markdown=report, label=args.label)
        )
    printed = structured if args.format == "json" else report
    print(printed)
    if args.output:
        args.output.write_text(printed, encoding="utf-8")
    if args.json_output:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(structured, encoding="utf-8")
    log(
        f"[{agent.name}] {result.turns} turns, {len(result.tool_calls)} tool calls"
        + (
            f", {result.input_tokens} in / {result.output_tokens} out tokens"
            if not args.demo
            else ""
        )
    )
    return _gate(args, agent)


if __name__ == "__main__":
    raise SystemExit(main())
