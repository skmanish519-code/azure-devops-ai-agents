"""Where cluster data comes from: live kubectl (read-only) or saved fixtures.

Both return the same `kubectl ... -o json` shapes, so all parsing and
diagnosis code is shared and tested against the fixtures.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Protocol

ALLOWED_KINDS = {"pods", "events", "deployments", "replicasets", "nodes"}
_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


def validate_name(value: str, what: str) -> str:
    if not _NAME.fullmatch(value or ""):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


class KubeBackend(Protocol):
    def get(self, kind: str, namespace: str | None, name: str | None = None) -> dict[str, Any]: ...

    def logs(
        self, namespace: str, pod: str, container: str | None, previous: bool, tail: int
    ) -> str: ...


class KubectlBackend:
    """Runs only `kubectl get` and `kubectl logs`, never through a shell.

    Give it a kubeconfig bound to a read-only identity (for example the AKS
    built-in "Azure Kubernetes Service RBAC Reader" role); this class is the
    second line of defence, not the first.
    """

    def __init__(self, context: str | None = None, kubectl: str = "kubectl", timeout: int = 30):
        path = shutil.which(kubectl)
        if path is None:
            raise RuntimeError("kubectl not found on PATH")
        self.kubectl = path
        self.context = context
        self.timeout = timeout

    def _run(self, args: list[str]) -> str:
        if args[0] not in ("get", "logs"):
            raise PermissionError(f"kubectl {args[0]} is not allowed (read-only agent)")
        cmd = [self.kubectl, *args, "--request-timeout=20s"]
        if self.context:
            cmd += ["--context", self.context]
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=self.timeout, check=False
        )
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip()[:500] or f"kubectl exited {done.returncode}")
        return done.stdout

    def get(self, kind: str, namespace: str | None, name: str | None = None) -> dict[str, Any]:
        if kind not in ALLOWED_KINDS:
            raise PermissionError(f"kind {kind!r} is not allowed")
        args = ["get", kind]
        if name:
            args.append(validate_name(name, "name"))
        if namespace and kind != "nodes":
            args += ["-n", validate_name(namespace, "namespace")]
        return json.loads(self._run([*args, "-o", "json"]))

    def logs(
        self, namespace: str, pod: str, container: str | None, previous: bool, tail: int
    ) -> str:
        args = [
            "logs",
            validate_name(pod, "pod"),
            "-n",
            validate_name(namespace, "namespace"),
            f"--tail={max(1, min(tail, 500))}",
        ]
        if container:
            args += ["-c", validate_name(container, "container")]
        if previous:
            args.append("--previous")
        return self._run(args)


class FixtureBackend:
    """Reads saved `kubectl -o json` output from a folder (demo and tests)."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def get(self, kind: str, namespace: str | None, name: str | None = None) -> dict[str, Any]:
        if kind not in ALLOWED_KINDS:
            raise PermissionError(f"kind {kind!r} is not allowed")
        path = self.folder / f"{kind}.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"items": []}
        items = data.get("items", [])
        if namespace and kind != "nodes":
            items = [
                i
                for i in items
                if (i.get("metadata", {}).get("namespace") or namespace) == namespace
            ]
        if name:
            for item in items:
                if item.get("metadata", {}).get("name") == name:
                    return item
            raise LookupError(f'{kind} "{name}" not found')
        return {"items": items}

    def logs(
        self, namespace: str, pod: str, container: str | None, previous: bool, tail: int
    ) -> str:
        validate_name(pod, "pod")
        suffix = ".previous.log" if previous else ".log"
        path = self.folder / "logs" / f"{pod}{suffix}"
        if not path.exists():
            raise LookupError(f"no {'previous ' if previous else ''}logs for {pod}")
        lines = path.read_text(encoding="utf-8").splitlines()
        return "\n".join(lines[-max(1, min(tail, 500)) :])
