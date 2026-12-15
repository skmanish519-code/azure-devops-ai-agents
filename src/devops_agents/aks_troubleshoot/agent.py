"""AKS troubleshooting agent: answers a plain-language question about a cluster."""

from __future__ import annotations

from typing import Any

from devops_agents.aks_troubleshoot import diagnose as dx
from devops_agents.aks_troubleshoot.backends import KubeBackend, validate_name
from devops_agents.core.agent import Agent
from devops_agents.core.redact import redact, redact_text
from devops_agents.core.tools import Tool, no_args_schema, object_schema

SYSTEM_PROMPT = """
You are an experienced AKS (Azure Kubernetes Service) site reliability
engineer. An engineer asks you, in plain words, why something in the cluster
is not working. Find the cause with the read-only tools and explain it.

Work like this:
1. Start broad: list_pods and get_events for the namespace (and list_nodes
   when scheduling or capacity could matter).
2. Go deep only on the unhealthy workloads that relate to the question:
   diagnose_pod gives a rule-based first opinion; confirm it with
   describe_pod, get_pod_logs (previous=true for restarting containers) and
   get_deployment. One pod per workload is enough when replicas fail the same way.
3. Answer in Markdown, at most about 350 words:
   - First line: the answer to their question in one sentence.
   - For each problem: what is wrong, the evidence (quote the event or log
     line), the likely cause, and the fix. Put commands for the engineer to
     run in a code block; they must be read-only checks or clearly marked
     changes for a human to apply.
   - Say what you could not verify.
Never invent pod names, images or numbers that the tools did not return.
"""


