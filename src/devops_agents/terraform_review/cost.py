"""Rough monthly cost delta for a plan.

Approximate pay-as-you-go list prices in USD (about 730 hours a month, a
common region). Usage-based services (storage, Log Analytics, Key Vault
operations) are listed as not estimated. Good enough to spot a change that
adds hundreds a month; use the Azure pricing calculator for real numbers.
"""

from __future__ import annotations

from typing import Any

from devops_agents.terraform_review.plan import Plan, ResourceChange

VM_MONTHLY = {
    "standard_b2s": 30.37,
    "standard_b2ms": 60.74,
    "standard_d2s_v5": 70.08,
    "standard_d4s_v5": 140.16,
    "standard_d8s_v5": 280.32,
    "standard_d16s_v5": 560.64,
    "standard_e4s_v5": 183.96,
    "standard_e8s_v5": 367.92,
    "standard_f4s_v2": 123.37,
}
SKU_MONTHLY = {
    "azurerm_firewall": {"basic": 288.35, "standard": 912.50, "premium": 1277.50},
    "azurerm_bastion_host": {"basic": 138.70, "standard": 211.70, "premium": 277.40},
    "azurerm_application_gateway": {"standard_v2": 179.58, "waf_v2": 323.39},
    "azurerm_container_registry": {"basic": 5.00, "standard": 20.00, "premium": 50.00},
    "azurerm_api_management": {
        "developer": 48.04,
        "basic": 147.17,
        "standard": 686.72,
        "premium": 2795.17,
    },
    "azurerm_mssql_database": {
        "basic": 4.90,
        "s0": 14.72,
        "s1": 29.43,
        "s2": 73.58,
        "gp_gen5_2": 368.89,
        "gp_gen5_4": 737.78,
        "bc_gen5_2": 1001.30,
    },
}
FLAT_MONTHLY = {"azurerm_public_ip": 3.65, "azurerm_nat_gateway": 32.85}
USAGE_BASED = {
    "azurerm_storage_account",
    "azurerm_log_analytics_workspace",
    "azurerm_key_vault",
    "azurerm_application_insights",
    "azurerm_monitor_workspace",
}
FREE_TYPES = {
    "azurerm_resource_group",
    "azurerm_virtual_network",
    "azurerm_subnet",
    "azurerm_network_security_group",
    "azurerm_network_security_rule",
    "azurerm_subnet_network_security_group_association",
    "azurerm_role_assignment",
    "azurerm_user_assigned_identity",
    "azurerm_key_vault_secret",
    "azurerm_network_interface",
    "azurerm_federated_identity_credential",
    "azurerm_monitor_diagnostic_setting",
}
AKS_TIER = {"free": 0.0, "standard": 73.00, "premium": 438.00}


def _nodes(pool: dict[str, Any]) -> int:
    if pool.get("auto_scaling_enabled") and pool.get("min_count"):
        return int(pool["min_count"])
    return int(pool.get("node_count") or 0)


def _vm(size: Any) -> float | None:
    return VM_MONTHLY.get(str(size or "").lower())


def monthly_price(resource_type: str, attrs: dict[str, Any] | None) -> float | None:
    """Monthly price for one resource's attributes, or None if unknown."""
    if not attrs or resource_type in FREE_TYPES:
        return 0.0
    if resource_type in ("azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine"):
        return _vm(attrs.get("size"))
    if resource_type == "azurerm_kubernetes_cluster":
        pools = attrs.get("default_node_pool") or [{}]
        pool = pools[0] if isinstance(pools, list) and pools else {}
        per_node = _vm(pool.get("vm_size"))
        tier = AKS_TIER.get(str(attrs.get("sku_tier") or "free").lower(), 0.0)
        return None if per_node is None else round(per_node * _nodes(pool) + tier, 2)
    if resource_type == "azurerm_kubernetes_cluster_node_pool":
        per_node = _vm(attrs.get("vm_size"))
        return None if per_node is None else round(per_node * _nodes(attrs), 2)
    if resource_type in SKU_MONTHLY:
        sku = attrs.get("sku_name") or attrs.get("sku") or attrs.get("sku_tier") or ""
        if isinstance(sku, list):
            sku = (sku[0] or {}).get("name", "") if sku else ""
        sku = str(sku).lower()
        if resource_type == "azurerm_api_management":
            sku = sku.split("_")[0]
        return SKU_MONTHLY[resource_type].get(sku)
    if resource_type in FLAT_MONTHLY:
        return FLAT_MONTHLY[resource_type]
    return None


def _line(c: ResourceChange) -> dict[str, Any] | None:
    before = monthly_price(c.type, c.before) if c.action != "create" else 0.0
    after = monthly_price(c.type, c.after) if c.action != "delete" else 0.0
    if before is None or after is None:
        return None
    if before == after:
        return None
    return {
        "address": c.address,
        "action": c.action,
        "before_monthly_usd": round(before, 2),
        "after_monthly_usd": round(after, 2),
        "delta_monthly_usd": round(after - before, 2),
    }


def estimate(plan: Plan) -> dict[str, Any]:
    lines, unpriced, usage_based = [], [], []
    for c in plan.by_action("all"):
        if c.type in USAGE_BASED:
            usage_based.append(c.address)
            continue
        line = _line(c)
        if line is not None:
            lines.append(line)
        elif monthly_price(c.type, c.effective) is None:
            unpriced.append(c.address)
    lines.sort(key=lambda x: -abs(x["delta_monthly_usd"]))
    return {
        "currency": "USD",
        "basis": "approximate pay-as-you-go list prices, ~730 h/month",
        "total_delta_monthly_usd": round(sum(x["delta_monthly_usd"] for x in lines), 2),
        "lines": lines,
        "usage_based_not_estimated": usage_based,
        "no_price_data": unpriced,
    }
