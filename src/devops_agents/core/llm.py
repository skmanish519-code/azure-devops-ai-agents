"""Model settings and client construction."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

DEFAULT_MODEL = "claude-opus-5-5"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Settings:
    model: str = DEFAULT_MODEL
    effort: str = "high"
    max_tokens: int = 16_000
    max_turns: int = 15
    # Server-side refusal fallback: if a safety classifier declines, the API
    # re-runs the request on a suitable fallback model in the same call.
    use_fallbacks: bool = True

    @classmethod
    def from_env(cls, **overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "model": os.environ.get("DEVOPS_AGENTS_MODEL", DEFAULT_MODEL),
            "effort": os.environ.get("DEVOPS_AGENTS_EFFORT", "high"),
        }
        values.update({k: v for k, v in overrides.items() if v is not None})
        if values["effort"] not in EFFORT_LEVELS:
            raise ValueError(f"effort must be one of {', '.join(EFFORT_LEVELS)}")
        return cls(**values)

    def request_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
            # Cache the stable prefix (system prompt + tool definitions).
            "cache_control": {"type": "ephemeral"},
        }
        if self.use_fallbacks:
            options["betas"] = ["server-side-fallback-2026-07-01"]
            options["fallbacks"] = "default"
        return options


def make_client() -> Any:
    """Create the Anthropic client.

    Credentials are resolved by the SDK: ANTHROPIC_API_KEY (CI secret), or a
    profile from `ant auth login` on a workstation. Nothing is hard-coded.
    """
    import anthropic

    return anthropic.Anthropic()