class AksTroubleshootAgent(Agent):
    name = "aks-troubleshoot"
    title = "AKS troubleshooting"
    default_effort = "medium"
    system_prompt = SYSTEM_PROMPT

    def __init__(self, backend: KubeBackend, namespace: str = "default"):
        self.backend = backend
        self.namespace = validate_name(namespace, "namespace")

    # --- data helpers --------------------------------------------------
    def _ns(self, namespace: str) -> str:
        return validate_name(namespace or self.namespace, "namespace")

    def _events(self, namespace: str) -> list[dict[str, Any]]:
        return self.backend.get("events", self._ns(namespace)).get("items", [])

    def _nodes(self) -> list[dict[str, Any]]:
        return self.backend.get("nodes", None).get("items", [])

    # --- tools ---------------------------------------------------------
    def tools(self) -> list[Tool]:
        ns = {"type": "string", "description": "Kubernetes namespace"}
        pod = {"type": "string", "description": "Pod name"}
        return [
            Tool(
                "list_pods",
                "Pods in a namespace with status, readiness, restarts and node.",
                object_schema({"namespace": ns}),
                self.list_pods,
            ),
            Tool(
                "get_events",
                "Recent events in a namespace, warnings first. object_name filters by the "
                "start of the involved object's name; use an empty string for all.",
                object_schema({"namespace": ns, "object_name": {"type": "string"}}),
                self.get_events,
            ),
            Tool(
                "describe_pod",
                "One pod's containers, images, resources, probes, ports and states.",
                object_schema({"namespace": ns, "pod": pod}),
                self.describe_pod,
            ),
            Tool(
                "get_pod_logs",
                "Last lines of a pod's logs (secrets masked). previous=true reads the "
                "previous container instance, which is what you want after a crash.",
                object_schema(
                    {
                        "namespace": ns,
                        "pod": pod,
                        "previous": {"type": "boolean"},
                        "tail_lines": {"type": "integer"},
                    }
                ),
                self.get_pod_logs,
            ),
            Tool(
                "get_deployment",
                "Replica counts, rollout conditions, revision and images.",
                object_schema({"namespace": ns, "name": {"type": "string"}}),
                self.get_deployment,
            ),
            Tool(
                "list_nodes",
                "Nodes with VM size, allocatable CPU/memory and pressure conditions.",
                no_args_schema(),
                self.list_nodes,
            ),
            Tool(
                "diagnose_pod",
                "Rule-based first opinion for one pod from its status, events and logs "
                "(OOMKilled, image pulls, scheduling, probes, config errors).",
                object_schema({"namespace": ns, "pod": pod}),
                self.diagnose_pod,
            ),
        ]

    def list_pods(self, namespace: str) -> list[dict[str, Any]]:
        items = self.backend.get("pods", self._ns(namespace)).get("items", [])
        return [dx.pod_summary(p) for p in items]

    def get_events(self, namespace: str, object_name: str) -> list[dict[str, Any]]:
        return redact(dx.event_rows(self._events(namespace), object_name)[:40])

    def describe_pod(self, namespace: str, pod: str) -> dict[str, Any]:
        return redact(
            dx.describe(self.backend.get("pods", self._ns(namespace), validate_name(pod, "pod")))
        )

    def get_pod_logs(self, namespace: str, pod: str, previous: bool, tail_lines: int) -> str:
        text = self.backend.logs(self._ns(namespace), pod, None, previous, tail_lines or 100)
        return redact_text(text)

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        d = self.backend.get("deployments", self._ns(namespace), validate_name(name, "name"))
        status = d.get("status", {})
        return {
            "name": d["metadata"]["name"],
            "revision": d["metadata"]
            .get("annotations", {})
            .get("deployment.kubernetes.io/revision"),
            "replicas": d.get("spec", {}).get("replicas"),
            "available": status.get("availableReplicas", 0),
            "unavailable": status.get("unavailableReplicas", 0),
            "images": [
                c.get("image")
                for c in d.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
            ],
            "strategy": d.get("spec", {}).get("strategy", {}),
            "conditions": status.get("conditions", []),
        }

    def list_nodes(self) -> list[dict[str, Any]]:
        rows = []
        for n in self._nodes():
            conds = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])}
            rows.append(
                {
                    "name": n["metadata"]["name"],
                    "vm_size": n["metadata"]
                    .get("labels", {})
                    .get("node.kubernetes.io/instance-type"),
                    "pool": n["metadata"].get("labels", {}).get("agentpool"),
                    "ready": conds.get("Ready") == "True",
                    "pressure": [k for k, v in conds.items() if k != "Ready" and v == "True"],
                    "allocatable": n.get("status", {}).get("allocatable", {}),
                }
            )
        return rows

    def diagnose_pod(self, namespace: str, pod: str) -> dict[str, Any]:
        ns = self._ns(namespace)
        obj = self.backend.get("pods", ns, validate_name(pod, "pod"))
        restarts = dx.pod_summary(obj)["restarts"]
        logs = ""
        try:
            logs = self.backend.logs(ns, pod, None, restarts > 0, 200)
        except Exception:  # no logs yet (pending, image pull)
            logs = ""
        nodes = self._nodes() if not obj.get("spec", {}).get("nodeName") else []
        return {
            "pod": pod,
            "summary": dx.pod_summary(obj),
            "findings": redact(dx.diagnose(obj, self._events(ns), logs, nodes)),
            "log_tail": redact_text("\n".join(logs.splitlines()[-8:])),
        }

    # --- structured output ---------------------------------------------
    def structured(self) -> dict[str, Any]:
        """Health of the namespace and a rule-based diagnosis per failing workload.

        Diagnoses one pod per unhealthy workload, like the agent does, so the
        data does not depend on which pods the model chose to look at.
        """
        pods = self.list_pods(self.namespace)
        nodes = self.list_nodes()
        unhealthy = [p for p in pods if not dx.is_healthy(p)]
        workloads: list[dict[str, Any]] = []
        for p in unhealthy:
            if any(w["workload"] == p["workload"] for w in workloads):
                continue
            d = self.diagnose_pod(self.namespace, p["name"])
            workloads.append(
                {
                    "workload": p["workload"],
                    "pod": p["name"],
                    "status": p["status"],
                    "restarts": p["restarts"],
                    "unhealthy_pods": sum(1 for u in unhealthy if u["workload"] == p["workload"]),
                    "findings": [
                        {k: f[k] for k in ("issue", "evidence", "likely_cause", "suggested_fix")}
                        for f in d["findings"]
                    ],
                }
            )
        return {
            "summary": {
                "namespace": self.namespace,
                "pods": len(pods),
                "healthy_pods": len(pods) - len(unhealthy),
                "unhealthy_pods": len(unhealthy),
                "failing_workloads": len(workloads),
                "findings": sum(len(w["findings"]) for w in workloads),
                "nodes": len(nodes),
                "nodes_not_ready": sum(1 for n in nodes if not n["ready"]),
                "nodes_under_pressure": sum(1 for n in nodes if n["pressure"]),
            },
            "details": {
                "workloads": workloads,
                "pods": pods,
                "nodes": [
                    {k: n[k] for k in ("name", "pool", "vm_size", "ready", "pressure")}
                    for n in nodes
                ],
            },
        }

    # --- demo ----------------------------------------------------------
    def demo_step(self, task: str, results: dict[str, list[Any]]) -> list[tuple[str, dict]]:
        ns = self.namespace
        if not results:
            return [
                ("list_pods", {"namespace": ns}),
                ("get_events", {"namespace": ns, "object_name": ""}),
                ("list_nodes", {}),
            ]
        if "diagnose_pod" in results:
            return []
        question = task.lower()
        seen, calls = set(), []
        for p in results["list_pods"][0]:
            if dx.is_healthy(p) or p["workload"] in seen:
                continue
            if any(w in question for w in (p["workload"], p["name"])) or not self._names_in(
                question, results["list_pods"][0]
            ):
                seen.add(p["workload"])
                calls.append(("diagnose_pod", {"namespace": ns, "pod": p["name"]}))
        return calls

    @staticmethod
    def _names_in(question: str, pods: list[dict[str, Any]]) -> bool:
        return any(p["workload"] in question for p in pods)

    def offline_report(self, task: str, results: dict[str, list[Any]]) -> str:
        pods = results["list_pods"][0]
        diagnoses = results.get("diagnose_pod", [])
        unhealthy = [p for p in pods if not dx.is_healthy(p)]
        workloads = sorted({d["summary"]["workload"] for d in diagnoses})
        if not unhealthy:
            return (
                f"### {self.title}\n\nEverything in `{self.namespace}` looks healthy: "
                f"{len(pods)} pods running and ready, no failing workloads."
            )
        lines = [
            f"### {self.title}",
            "",
            f"**{len(workloads)} workload(s) in `{self.namespace}` are failing, each for a "
            f"different reason:** {', '.join(f'`{w}`' for w in workloads)}.",
            "",
        ]
        for d in diagnoses:
            s = d["summary"]
            for f in d["findings"]:
                lines += [
                    f"#### `{s['workload']}`: {f['issue']}",
                    f"- **Evidence:** {f['evidence']} (pod `{s['name']}`, status {s['status']}, "
                    f"{s['restarts']} restarts)",
                    f"- **Likely cause:** {f['likely_cause']}",
                    f"- **Fix:** {f['suggested_fix']}",
                ]
                if d["log_tail"] and "memory" in f["issue"]:
                    last = [ln for ln in d["log_tail"].splitlines() if ln.strip()][-2:]
                    lines += ["- **Last log lines before the kill:**", "", "```text", *last, "```"]
                lines += ["", "```bash", *f["commands"], "```", ""]
        healthy = [p["name"] for p in pods if dx.is_healthy(p)]
        if healthy:
            lines.append(f"Healthy: {', '.join(f'`{h}`' for h in healthy)}.")
        lines.append(
            "Not verified: application metrics and recent config changes outside the cluster."
        )
        return "\n".join(lines)
