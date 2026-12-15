# azure-devops-ai-agents

[![CI](https://github.com/skmanish519-code/azure-devops-ai-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/skmanish519-code/azure-devops-ai-agents/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12%20|%203.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)

Three read-only AI agents for Azure platform teams, built on the Claude API with tool use:

| Agent | Question it answers | Reads |
|---|---|---|
| **Terraform plan reviewer** | "Is this plan safe to apply, and what will it cost?" | `terraform show -json` output |
| **AKS troubleshooter** | "Why is this workload failing?" | `kubectl get` / `kubectl logs` (allowlisted) |
| **Azure cost reporter** | "What did we spend this week, and what can we switch off?" | Cost Management + Resource Graph |

Every agent **suggests and never changes anything**. Each one ships with sample data and a
demo mode, so you can try all three in a minute with no Azure subscription and no API key.
Every run can also write a JSON result, and a [results dashboard](#results-dashboard) charts
them over time: **[live demo dashboard](https://skmanish519-code.github.io/azure-devops-ai-agents/)**.

[![Results dashboard with demo data](docs/images/dashboard.png)](https://skmanish519-code.github.io/azure-devops-ai-agents/)

## Try it (no key, no cloud)

```bash
git clone https://github.com/skmanish519-code/azure-devops-ai-agents
cd azure-devops-ai-agents
python -m pip install .

devops-agents terraform-review --demo
devops-agents aks-troubleshoot --demo
devops-agents cost-report --demo
```

Demo mode runs the real tools and checks against bundled sample data (a fictional payments
landing zone) and swaps Claude for a small scripted model, so the output is deterministic.
Full demo outputs: [Terraform review](docs/examples/terraform-review.md) ·
[AKS troubleshooting](docs/examples/aks-troubleshoot.md) · [Cost report](docs/examples/cost-report.md).

<details>
<summary>Terraform review (demo output, trimmed)</summary>

```text
🛑 Block: 4 high-severity issue(s) must be fixed first.
8 to create, 2 to update, 1 to replace and 1 to delete.

🔴 High  azurerm_network_security_rule.allow_ssh      Port 22 open to the internet
🔴 High  azurerm_role_assignment.pipeline_owner       Owner at subscription scope
🔴 High  module.data.azurerm_mssql_database.ledger    Stateful resource will be replaced (collation)
🔴 High  module.data.azurerm_storage_account.reports  min_tls_version = TLS1_0
🟠 Medium ... 7 more, 🟡 Low ... 3 more

Cost: about +$1,579.15/month from list prices.
```
</details>

<details>
<summary>AKS troubleshooting (demo output, trimmed)</summary>

```text
4 workload(s) in payments are failing, each for a different reason:

payments-api      OOMKilled (exit 137), limit 256Mi, working set 252 MiB at the kill
ledger-worker     ImagePullBackOff: tag 2.4.1 not found in the registry
report-generator  Pending: requests 6 CPU, largest node has 3860m allocatable
fraud-scorer      Readiness probe hits :8080, app listens on :8081
```
</details>

<details>
<summary>Cost report (demo output, trimmed)</summary>

```text
Spend was $798.00 this week, up 11.6% on last week.
About $444/month of low-risk savings, plus about $207/month from reservations.

Log Analytics: $128.80 → $212.22 (+64.8%)
vm-jumpbox-dev       stopped but not deallocated     $138.20/month
disk-sqlvm-data-01   unattached 1024 GB disk         $132.80/month
asp-reporting-dev    App Service plan with no apps   $120.90/month
8 resources (22.8% of spend) are missing required tags.
```
</details>

## Results dashboard

Each agent can write a structured JSON result next to its Markdown report. The numbers in it
come from the deterministic checks and calculations, never from the model's wording, so the
same input always gives the same JSON and a chart never shows something a model made up.

```bash
# Markdown stays the default; add a JSON file alongside it ...
devops-agents terraform-review --plan plan.json --json-output results/review.json --label prod
devops-agents cost-report --export cost.csv --inventory inventory.json --json-output results/cost.json
devops-agents aks-troubleshoot -n payments --json-output results/aks.json

# ... or print JSON instead of Markdown
devops-agents cost-report --demo --format json

# Build the static dashboard from any number of results (folders are searched for *.json)
devops-agents dashboard results/ --out site
```

The dashboard is a plain static page (HTML, CSS and a small script, no libraries, no network
calls), so it opens straight from disk or publishes to GitHub Pages. It shows:

- **Terraform:** findings per pull request by severity, the checks that fire most, and the
  latest verdicts with their cost change.
- **Cost:** weekly spend, daily spend by service, and the idle-resource savings found each week.
- **AKS:** failing workloads per check, with the likely cause and fix for the latest one.

`devops-agents dashboard --demo` adds a generated history: twelve pull requests, nine weekly
cost reports and six AKS checks, built from the bundled samples and run through the real agents
in demo mode. That is what the [live demo](https://skmanish519-code.github.io/azure-devops-ai-agents/)
shows, rebuilt by [`pages.yml`](.github/workflows/pages.yml) on every push to `main`.

**In a pipeline:** the Terraform action takes `json-output: results/review.json`; upload the
files as artifacts, or commit them to a results branch, and run `devops-agents dashboard` over
them on a schedule.

**Prometheus and Grafana:** the build also writes `data/metrics.prom` with the latest numbers
(findings by severity, weekly spend, run-rate, idle and reservation savings, failing AKS
workloads). Push it to a Pushgateway from CI and import
[`grafana/devops-agents-dashboard.json`](grafana/devops-agents-dashboard.json):

```bash
curl --data-binary @site/data/metrics.prom http://pushgateway:9091/metrics/job/devops-agents
```

<details>
<summary>JSON result shape</summary>

```json
{
  "schema": "azure-devops-ai-agents/report/v1",
  "agent": "terraform-review",
  "label": "prod",
  "generated_at": "2026-12-14T09:00:00Z",
  "run": { "mode": "model", "model": "claude-opus-5-5", "turns": 4, "tool_calls": 7 },
  "context": { "repository": "org/infra", "pull_request": 42, "commit": "…", "run_url": "…" },
  "summary": {
    "verdict": "block",
    "findings": 14,
    "findings_by_severity": { "high": 4, "medium": 7, "low": 3 },
    "changes": { "create": 8, "update": 2, "replace": 1, "delete": 1 },
    "cost_delta_monthly_usd": 1579.15
  },
  "details": { "findings": ["…"], "findings_by_rule": {}, "cost": {} },
  "report_markdown": "### Terraform plan review …"
}
```

`mode` is `model` (Claude wrote the report), `rules` (demo model on your own input) or `demo`
(sample data). `context` is filled in automatically inside GitHub Actions. The cost result
adds daily spend by service, idle resources, reservation candidates and tagging gaps; the AKS
result adds each failing workload with its diagnosis, plus pod and node health.

</details>

## Why I built this

Most "AI for DevOps" demos either chat about infrastructure or hand a model write access to
it. Platform teams need neither. They need the boring checks done every time, and a clear
explanation of what matters in this change, this incident or this bill. These agents put the
deterministic rules first (security checks, price tables, kubectl evidence) and use Claude for
what rules are bad at: deciding what matters most, connecting evidence across sources and
explaining it in plain language, with commands an engineer can run to verify.

## How it works

```mermaid
flowchart LR
    subgraph Inputs["Read-only inputs"]
        P["terraform show -json"]
        K["kubectl get / logs<br/>(allowlist)"]
        C["Cost Management API<br/>Resource Graph"]
    end

    subgraph Agents["Agents (this repo)"]
        T["Terraform reviewer<br/>18 rules + cost estimate"]
        A["AKS troubleshooter<br/>pod / event / log diagnosis"]
        R["Cost reporter<br/>trend, idle resources, reservations, tags"]
    end

    subgraph Core["Shared core"]
        L["Tool-use loop"]
        S["Redaction and<br/>prompt-injection guard"]
    end

    P --> T
    K --> A
    C --> R
    T & A & R --> L
    L <--> M(("Claude API"))
    L --> S
    T & A & R --> O["Markdown report<br/>CLI, job summary, PR comment"]
    T & A & R --> J["JSON result"]
    J --> D["Static dashboard<br/>GitHub Pages"]
    J --> G["metrics.prom<br/>Prometheus / Grafana"]
```

Each agent is a small class: a system prompt, a handful of typed tools (strict JSON schemas)
and the functions behind them. The shared loop in `src/devops_agents/core/agent.py` sends the
task, runs whichever tools Claude asks for, returns the results and repeats until Claude writes
the report. The model is `claude-opus-5-5` with adaptive thinking by default; change it with
`--model`, `--effort` or the `DEVOPS_AGENTS_MODEL` / `DEVOPS_AGENTS_EFFORT` variables.

```text
src/devops_agents/
├── core/              agent loop, tool schema helpers, redaction, demo client, JSON results
├── terraform_review/  plan parser, security checks, cost estimate, agent
├── aks_troubleshoot/  kubectl backend (allowlist), diagnosis rules, agent
├── azure_cost/        CSV / REST backends, cost analysis, agent
├── dashboard/         static results page, demo history, Prometheus metrics
├── samples/           fictional plan, cluster state and cost export used by --demo
└── cli.py             devops-agents command
actions/terraform-review/   reusable GitHub Action
examples/workflows/         how to wire each agent into a pipeline
grafana/                    Grafana dashboard for the Prometheus metrics
```

## Safety by design

- **Read-only.** No tool can change anything. The Terraform reviewer reads a plan file and
  never runs Terraform. The AKS backend only builds `kubectl get` and `kubectl logs` commands for
  five resource kinds, validates every name and never uses a shell. The cost backend only calls
  the Cost Management Query and Resource Graph read endpoints.
- **Secrets stay out of the prompt.** Sensitive plan values are masked from Terraform's own
  sensitivity markers, and passwords, keys, tokens and connection strings are redacted from
  everything a tool returns (the sample `payments-api` log contains a fake password to prove it).
- **Data is data.** Text inside plans, tags, events and logs is treated as data. Instruction-like
  text (the sample storage account carries one in a tag) is flagged as a finding, not obeyed.
- **The gate is deterministic.** `--fail-on high` fails a pipeline on the rule-based findings
  only, so a model's wording can never block or unblock a merge.
- **Least privilege in CI.** Azure access uses OIDC / `DefaultAzureCredential` with reader roles,
  and the Claude key comes from a secret or environment variable. Nothing is stored in the repo.

## Run it for real

1. Get Claude API access: `ant auth login` on your own machine, or set `ANTHROPIC_API_KEY`
   (in CI, store it as a repository secret).
2. Pick an agent:

```bash
# Terraform: review any plan
terraform plan -out=tfplan && terraform show -json tfplan > plan.json
devops-agents terraform-review --plan plan.json --fail-on high -o review.md

# AKS: uses your current kubeconfig context (read-only RBAC is enough)
devops-agents aks-troubleshoot "Why is checkout-api restarting?" -n shop --context my-cluster

# Cost: live from Azure (pip install ".[azure]", then az login or OIDC) ...
devops-agents cost-report --subscription <subscription-id>
# ... or from a Cost Management CSV export, no Azure access needed
devops-agents cost-report --export costs.csv --inventory inventory.json
```

Suggested roles: `Azure Kubernetes Service Cluster User Role` + `Azure Kubernetes Service RBAC
Reader` for AKS, and `Cost Management Reader` + `Reader` for cost reports.

## GitHub Action: review every Terraform pull request

```yaml
permissions:
  contents: read
  id-token: write
  pull-requests: write

# inside your plan job, after `terraform plan -out=tfplan`
- run: terraform show -json tfplan > plan.json
- uses: skmanish519-code/azure-devops-ai-agents/actions/terraform-review@V1
  with:
    plan-json: plan.json
    anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
    title: Terraform review (prod)
    fail-on: high
```

The action writes the review to the job summary and keeps **one** comment per `title` on the
pull request up to date, so a dev/prod matrix gets two comments that refresh on each push.
Without a key, set `demo: "true"` (or `demo: ${{ secrets.ANTHROPIC_API_KEY == '' }}`) and the
action still runs every rule-based check on your plan, with a scripted summary instead of
Claude. This repo's own CI runs the action that way on every push.

Full examples in [`examples/workflows`](examples/workflows):
[Terraform PR review on an AKS landing zone](examples/workflows/terraform-pr-review.yml) ·
[AKS troubleshooting on demand](examples/workflows/aks-troubleshoot.yml) ·
[weekly cost report](examples/workflows/weekly-cost-report.yml).

## Development

```bash
python -m pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest --cov=devops_agents
```

Tests cover the plan parser and every rule, the kubectl allowlist, the diagnosis rules, the
cost analysis, redaction, the agent loop (with a fake client), the CLI, the JSON results and
the dashboard build. They never call Claude or Azure. CI runs them on Python 3.11 to 3.13, then
runs all three demos and the action, and opens the demo dashboard in Chrome to check it renders
without script errors.

## Limits

- Cost figures are list-price estimates for common SKUs, not your negotiated rates.
- The Terraform rules cover the `azurerm` resources most landing zones use; unknown types are
  still listed in the review, just without rule checks.
- All names, IDs and numbers in `samples/` are fictional.

## License

MIT
