import json

import pytest

from devops_agents.terraform_review import TerraformReviewAgent
from devops_agents.terraform_review.checks import run_checks
from devops_agents.terraform_review.cost import estimate, monthly_price
from devops_agents.terraform_review.plan import Plan


@pytest.fixture
def plan(samples):
    return Plan.load(samples / "terraform" / "plan.json")


def rules(findings):
    return {(f.rule, f.address) for f in findings}


def test_summary_counts(plan):
    counts = plan.summary()["counts"]
    assert counts == {"create": 8, "update": 2, "replace": 1, "delete": 1, "no-op": 1}


def test_sensitive_values_are_masked(plan):
    secret = plan.get("module.security.azurerm_key_vault_secret.sql_admin")
    assert secret.safe_after["value"] == "***REDACTED***"
    assert "do-not-print-me" not in json.dumps(secret.safe_after)
    aks = plan.get("module.aks.azurerm_kubernetes_cluster.this")
    assert aks.safe_after["kube_config"] == "***REDACTED***"


def test_expected_findings(plan):
    found = rules(run_checks(plan))
    assert ("NET001", "azurerm_network_security_rule.allow_ssh") in found
    assert ("TF001", "module.data.azurerm_mssql_database.ledger") in found
    assert ("STG001", "module.data.azurerm_storage_account.reports") in found
    assert ("IAM001", "azurerm_role_assignment.pipeline_owner") in found
    assert ("KV001", "module.security.azurerm_key_vault.payments") in found
    assert ("AKS002", "module.aks.azurerm_kubernetes_cluster.this") in found
    assert ("ACR001", "azurerm_container_registry.shared") in found
    assert ("SEC001", "module.data.azurerm_storage_account.reports") in found


def test_findings_sorted_high_first(plan):
    severities = [f.severity for f in run_checks(plan)]
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    assert severities == sorted(severities, key=order.get)


def test_clean_plan_has_no_findings():
    data = {
        "terraform_version": "1.11.0",
        "resource_changes": [
            {
                "address": "azurerm_storage_account.ok",
                "mode": "managed",
                "type": "azurerm_storage_account",
                "name": "ok",
                "change": {
                    "actions": ["create"],
                    "before": None,
                    "after": {
                        "min_tls_version": "TLS1_2",
                        "https_traffic_only_enabled": True,
                        "public_network_access_enabled": False,
                        "allow_nested_items_to_be_public": False,
                        "tags": {"environment": "dev", "owner": "me", "cost_center": "1"},
                    },
                },
            }
        ],
    }
    assert run_checks(Plan.parse(data)) == []


def test_nsg_port_range_and_inline_rules():
    rule = {
        "name": "wide",
        "direction": "Inbound",
        "access": "Allow",
        "source_address_prefix": "Internet",
        "destination_port_range": "3000-4000",
    }
    data = {
        "resource_changes": [
            {
                "address": "azurerm_network_security_group.x",
                "mode": "managed",
                "type": "azurerm_network_security_group",
                "name": "x",
                "change": {
                    "actions": ["update"],
                    "before": {"security_rule": []},
                    "after": {"security_rule": [rule]},
                },
            }
        ]
    }
    assert ("NET001", "azurerm_network_security_group.x") in rules(run_checks(Plan.parse(data)))


def test_not_a_plan():
    with pytest.raises(ValueError):
        Plan.parse({"hello": "world"})


def test_cost_estimate(plan):
    result = estimate(plan)
    by_address = {line["address"]: line for line in result["lines"]}
    assert by_address["azurerm_linux_virtual_machine.jumpbox"][
        "delta_monthly_usd"
    ] == pytest.approx(140.16 - 30.37)
    assert by_address["azurerm_public_ip.legacy_lb"]["delta_monthly_usd"] == -3.65
    assert "module.data.azurerm_storage_account.reports" in result["usage_based_not_estimated"]
    assert result["total_delta_monthly_usd"] > 1000


def test_aks_price_uses_min_count_with_autoscaling():
    attrs = {
        "sku_tier": "Free",
        "default_node_pool": [
            {
                "vm_size": "Standard_D2s_v5",
                "node_count": 5,
                "auto_scaling_enabled": True,
                "min_count": 2,
            }
        ],
    }
    assert monthly_price("azurerm_kubernetes_cluster", attrs) == pytest.approx(140.16)


def test_agent_tools(plan):
    agent = TerraformReviewAgent(plan)
    tools = {t.name: t for t in agent.tools()}
    replaced = json.loads(tools["list_resource_changes"].run({"action": "replace"}))
    assert replaced[0]["address"] == "module.data.azurerm_mssql_database.ledger"
    detail = json.loads(
        tools["get_resource_change"].run({"address": "module.data.azurerm_mssql_database.ledger"})
    )
    assert detail["replace_paths"] == [["collation"]]
    with pytest.raises(KeyError):
        tools["get_resource_change"].run({"address": "nope"})
