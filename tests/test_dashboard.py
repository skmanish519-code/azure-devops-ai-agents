import json
from importlib.resources import files

import pytest

from devops_agents.cli import main
from devops_agents.core import report as report_json
from devops_agents.dashboard import build_site, find_reports, site_data
from devops_agents.dashboard.demo import demo_history
from devops_agents.dashboard.metrics import prometheus_text


@pytest.fixture(scope="module")
def history():
    return demo_history()


def test_demo_history_shape(history):
    agents = [r["agent"] for r in history]
    assert agents.count("terraform-review") == 12
    assert agents.count("azure-cost") == 9
    assert agents.count("aks-troubleshoot") == 6
    prs = [r["context"]["pull_request"] for r in history if r["agent"] == "terraform-review"]
    assert prs == list(range(101, 113))
    assert all(r["run"]["mode"] == "demo" and r["label"] == "demo" for r in history)


def test_demo_history_is_deterministic(history):
    again = demo_history()
    assert [r["summary"] for r in again] == [r["summary"] for r in history]


def test_demo_cost_history_grows(history):
    cost = [r["summary"] for r in history if r["agent"] == "azure-cost"]
    assert cost[-1]["idle_resources"] > cost[0]["idle_resources"]
    assert cost[-1]["this_week"] > cost[0]["this_week"]


def test_build_site(tmp_path, history):
    index = build_site(history, tmp_path / "site", demo=True)
    site = index.parent
    for name in ("index.html", "dashboard.css", "dashboard.js", ".nojekyll"):
        assert (site / name).exists()
    data = json.loads((site / "data" / "reports.json").read_text(encoding="utf-8"))
    assert data["demo"] is True
    assert len(data["reports"]["terraform-review"]) == 12
    assert all("report_markdown" not in r for r in data["reports"]["azure-cost"])
    script = (site / "data" / "reports.js").read_text(encoding="utf-8")
    assert script.startswith("window.DASHBOARD_DATA = {")
    assert "</" not in script
    assert "devops_agents_cost_this_week" in (site / "data" / "metrics.prom").read_text()


def test_site_data_sorts_by_time(history):
    data = site_data(list(reversed(history)))
    times = [r["generated_at"] for r in data["reports"]["azure-cost"]]
    assert times == sorted(times)


def test_find_reports_skips_other_json(tmp_path, capsys):
    assert (
        main(["terraform-review", "--demo", "-q", "--json-output", str(tmp_path / "a.json")]) == 0
    )
    (tmp_path / "package.json").write_text('{"name": "x"}', encoding="utf-8")
    found = find_reports([tmp_path])
    assert [r["agent"] for r in found] == ["terraform-review"]
    with pytest.raises(ValueError):
        find_reports([tmp_path / "missing.json"])


def test_dashboard_cli(tmp_path, capsys):
    report = tmp_path / "reports" / "cost.json"
    assert main(["cost-report", "--demo", "-q", "--json-output", str(report)]) == 0
    out = tmp_path / "site"
    assert main(["dashboard", str(report.parent), "--out", str(out)]) == 0
    data = json.loads((out / "data" / "reports.json").read_text(encoding="utf-8"))
    assert data["demo"] is False
    assert len(data["reports"]["azure-cost"]) == 1
    assert main(["dashboard", "--out", str(tmp_path / "empty")]) == 1


def test_prometheus_text(history):
    text = prometheus_text(history)
    assert "# TYPE devops_agents_terraform_findings gauge" in text
    assert 'severity="high"' in text
    assert 'namespace="payments"' in text
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, value = line.rsplit(" ", 1)
            float(value)
            assert name.startswith("devops_agents_")
    assert prometheus_text([]) == ""


def test_metric_labels_are_escaped():
    report = {
        "agent": "aks-troubleshoot",
        "generated_at": "2026-01-01T00:00:00Z",
        "label": 'a"b\nc',
        "summary": {"namespace": "ns", "unhealthy_pods": 1, "failing_workloads": 1},
    }
    assert 'label="a\\"b\\nc"' in prometheus_text([report])


def test_page_never_injects_html():
    js = (files("devops_agents.dashboard") / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js
    html = (files("devops_agents.dashboard") / "static" / "index.html").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in html


def test_grafana_dashboard_is_valid_json(samples):
    path = samples.parents[2] / "grafana" / "devops-agents-dashboard.json"
    if not path.exists():  # installed without the repo checkout
        pytest.skip("grafana folder not present")
    data = json.loads(path.read_text(encoding="utf-8"))
    exprs = [t["expr"] for p in data["panels"] for t in p["targets"]]
    assert all("devops_agents_" in e for e in exprs)


def test_report_envelope_round_trip(tmp_path, history):
    path = tmp_path / "r.json"
    path.write_text(report_json.dumps(history[0]), encoding="utf-8")
    assert report_json.load(path)["summary"] == history[0]["summary"]
