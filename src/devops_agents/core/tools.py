"""Tool definitions shared by every agent.

Each tool is a small, read-only Python function with a strict JSON schema.
The model chooses which tools to call; the code decides what each tool is
allowed to touch.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_RESULT_CHARS = 30_000


def object_schema(properties: dict[str, Any]) -> dict[str, Any]:
    """A strict object schema: every property required, nothing extra allowed."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def no_args_schema() -> dict[str, Any]:
    return object_schema({})


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]

    def to_api(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "strict": True,
        }

    def run(self, arguments: dict[str, Any]) -> str:
        """Run the handler and return a JSON string, capped in size."""
        result = self.handler(**arguments)
        text = json.dumps(result, indent=1, default=str, ensure_ascii=False)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n... [truncated]"
        return text
