"""Parse `terraform show -json` output into simple objects."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from devops_agents.core.redact import MASK, redact

UNKNOWN = "(known after apply)"


def _action(actions: list[str]) -> str:
    if actions in (["delete", "create"], ["create", "delete"]):
        return "replace"
    return actions[0] if actions else "no-op"


def mask(value: Any, sensitive: Any, unknown: Any = None) -> Any:
    """Replace sensitive values with a mask and unknown values with a marker."""
    if sensitive is True:
        return MASK
    if unknown is True:
        return UNKNOWN
    if isinstance(value, dict):
        s = sensitive if isinstance(sensitive, dict) else {}
        u = unknown if isinstance(unknown, dict) else {}
        keys = set(value) | {k for k, v in u.items() if v is True}
        return {k: mask(value.get(k), s.get(k), u.get(k)) for k in sorted(keys)}
    if isinstance(value, list):
        s = sensitive if isinstance(sensitive, list) else []
        u = unknown if isinstance(unknown, list) else []
        return [
            mask(v, s[i] if i < len(s) else None, u[i] if i < len(u) else None)
            for i, v in enumerate(value)
        ]
    return value


@dataclass
class ResourceChange:
    address: str
    type: str
    name: str
    actions: list[str]
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    before_sensitive: Any = None
    after_sensitive: Any = None
    after_unknown: Any = None
    replace_paths: list[Any] = field(default_factory=list)

    @property
    def action(self) -> str:
        return _action(self.actions)

    @property
    def safe_before(self) -> Any:
        return redact(mask(self.before, self.before_sensitive)) if self.before else None

    @property
    def safe_after(self) -> Any:
        if self.after is None:
            return None
        return redact(mask(self.after, self.after_sensitive, self.after_unknown))

    def changed_attributes(self) -> list[str]:
        before = self.before or {}
        after = self.after or {}
        unknown = self.after_unknown if isinstance(self.after_unknown, dict) else {}
        keys = set(before) | set(after) | {k for k, v in unknown.items() if v}
        return sorted(k for k in keys if before.get(k) != after.get(k) or unknown.get(k) is True)

    @property
    def effective(self) -> dict[str, Any]:
        """Attributes after the change (or before, for a delete)."""
        return self.after if self.after is not None else (self.before or {})


@dataclass
class Plan:
    terraform_version: str
    changes: list[ResourceChange]

    @classmethod
    def load(cls, path: str | Path) -> Plan:
        return cls.parse(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Plan:
        if "resource_changes" not in data and "planned_values" not in data:
            raise ValueError("not a Terraform JSON plan (run `terraform show -json tfplan`)")
        changes = []
        for rc in data.get("resource_changes", []):
            if rc.get("mode") == "data":
                continue
            ch = rc.get("change", {})
            changes.append(
                ResourceChange(
                    address=rc["address"],
                    type=rc["type"],
                    name=rc.get("name", ""),
                    actions=ch.get("actions", ["no-op"]),
                    before=ch.get("before"),
                    after=ch.get("after"),
                    before_sensitive=ch.get("before_sensitive"),
                    after_sensitive=ch.get("after_sensitive"),
                    after_unknown=ch.get("after_unknown"),
                    replace_paths=ch.get("replace_paths") or [],
                )
            )
        return cls(terraform_version=data.get("terraform_version", "unknown"), changes=changes)

    def by_action(self, action: str) -> list[ResourceChange]:
        if action == "all":
            return [c for c in self.changes if c.action not in ("no-op", "read")]
        return [c for c in self.changes if c.action == action]

    def get(self, address: str) -> ResourceChange:
        for change in self.changes:
            if change.address == address:
                return change
        raise KeyError(f"no resource {address!r} in the plan")

    def summary(self) -> dict[str, Any]:
        counts = {"create": 0, "update": 0, "replace": 0, "delete": 0, "no-op": 0}
        types: dict[str, int] = {}
        for c in self.changes:
            counts[c.action] = counts.get(c.action, 0) + 1
            if c.action not in ("no-op", "read"):
                types[c.type] = types.get(c.type, 0) + 1
        return {
            "terraform_version": self.terraform_version,
            "counts": counts,
            "changed_resource_types": dict(sorted(types.items(), key=lambda kv: -kv[1])),
        }
