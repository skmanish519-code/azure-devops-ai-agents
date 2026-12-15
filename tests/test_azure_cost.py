import io
import json
from types import SimpleNamespace as NS

import pytest

from devops_agents.azure_cost import analysis
from devops_agents.azure_cost.backends import AzureRestBackend, CostExportBackend


@pytest.fixture
def backend(samples):
    return CostExportBackend(
        samples / "cost" / "cost-export.csv", samples / "cost" / "inventory.json"
    )


@pytest.fixture
def records(backend):
    return backend.records(28)


def test_summary(records):
    s = analysis.summary(records)
    assert s["currency"] == "USD"
    assert "28 days" in s["period"]
    assert next(iter(s["by_service"])) == "Azure Firewall"


def test_trend_flags_log_analytics(records):
    t = analysis.trend(records)
    top = t["by_service"][0]
    assert top["service"] == "Log Analytics"
    assert top["change_pct"] > 50


def test_idle_resources(backend, records):
    idle = {i["resource"]: i for i in analysis.idle_resources(records, backend.inventory())}
    assert set(idle) == {
        "vm-jumpbox-dev",
        "disk-sqlvm-data-01",
        "asp-reporting-dev",
        "snap-sqlvm-data-2026-06",
        "disk-tmp-migration",
        "pip-legacy-lb",
        "pip-test-gateway",
    }
    assert idle["disk-sqlvm-data-01"]["monthly_saving_estimate"] > 100


def test_reservations_skip_stopped_vms(backend, records):
    names = [c["resource"] for c in analysis.reservation_candidates(records, backend.inventory())]
    assert names == ["aks-system-12345678-vmss", "vm-build-agent-01"]


def test_tagging(backend, records):
    t = analysis.tagging(records, backend.inventory())
    assert t["resources_missing_tags"] == 8
    assert 0 < t["share_of_spend_pct"] < 100


def test_export_aliases_and_us_dates(tmp_path):
    path = tmp_path / "export.csv"
    path.write_text(
        "UsageDate,InstanceId,ResourceGroupName,ConsumedService,PreTaxCost,Currency\n"
        "12/01/2026,/subscriptions/x/resourceGroups/rg1/providers/a/b/vm1,rg1,Compute,1.5,EUR\n"
        "12/02/2026,/subscriptions/x/resourceGroups/rg1/providers/a/b/vm1,rg1,Compute,2.5,EUR\n",
        encoding="utf-8",
    )
    rows = CostExportBackend(path).records(30)
    assert [r.cost for r in rows] == [1.5, 2.5]
    assert rows[0].currency == "EUR" and rows[0].date.month == 12


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_rest_backend_paginates_and_is_read_only():
    pages = [
        {
            "properties": {
                "columns": [
                    {"name": "Cost"},
                    {"name": "UsageDate"},
                    {"name": "ResourceId"},
                    {"name": "ResourceGroupName"},
                    {"name": "MeterCategory"},
                    {"name": "Currency"},
                ],
                "rows": [
                    [
                        3.0,
                        20261201,
                        "/subscriptions/s/resourceGroups/rg/x/y",
                        "rg",
                        "Virtual Machines",
                        "USD",
                    ]
                ],
                "nextLink": "https://management.azure.com/next",
            }
        },
        {
            "properties": {
                "columns": [{"name": "Cost"}, {"name": "UsageDate"}],
                "rows": [[1.0, 20261202]],
                "nextLink": None,
            }
        },
        {"data": [{"id": "/a", "name": "a"}], "$skipToken": "t1"},
        {"data": [{"id": "/b", "name": "b"}]},
    ]
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return FakeResponse(json.dumps(pages[len(seen) - 1]).encode())

    cred = NS(get_token=lambda scope: NS(token="tkn"))
    backend = AzureRestBackend("sub-1", credential=cred, opener=opener)
    records = backend.records(7)
    inventory = backend.inventory()
    assert [r.cost for r in records] == [3.0, 1.0]
    assert records[0].service == "Virtual Machines"
    assert [i["name"] for i in inventory] == ["a", "b"]
    assert all(r.get_method() == "POST" for r in seen)  # query APIs, POST but read-only
    assert "Microsoft.CostManagement/query" in seen[0].full_url
    assert json.loads(seen[3].data)["options"]["$skipToken"] == "t1"
    assert seen[0].headers["Authorization"] == "Bearer tkn"
