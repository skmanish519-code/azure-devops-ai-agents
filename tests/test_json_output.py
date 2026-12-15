import json

import pytest

from devops_agents.cli import main
from devops_agents.core import report as report_json


def _run_json(capsys, *args):
    assert main([*args, "--demo", "-q", "--format", "json"]) == 0
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    "command,agent",
    [
        ("terraform-review", "terraform-review"),
        ("aks-troubleshoot", "aks-troubleshoot"),
        ("cost-report", "azure-cost"),
    ],
)
def test_format_json_envelope(command, agent, capsys):
    data = _run_json(capsys, command)
    assert data["schema"] == report_json.SCHEMA
    assert data["agent"] == agent
    assert data["run"]["mode"] == "demo"
    assert data["run"]["model"] is None
    assert data["run"]["tool_calls"] > 0
    assert data["generated_at"].endswith("Z")
    assert "nothing was changed" in data["report_markdown"]
    assert data["summary"] and data["details"]


def test_markdown_stays_the_default(capsys, tmp_path):
    out = tmp_path / "review.json"
    assert main(["terraform-review", "--demo", "-q", "--json-output", str(out)]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("### Terraform plan review")
    data = report_json.load(out)
    assert data["summary"]["verdict"] == "block"


def test_output_file_follows_format(capsys, tmp_path):
    out = tmp_path / "report.json"
    assert main(["cost-report", "--demo", "-q", "--format", "json", "-o", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["agent"] == "azure-cost"


def test_label_is_stored(capsys):
    data = _run_json(capsys, "terraform-review", "--label", "prod")
    assert data["label"] == "prod"


def test_own_plan_is_rules_mode(capsys, samples):
    plan = samples / "terraform" / "plan.json"
    data = _run_json(capsys, "terraform-review", "--plan", str(plan))
    assert data["run"]["mode"] == "rules"


def test_terraform_summary_matches_checks(capsys):
    data = _run_json(capsys, "terraform-review")
    s, d = data["summary"], data["details"]
    assert s["findings"] == len(d["findings"]) == sum(s["findings_by_severity"].values())
    assert s["findings_by_severity"]["high"] >= 1
    assert sum(d["findings_by_rule"].values()) == s["findings"]
    assert s["cost_delta_monthly_usd"] == d["cost"]["total_delta_monthly_usd"]
    assert "no-op" not in s["changes"]


def test_cost_summary_matches_details(capsys):
    data = _run_json(capsys, "cost-report")
    s, d = data["summary"], data["details"]
    assert s["currency"] == "USD"
    assert len(d["daily"]) == 28
    assert sum(day["total"] for day in d["daily"]) == pytest.approx(s["total"], abs=0.5)
    assert s["idle_resources"] == len(d["idle_resources"])
    assert s["idle_savings_monthly"] == pytest.approx(
        sum(i["monthly_saving_estimate"] for i in d["idle_resources"]), abs=0.01
    )
    assert s["week_change_pct"] > 0  # the sample has a Log Analytics jump


def test_aks_summary(capsys):
    data = _run_json(capsys, "aks-troubleshoot")
    s, d = data["summary"], data["details"]
    assert s["namespace"] == "payments"
    assert s["pods"] == s["healthy_pods"] + s["unhealthy_pods"]
    assert s["failing_workloads"] == len(d["workloads"]) >= 3
    issues = " ".join(f["issue"] for w in d["workloads"] for f in w["findings"])
    assert "memory" in issues.lower()


def test_json_is_deterministic(capsys):
    a = _run_json(capsys, "cost-report")
    b = _run_json(capsys, "cost-report")
    assert a["summary"] == b["summary"] and a["details"] == b["details"]


def test_ci_context(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 42}}), encoding="utf-8")
    env = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": "octo/infra",
        "GITHUB_RUN_ID": "7",
        "GITHUB_SHA": "abc123",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
    }
    ctx = report_json.ci_context(env)
    assert ctx["pull_request"] == 42
    assert ctx["repository"] == "octo/infra"
    assert ctx["run_url"] == "https://github.com/octo/infra/actions/runs/7"
    assert report_json.ci_context({}) == {}


def test_load_rejects_other_json(tmp_path):
    other = tmp_path / "other.json"
    other.write_text('{"hello": 1}', encoding="utf-8")
    with pytest.raises(ValueError):
        report_json.load(other)
