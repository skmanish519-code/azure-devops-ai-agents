"""A scripted stand-in for the Claude API, used by --demo and the tests.

It speaks the same shapes as the SDK (content blocks with `type`,
`stop_reason`, `usage`), so the real agent loop and the real tools run
unchanged. Only the reasoning is replaced: the agent's demo_step() picks the
tools and offline_report() writes the answer from their actual output.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from devops_agents.core.agent import Agent


@dataclass
class Block:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Response:
    content: list[Block]
    stop_reason: str
    model: str = "demo-scripted-model"
    usage: Usage = field(default_factory=Usage)


class _Messages:
    def __init__(self, agent: Agent, task: str) -> None:
        self._agent = agent
        self._task = task
        self._counter = 0

    def create(self, *, messages: list[dict[str, Any]], **_: Any) -> Response:
        results = self._collect_results(messages)
        calls = self._agent.demo_step(self._task, results)
        if calls:
            blocks = []
            for name, arguments in calls:
                self._counter += 1
                blocks.append(
                    Block(
                        type="tool_use",
                        id=f"toolu_demo_{self._counter}",
                        name=name,
                        input=arguments,
                    )
                )
            return Response(content=blocks, stop_reason="tool_use")
        report = self._agent.offline_report(self._task, results)
        return Response(content=[Block(type="text", text=report)], stop_reason="end_turn")

    @staticmethod
    def _collect_results(messages: list[dict[str, Any]]) -> dict[str, list[Any]]:
        """Map tool name -> list of parsed results, in call order."""
        names: dict[str, str] = {}
        results: dict[str, list[Any]] = {}
        for message in messages:
            content = message["content"]
            if isinstance(content, str):
                continue
            for block in content:
                if isinstance(block, Block) and block.type == "tool_use":
                    names[block.id] = block.name
                elif isinstance(block, dict) and block.get("type") == "tool_result":
                    name = names[block["tool_use_id"]]
                    raw = block["content"]
                    try:
                        value = json.loads(raw)
                    except ValueError:
                        value = {"error": raw}
                    results.setdefault(name, []).append(value)
        return results


class _Beta:
    def __init__(self, agent: Agent, task: str) -> None:
        self.messages = _Messages(agent, task)


class DemoClient:
    def __init__(self, agent: Agent, task: str) -> None:
        self.beta = _Beta(agent, task)
