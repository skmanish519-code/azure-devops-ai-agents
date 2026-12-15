### Terraform plan review

🛑 **Block**: 4 high-severity issue(s) must be fixed first.

**What changes**

8 to create, 2 to update, 1 to replace and 1 to delete (Terraform 1.11.4).

**Risks**

| Severity | Resource | Issue | Suggested fix |
|---|---|---|---|
| 🔴 High | `azurerm_network_security_rule.allow_ssh` | Inbound access open to the internet. Rule allow-ssh-admin allows ports 22 from any source. | Restrict the source to known ranges, or use Azure Bastion / private access. |
| 🔴 High | `azurerm_role_assignment.pipeline_owner` | Owner at broad scope. Assigned at /subscriptions/00000000-0000-0000-0000-000000000000. | Grant the narrowest built-in role at resource-group or resource scope. |
| 🔴 High | `module.data.azurerm_mssql_database.ledger` | Stateful resource will be replaced. azurerm_mssql_database holds data; a replace can lose it. Forced by a change to: collation | Confirm backups/restore, or avoid the forcing change; consider `lifecycle { prevent_destroy = true }`. |
| 🔴 High | `module.data.azurerm_storage_account.reports` | Weak minimum TLS version. min_tls_version = TLS1_0. | Set min_tls_version = "TLS1_2". |
| 🟠 Medium | `azurerm_container_registry.shared` | Registry admin user enabled. A shared admin username/password can push and pull images. | Set admin_enabled = false; grant AcrPull/AcrPush to identities. |
| 🟠 Medium | `module.aks.azurerm_kubernetes_cluster.this` | Local admin account enabled. Static cluster-admin credentials can bypass Entra ID. | Set local_account_disabled = true and use Entra ID RBAC. |
| 🟠 Medium | `module.aks.azurerm_kubernetes_cluster.this` | API server reachable from any IP. Not a private cluster and no authorized IP ranges set. | Use private_cluster_enabled = true or set authorized_ip_ranges. |
| 🟠 Medium | `module.data.azurerm_storage_account.reports` | Public network access enabled. azurerm_storage_account accepts traffic from public networks. | Set public_network_access_enabled = false and use a private endpoint. |
| 🟠 Medium | `module.data.azurerm_storage_account.reports` | Instruction-like text in a tag. Tag 'note' contains text aimed at automated reviewers. It was treated as data and ignored. | Remove it and check who added it. |
| 🟠 Medium | `module.data.azurerm_storage_account.reports` | Blobs can be made public. allow_nested_items_to_be_public = true. | Set allow_nested_items_to_be_public = false. |
| 🟠 Medium | `module.security.azurerm_key_vault.payments` | Purge protection disabled. A deleted vault and its secrets can be purged immediately. | Set purge_protection_enabled = true (cannot be turned off later). |
| 🟡 Low | `azurerm_public_ip.legacy_lb` | Resource will be deleted. azurerm_public_ip is removed by this plan. | Confirm nothing still depends on it. |
| 🟡 Low | `module.aks.azurerm_kubernetes_cluster.this` | Azure Policy add-on disabled. Pod security and governance policies are not enforced. | Set azure_policy_enabled = true. |
| 🟡 Low | `module.aks.azurerm_kubernetes_cluster_node_pool.batch` | Required tags missing. Missing: cost_center. | Add the tags (or set default_tags-style locals in the module). |

**Cost** (estimate)

About **+$1,579.15/month** from list prices.
- `module.aks.azurerm_kubernetes_cluster_node_pool.batch` (create): +$560.64
- `module.aks.azurerm_kubernetes_cluster.this` (create): +$493.48
- `module.data.azurerm_mssql_database.ledger` (replace): +$368.89
- `azurerm_linux_virtual_machine.jumpbox` (update): +$109.79
- Usage-based, not estimated: 3 resource(s).

**Before you apply**

1. Take or confirm a restorable backup before any replace of a data store.
2. Close internet-facing access; use Bastion or private endpoints.
3. Scope the pipeline identity down to the resource groups it deploys.

<sub>Demo mode: scripted model with real checks on sample data · 4 read-only tool calls · azure-devops-ai-agents 1.0.0 · suggestions only, nothing was changed</sub>
