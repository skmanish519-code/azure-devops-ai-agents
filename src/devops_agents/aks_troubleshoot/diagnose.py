"""Turn raw pod, event and log data into short summaries and likely causes."""

from __future__ import annotations

import re
from typing import Any

LISTEN = re.compile(r"(?i)listening on:?\s*(?:https?://)?[^\s:]*:(\d+)")


def _cpu_millicores(value: str | None) -> int:
    if not value:
        return 0
    if value.endswith("m"):
        return int(value[:-1])
    return int(float(value) * 1000)


def owner_name(pod: dict[str, Any]) -> str:
    """Deployment-ish name: ReplicaSet owner minus its hash suffix."""
    refs = pod.get("metadata", {}).get("ownerReferences") or []
    if refs:
        name = refs[0].get("name", "")
        if refs[0].get("kind") == "ReplicaSet" and "-" in name:
            return name.rsplit("-", 1)[0]
        return name
    return pod["metadata"]["name"]


def pod_summary(pod: dict[str, Any]) -> dict[str, Any]:
    status = pod.get("status", {})
    statuses = status.get("containerStatuses") or []
    ready = sum(1 for c in statuses if c.get("ready"))
    total = len(pod.get("spec", {}).get("containers", [])) or len(statuses)
    reason = status.get("phase", "Unknown")
    for c in statuses:
        state = c.get("state", {})
        if "waiting" in state:
            reason = state["waiting"].get("reason", reason)
        elif "terminated" in state:
            reason = state["terminated"].get("reason", reason)
    if status.get("phase") == "Pending" and not statuses:
        for cond in status.get("conditions", []):
            if cond.get("type") == "PodScheduled" and cond.get("status") == "False":
                reason = cond.get("reason", "Pending")
    if reason == "Running" and ready < total:
        reason = "Running (not ready)"
    return {
        "name": pod["metadata"]["name"],
        "workload": owner_name(pod),
        "phase": status.get("phase"),
        "ready": f"{ready}/{total}",
        "restarts": sum(c.get("restartCount", 0) for c in statuses),
        "status": reason,
        "node": pod.get("spec", {}).get("nodeName"),
    }


def is_healthy(summary: dict[str, Any]) -> bool:
    ready, _, total = summary["ready"].partition("/")
    return summary["status"] == "Running" and ready == total


def describe(pod: dict[str, Any]) -> dict[str, Any]:
    status = pod.get("status", {})
    containers = []
    by_name = {c["name"]: c for c in status.get("containerStatuses") or []}
    for spec in pod.get("spec", {}).get("containers", []):
        st = by_name.get(spec["name"], {})
        containers.append(
            {
                "name": spec["name"],
                "image": spec.get("image"),
                "ports": [p.get("containerPort") for p in spec.get("ports", [])],
                "resources": spec.get("resources", {}),
                "liveness_probe": spec.get("livenessProbe"),
                "readiness_probe": spec.get("readinessProbe"),
                "ready": st.get("ready"),
                "restart_count": st.get("restartCount", 0),
                "state": st.get("state"),
                "last_state": st.get("lastState"),
            }
        )
    return {
        "summary": pod_summary(pod),
        "conditions": status.get("conditions", []),
        "containers": containers,
    }


def event_rows(events: list[dict[str, Any]], object_name: str = "") -> list[dict[str, Any]]:
    rows = []
    for e in events:
        obj = e.get("involvedObject", {})
        if object_name and not obj.get("name", "").startswith(object_name):
            continue
        rows.append(
            {
                "type": e.get("type"),
                "reason": e.get("reason"),
                "object": f"{obj.get('kind')}/{obj.get('name')}",
                "count": e.get("count", 1),
                "last_seen": e.get("lastTimestamp") or e.get("eventTime"),
                "message": e.get("message", "")[:400],
            }
        )
    rows.sort(key=lambda r: (r["type"] != "Warning", -(r["count"] or 0)))
    return rows


def _probe_port(probe: dict[str, Any] | None) -> int | None:
    if not probe:
        return None
    for kind in ("httpGet", "tcpSocket", "grpc"):
        if kind in probe:
            port = probe[kind].get("port")
            return int(port) if isinstance(port, int) or str(port).isdigit() else None
    return None


