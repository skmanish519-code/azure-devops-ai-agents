### AKS troubleshooting

**4 workload(s) in `payments` are failing, each for a different reason:** `fraud-scorer`, `ledger-worker`, `payments-api`, `report-generator`.

#### `payments-api`: Container is killed for running out of memory (OOMKilled, exit 137)
- **Evidence:** payments-api restarted 14 times; memory limit 256Mi. (pod `payments-api-7d9f8c6b5-x2k4p`, status CrashLoopBackOff, 14 restarts)
- **Likely cause:** The app needs more memory than its limit, or memory grows after start (cache warm-up or a leak).
- **Fix:** Check what changed in this release; raise resources.limits.memory or reduce what is loaded at start.
- **Last log lines before the kill:**

```text
2026-12-15T08:52:15Z info  FxRateCache: loaded 800000 rates, working set 241 MiB
2026-12-15T08:52:38Z warn  GC: heap hard limit approaching (working set 252 MiB of 256 MiB container limit)
```

```bash
kubectl top pod -n payments -l app=payments-api
kubectl rollout history deployment/payments-api -n payments
```

#### `ledger-worker`: Image cannot be pulled
- **Evidence:** crpaymentsprod.azurecr.io/ledger-worker:2.4.1: registry says the tag was not found. (pod `ledger-worker-5c6d7f8b9-hk2lp`, status ImagePullBackOff, 0 restarts)
- **Likely cause:** The tag was never pushed or was mistyped.
- **Fix:** Push the tag or point the deployment at an existing one.

```bash
az acr repository show-tags -n crpaymentsprod --repository ledger-worker --orderby time_desc --top 5
az aks check-acr -g <resource-group> -n <cluster> --acr crpaymentsprod.azurecr.io
```

#### `report-generator`: Pod cannot be scheduled
- **Evidence:** Scheduler: 0/3 nodes are available: 3 Insufficient cpu. preemption: 0/3 nodes are available: 3 No preemption victims found for incoming pod. (pod `report-generator-6b7c8d9e0-p4n7w`, status Unschedulable, 0 restarts)
- **Likely cause:** It requests 6000m CPU, more than any node can offer (3860m allocatable), so it can never be scheduled here.
- **Fix:** Lower the CPU request, or add a node pool with a larger VM size and target it with a nodeSelector.

```bash
kubectl describe nodes | grep -A5 'Allocated resources'
```

#### `fraud-scorer`: Pod is running but never becomes ready
- **Evidence:** Readiness probe failures in events. (pod `fraud-scorer-8f9a0b1c2-z7t5r`, status Running (not ready), 0 restarts)
- **Likely cause:** The readiness probe checks port 8080, but the app logs say it listens on 8081.
- **Fix:** Point the probe (and containerPort/Service targetPort) at 8081, or make the app listen on 8080.

```bash
kubectl get endpoints -n payments
```

Healthy: `web-frontend-59c8d7b6f4-lm9qs`.
Not verified: application metrics and recent config changes outside the cluster.

<sub>Demo mode: scripted model with real checks on sample data · 7 read-only tool calls · azure-devops-ai-agents 1.0.0 · suggestions only, nothing was changed</sub>
