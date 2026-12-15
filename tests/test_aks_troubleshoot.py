import json
import subprocess

import pytest

from devops_agents.aks_troubleshoot import AksTroubleshootAgent, FixtureBackend, KubectlBackend
from devops_agents.aks_troubleshoot import diagnose as dx


@pytest.fixture
def agent(samples):
    return AksTroubleshootAgent(FixtureBackend(samples / "aks"), namespace="payments")


def tool(agent, name, **args):
    return json.loads({t.name: t for t in agent.tools()}[name].run(args))


def test_list_pods_statuses(agent):
    pods = {p["workload"]: p for p in tool(agent, "list_pods", namespace="payments")}
    assert pods["payments-api"]["status"] == "CrashLoopBackOff"
    assert pods["ledger-worker"]["status"] == "ImagePullBackOff"
    assert pods["report-generator"]["status"] == "Unschedulable"
    assert pods["fraud-scorer"]["status"] == "Running (not ready)"
    assert dx.is_healthy(pods["web-frontend"])


@pytest.mark.parametrize(
    "pod,expected",
    [
        ("payments-api-7d9f8c6b5-x2k4p", "out of memory"),
        ("ledger-worker-5c6d7f8b9-hk2lp", "cannot be pulled"),
        ("report-generator-6b7c8d9e0-p4n7w", "cannot be scheduled"),
        ("fraud-scorer-8f9a0b1c2-z7t5r", "never becomes ready"),
    ],
)
def test_diagnosis(agent, pod, expected):
    result = tool(agent, "diagnose_pod", namespace="payments", pod=pod)
    assert any(expected in f["issue"] for f in result["findings"])


def test_probe_port_mismatch_is_explained(agent):
    result = tool(agent, "diagnose_pod", namespace="payments", pod="fraud-scorer-8f9a0b1c2-z7t5r")
    assert "8080" in result["findings"][0]["likely_cause"]
    assert "8081" in result["findings"][0]["likely_cause"]


def test_logs_are_redacted(agent):
    logs = {t.name: t for t in agent.tools()}["get_pod_logs"].run(
        {
            "namespace": "payments",
            "pod": "payments-api-7d9f8c6b5-x2k4p",
            "previous": True,
            "tail_lines": 50,
        }
    )
    assert "Sup3rS3cret" not in logs
    assert "REDACTED" in logs


def test_invalid_names_rejected(agent):
    with pytest.raises(ValueError):
        tool(agent, "describe_pod", namespace="payments", pod="x; rm -rf /")


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"items": []}', stderr="")


@pytest.fixture
def kubectl(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/kubectl")
    monkeypatch.setattr("subprocess.run", rec)
    return KubectlBackend(context="aks-prod"), rec


def test_kubectl_only_reads(kubectl):
    backend, rec = kubectl
    backend.get("pods", "payments")
    backend.logs("payments", "api-1", None, True, 9999)
    assert rec.calls[0][1:4] == ["get", "pods", "-n"]
    assert "--context" in rec.calls[0]
    assert "--previous" in rec.calls[1] and "--tail=500" in rec.calls[1]
    with pytest.raises(PermissionError):
        backend.get("secrets", "payments")
    with pytest.raises(PermissionError):
        backend._run(["delete", "pod", "x"])
    with pytest.raises(ValueError):
        backend.get("pods", "payments", "bad name")