def diagnose(
    pod: dict[str, Any],
    events: list[dict[str, Any]],
    logs: str = "",
    nodes: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Rule-based first opinion. The agent checks it against the evidence."""
    info = describe(pod)
    name = pod["metadata"]["name"]
    workload = owner_name(pod)
    namespace = pod["metadata"].get("namespace", "default")
    messages = " ".join(r["message"] for r in event_rows(events, name))
    findings: list[dict[str, Any]] = []

    for c in info["containers"]:
        last = (c.get("last_state") or {}).get("terminated") or {}
        waiting = (c.get("state") or {}).get("waiting") or {}
        limits = (c.get("resources") or {}).get("limits", {})

        if last.get("reason") == "OOMKilled" or last.get("exitCode") == 137:
            findings.append(
                {
                    "issue": "Container is killed for running out of memory (OOMKilled, exit 137)",
                    "evidence": f"{c['name']} restarted {c['restart_count']} times; memory limit "
                    f"{limits.get('memory', 'not set')}.",
                    "likely_cause": "The app needs more memory than its limit, or memory grows "
                    "after start (cache warm-up or a leak).",
                    "suggested_fix": "Check what changed in this release; raise "
                    "resources.limits.memory or reduce what is loaded at start.",
                    "commands": [
                        f"kubectl top pod -n {namespace} -l app={workload}",
                        f"kubectl rollout history deployment/{workload} -n {namespace}",
                    ],
                }
            )
        elif waiting.get("reason") in ("ImagePullBackOff", "ErrImagePull"):
            missing = "not found" in messages.lower() or "manifest unknown" in messages.lower()
            denied = "unauthorized" in messages.lower() or "403" in messages
            image = c.get("image") or ""
            registry, _, rest = image.partition("/")
            repo = rest.partition(":")[0]
            findings.append(
                {
                    "issue": "Image cannot be pulled",
                    "evidence": f"{image}: "
                    + (
                        "registry says the tag was not found."
                        if missing
                        else "registry denied access."
                        if denied
                        else "pull keeps failing."
                    ),
                    "likely_cause": "The tag was never pushed or was mistyped."
                    if missing
                    else "The cluster's kubelet identity lacks AcrPull on the registry."
                    if denied
                    else "Registry, network or credential problem.",
                    "suggested_fix": "Push the tag or point the deployment at an existing one."
                    if missing
                    else "Attach the registry to the cluster or grant AcrPull.",
                    "commands": [
                        f"az acr repository show-tags -n {registry.split('.')[0]} "
                        f"--repository {repo} --orderby time_desc --top 5",
                        f"az aks check-acr -g <resource-group> -n <cluster> --acr {registry}",
                    ],
                }
            )
        elif waiting.get("reason") == "CreateContainerConfigError":
            findings.append(
                {
                    "issue": "Container config error",
                    "evidence": waiting.get("message", ""),
                    "likely_cause": "A referenced Secret, ConfigMap or key does not exist.",
                    "suggested_fix": "Create the missing object or fix the reference.",
                    "commands": [f"kubectl get secrets,configmaps -n {namespace}"],
                }
            )
        elif waiting.get("reason") == "CrashLoopBackOff":
            findings.append(
                {
                    "issue": "Container keeps crashing",
                    "evidence": f"Exit code {last.get('exitCode')}, reason {last.get('reason')}.",
                    "likely_cause": "The application exits on start; the previous logs show why.",
                    "suggested_fix": "Read the previous container logs and fix the start-up error.",
                    "commands": [f"kubectl logs {name} -n {namespace} --previous"],
                }
            )

        probe_port = _probe_port(c.get("readiness_probe"))
        listen = LISTEN.search(logs or "")
        if "Readiness probe failed" in messages:
            if probe_port and listen and int(listen.group(1)) != probe_port:
                cause = (
                    f"The readiness probe checks port {probe_port}, but the app logs say "
                    f"it listens on {listen.group(1)}."
                )
                fix = (
                    f"Point the probe (and containerPort/Service targetPort) at "
                    f"{listen.group(1)}, or make the app listen on {probe_port}."
                )
            else:
                cause = "The ready endpoint is failing or slow."
                fix = "Check the probe path and port, and initialDelaySeconds."
            findings.append(
                {
                    "issue": "Pod is running but never becomes ready",
                    "evidence": "Readiness probe failures in events.",
                    "likely_cause": cause,
                    "suggested_fix": fix,
                    "commands": [f"kubectl get endpoints -n {namespace}"],
                }
            )

    if not pod.get("spec", {}).get("nodeName") and "Insufficient" in messages:
        req = sum(
            _cpu_millicores(((c.get("resources") or {}).get("requests") or {}).get("cpu"))
            for c in info["containers"]
        )
        largest = max(
            (
                _cpu_millicores(n.get("status", {}).get("allocatable", {}).get("cpu"))
                for n in nodes or []
            ),
            default=0,
        )
        evidence = "Scheduler: " + next(
            (r["message"] for r in event_rows(events, name) if r["reason"] == "FailedScheduling"),
            "insufficient resources",
        )
        if largest and req > largest:
            cause = (
                f"It requests {req}m CPU, more than any node can offer "
                f"({largest}m allocatable), so it can never be scheduled here."
            )
            fix = (
                "Lower the CPU request, or add a node pool with a larger VM size "
                "and target it with a nodeSelector."
            )
        else:
            cause = "The nodes are full for this request size."
            fix = "Enable or raise the cluster autoscaler maximum, or lower requests."
        findings.append(
            {
                "issue": "Pod cannot be scheduled",
                "evidence": evidence[:300],
                "likely_cause": cause,
                "suggested_fix": fix,
                "commands": ["kubectl describe nodes | grep -A5 'Allocated resources'"],
            }
        )
    return findings
