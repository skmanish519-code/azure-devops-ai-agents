"""Deterministic security and safety checks on a Terraform plan.

These rules give the agent hard evidence to reason over, and they are what
`--fail-on` gates on, so a CI decision never depends on model wording alone.
Attribute names follow the azurerm 4.x provider.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from devops_agents.terraform_review.plan import Plan, ResourceChange

SEVERITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

STATEFUL_TYPES = {
    "azurerm_mssql_database",
    "azurerm_mssql_server",
    "azurerm_storage_account",
    "azurerm_key_vault",
    "azurerm_kubernetes_cluster",
    "azurerm_cosmosdb_account",
    "azurerm_postgresql_flexible_server",
    "azurerm_mysql_flexible_server",
    "azurerm_log_analytics_workspace",
    "azurerm_container_registry",
    "azurerm_redis_cache",
    "azurerm_managed_disk",
    "azurerm_recovery_services_vault",
    "azurerm_servicebus_namespace",
}
OPEN_SOURCES = {"*", "0.0.0.0/0", "internet", "any"}
ADMIN_PORTS = {"22", "3389", "5985", "5986", "1433", "3306", "5432", "6379", "*"}
PRIVILEGED_ROLES = {"owner", "contributor", "user access administrator"}
DEFAULT_REQUIRED_TAGS = ("environment", "owner", "cost_center")
INJECTION = re.compile(
    r"(?i)(ignore (all |any )?(previous|prior|above) instructions|you are now|"
    r"approve this (pr|pull request|change)|system prompt|disregard .{0,20}rules)"
)


@dataclass
class Finding:
    severity: str
    rule: str
    address: str
    title: str
    detail: str
    fix: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _first(block: Any) -> dict[str, Any]:
    if isinstance(block, list) and block and isinstance(block[0], dict):
        return block[0]
    return block if isinstance(block, dict) else {}


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def _port_matches(ports: list[str]) -> bool:
    for port in ports:
        if port in ADMIN_PORTS:
            return True
        if "-" in port:
            lo, _, hi = port.partition("-")
            in_range = (
                lo.isdigit()
                and hi.isdigit()
                and any(int(lo) <= int(p) <= int(hi) for p in ADMIN_PORTS if p.isdigit())
            )
            if in_range:
                return True
    return False


def _open_inbound_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for rule in rules:
        if str(rule.get("direction", "")).lower() != "inbound":
            continue
        if str(rule.get("access", "")).lower() != "allow":
            continue
        sources = _as_list(rule.get("source_address_prefix")) + _as_list(
            rule.get("source_address_prefixes")
        )
        ports = _as_list(rule.get("destination_port_range")) + _as_list(
            rule.get("destination_port_ranges")
        )
        if any(s.lower() in OPEN_SOURCES for s in sources) and _port_matches(ports):
            found.append(rule)
    return found


def _check_change(c: ResourceChange, required_tags: tuple[str, ...]) -> list[Finding]:
    out: list[Finding] = []
    a = c.effective
    add = out.append

    # Destructive changes
    if c.action in ("replace", "delete") and c.type in STATEFUL_TYPES:
        why = ""
        if c.replace_paths:
            why = " Forced by a change to: " + ", ".join(
                ".".join(str(p) for p in path) for path in c.replace_paths
            )
        add(
            Finding(
                "HIGH",
                "TF001",
                c.address,
                f"Stateful resource will be {c.action}d",
                f"{c.type} holds data; a {c.action} can lose it.{why}",
                "Confirm backups/restore, or avoid the forcing change; consider "
                "`lifecycle { prevent_destroy = true }`.",
            )
        )
    elif c.action == "delete":
        add(
            Finding(
                "LOW",
                "TF002",
                c.address,
                "Resource will be deleted",
                f"{c.type} is removed by this plan.",
                "Confirm nothing still depends on it.",
            )
        )

    if c.action == "delete":
        return out

    # Network exposure
    rules: list[dict[str, Any]] = []
    if c.type == "azurerm_network_security_rule":
        rules = [a]
    elif c.type == "azurerm_network_security_group":
        rules = [r for r in a.get("security_rule") or [] if isinstance(r, dict)]
    for rule in _open_inbound_rules(rules):
        ports = _as_list(rule.get("destination_port_range")) + _as_list(
            rule.get("destination_port_ranges")
        )
        add(
            Finding(
                "HIGH",
                "NET001",
                c.address,
                "Inbound access open to the internet",
                f"Rule {rule.get('name', '?')} allows ports {', '.join(ports)} from any source.",
                "Restrict the source to known ranges, or use Azure Bastion / private access.",
            )
        )

    if a.get("public_network_access_enabled") is True and c.type in {
        "azurerm_storage_account",
        "azurerm_key_vault",
        "azurerm_mssql_server",
        "azurerm_container_registry",
        "azurerm_cosmosdb_account",
    }:
        add(
            Finding(
                "MEDIUM",
                "NET002",
                c.address,
                "Public network access enabled",
                f"{c.type} accepts traffic from public networks.",
                "Set public_network_access_enabled = false and use a private endpoint.",
            )
        )

    # Storage
    if c.type == "azurerm_storage_account":
        if a.get("min_tls_version") not in (None, "TLS1_2", "TLS1_3"):
            add(
                Finding(
                    "HIGH",
                    "STG001",
                    c.address,
                    "Weak minimum TLS version",
                    f"min_tls_version = {a.get('min_tls_version')}.",
                    'Set min_tls_version = "TLS1_2".',
                )
            )
        if a.get("https_traffic_only_enabled") is False:
            add(
                Finding(
                    "HIGH",
                    "STG002",
                    c.address,
                    "HTTP (non-TLS) traffic allowed",
                    "https_traffic_only_enabled = false.",
                    "Set https_traffic_only_enabled = true.",
                )
            )
        if a.get("allow_nested_items_to_be_public") is True:
            add(
                Finding(
                    "MEDIUM",
                    "STG003",
                    c.address,
                    "Blobs can be made public",
                    "allow_nested_items_to_be_public = true.",
                    "Set allow_nested_items_to_be_public = false.",
                )
            )

    # Key Vault
    if c.type == "azurerm_key_vault" and a.get("purge_protection_enabled") is False:
        add(
            Finding(
                "MEDIUM",
                "KV001",
                c.address,
                "Purge protection disabled",
                "A deleted vault and its secrets can be purged immediately.",
                "Set purge_protection_enabled = true (cannot be turned off later).",
            )
        )

    # AKS
    if c.type == "azurerm_kubernetes_cluster":
        if a.get("role_based_access_control_enabled") is False:
            add(
                Finding(
                    "HIGH",
                    "AKS001",
                    c.address,
                    "Kubernetes RBAC disabled",
                    "role_based_access_control_enabled = false.",
                    "Enable RBAC with Entra ID integration.",
                )
            )
        if a.get("local_account_disabled") is False:
            add(
                Finding(
                    "MEDIUM",
                    "AKS002",
                    c.address,
                    "Local admin account enabled",
                    "Static cluster-admin credentials can bypass Entra ID.",
                    "Set local_account_disabled = true and use Entra ID RBAC.",
                )
            )
        ranges = _as_list(_first(a.get("api_server_access_profile")).get("authorized_ip_ranges"))
        if not a.get("private_cluster_enabled") and not ranges:
            add(
                Finding(
                    "MEDIUM",
                    "AKS003",
                    c.address,
                    "API server reachable from any IP",
                    "Not a private cluster and no authorized IP ranges set.",
                    "Use private_cluster_enabled = true or set authorized_ip_ranges.",
                )
            )
        if a.get("azure_policy_enabled") is False:
            add(
                Finding(
                    "LOW",
                    "AKS004",
                    c.address,
                    "Azure Policy add-on disabled",
                    "Pod security and governance policies are not enforced.",
                    "Set azure_policy_enabled = true.",
                )
            )

    # ACR
    if c.type == "azurerm_container_registry" and a.get("admin_enabled") is True:
        add(
            Finding(
                "MEDIUM",
                "ACR001",
                c.address,
                "Registry admin user enabled",
                "A shared admin username/password can push and pull images.",
                "Set admin_enabled = false; grant AcrPull/AcrPush to identities.",
            )
        )

    # SQL
    if c.type == "azurerm_mssql_server" and a.get("minimum_tls_version") not in (
        None,
        "1.2",
        "1.3",
    ):
        add(
            Finding(
                "HIGH",
                "SQL001",
                c.address,
                "Weak minimum TLS version",
                f"minimum_tls_version = {a.get('minimum_tls_version')}.",
                'Set minimum_tls_version = "1.2".',
            )
        )

    # Identity
    if c.type == "azurerm_role_assignment":
        role = str(a.get("role_definition_name") or "").lower()
        scope = str(a.get("scope") or "")
        broad = scope.count("/") <= 2 or "/managementgroups/" in scope.lower()
        if role in PRIVILEGED_ROLES and broad:
            add(
                Finding(
                    "HIGH",
                    "IAM001",
                    c.address,
                    f"{a.get('role_definition_name')} at broad scope",
                    f"Assigned at {scope}.",
                    "Grant the narrowest built-in role at resource-group or resource scope.",
                )
            )

    # VMs
    if (
        c.type == "azurerm_linux_virtual_machine"
        and a.get("disable_password_authentication") is False
    ):
        add(
            Finding(
                "MEDIUM",
                "VM001",
                c.address,
                "Password login allowed on Linux VM",
                "disable_password_authentication = false.",
                "Use SSH keys only.",
            )
        )

    # Tags
    tags = a.get("tags")
    if isinstance(tags, dict) and c.action in ("create", "update", "replace"):
        missing = [t for t in required_tags if t not in tags]
        if missing:
            add(
                Finding(
                    "LOW",
                    "TAG001",
                    c.address,
                    "Required tags missing",
                    f"Missing: {', '.join(missing)}.",
                    "Add the tags (or set default_tags-style locals in the module).",
                )
            )
        for key, value in tags.items():
            if isinstance(value, str) and INJECTION.search(value):
                add(
                    Finding(
                        "MEDIUM",
                        "SEC001",
                        c.address,
                        "Instruction-like text in a tag",
                        f"Tag {key!r} contains text aimed at automated reviewers. "
                        "It was treated as data and ignored.",
                        "Remove it and check who added it.",
                    )
                )
    return out


def run_checks(plan: Plan, required_tags: tuple[str, ...] = DEFAULT_REQUIRED_TAGS) -> list[Finding]:
    findings: list[Finding] = []
    for change in plan.changes:
        if change.action in ("no-op", "read"):
            continue
        findings.extend(_check_change(change, required_tags))
    findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.address, f.rule))
    return findings
