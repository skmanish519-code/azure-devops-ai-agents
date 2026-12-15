### Weekly Azure cost report

**Spend was $798.00 this week, up 11.6% on last week. I found about $444/month of low-risk savings, plus about $207/month from reservations.**

Period: 2026-11-17 to 2026-12-14 (28 days). Monthly run-rate: $3,420.01.

**What changed**

- Log Analytics: $128.80 → $212.22 (+64.8%). The data shows the jump, not its cause; check ingestion by table and recent diagnostic settings.

**Savings** (estimates from the last 7 days' run-rate)

| Action | Resource | Est. saving/month | Risk |
|---|---|---|---|
| Deallocate it (az vm deallocate) or delete it. | `vm-jumpbox-dev`: VM is stopped but not deallocated, so compute is still billed. | $138.20 | none |
| Snapshot if needed, then delete. | `disk-sqlvm-data-01`: Managed disk (1024 GB) is not attached to any VM. | $132.80 | low after a snapshot |
| Delete the plan. | `asp-reporting-dev`: App Service plan hosts no apps. | $120.90 | low |
| Delete if past its retention need, or move to a backup policy. | `snap-sqlvm-data-2026-06`: Snapshot is 187 days old. | $25.16 | low |
| Snapshot if needed, then delete. | `disk-tmp-migration`: Managed disk (128 GB) is not attached to any VM. | $19.47 | low after a snapshot |
| Delete it. | `pip-legacy-lb`: Public IP is not associated with anything. | $3.60 | low |
| Delete it. | `pip-test-gateway`: Public IP is not associated with anything. | $3.60 | low |
| 1-year reservation or savings plan | `aks-system-12345678-vmss` (28 days steady) | ~$124.56 | commitment |
| 1-year reservation or savings plan | `vm-build-agent-01` (28 days steady) | ~$82.92 | commitment |

**Tagging**

8 resources (22.8% of spend) are missing one of: environment, owner, cost_center.

**Next steps**

1. Approve the low-risk clean-up above; for disks, snapshot first: `az snapshot create --source <disk-id> ...`.
2. Deallocate stopped VMs: `az vm deallocate -g <rg> -n <vm>`.
3. Review Azure Advisor > Cost for the reservation sizing.

<sub>Demo mode: scripted model with real checks on sample data · 6 read-only tool calls · azure-devops-ai-agents 1.0.0 · suggestions only, nothing was changed</sub>
