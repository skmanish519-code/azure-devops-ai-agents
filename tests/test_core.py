from types import SimpleNamespace as NS

import pytest

from devops_agents.core.agent import Agent, AgentError, run_agent
from devops_agents.core.llm import Settings
from devops_agents.core.redact import MASK, redact_text
from devops_agents.core.tools import Tool, no_args_schema, object_schema


class EchoAgent(Agent):
    name = "echo"
    system_prompt = "test"

    def tools(self):
        def boom():
            raise RuntimeError("tool failed")

        return [
            Tool(
                "add",
                "add",
                object_schema({"a": {"type": "integer"}, "b": {"type": "integer"}}),
                lambda a, b: {"sum": a + b},
            ),
            Tool("boom", "fails", no_args_schema(), boom),
        ]


class FakeClient:
    """Returns queued responses and records every request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def tool_use(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def text(t):
    return NS(type="text", text=t)


def resp(content, stop):
    return NS(
        content=content,
        stop_reason=stop,
        model="test-model",
        usage=NS(input_tokens=10, output_tokens=5),
    )


def test_schema_is_strict():
    schema = object_schema({"x": {"type": "string"}})
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["x"]
    assert Tool("t", "d", schema, lambda x: x).to_api()["strict"] is True


def test_loop_runs_tools_and_returns_answer():
    client = FakeClient(
        [
            resp(
                [
                    NS(type="thinking", thinking=""),
                    tool_use("1", "add", {"a": 2, "b": 3}),
                    tool_use("2", "boom", {}),
                ],
                "tool_use",
            ),
            resp([text("The sum is 5.")], "end_turn"),
        ]
    )
    result = run_agent(EchoAgent(), "add", client, Settings(), log=lambda m: None)
    assert result.text == "The sum is 5."
    assert [c.name for c in result.tool_calls] == ["add", "boom"]
    assert result.tool_calls[1].is_error
    # both results go back in ONE user message, errors flagged
    results = client.requests[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["1", "2"]
    assert '"sum": 5' in results[0]["content"]
    assert results[1]["is_error"] is True
    assert result.input_tokens == 20


def test_request_uses_current_api_shape():
    client = FakeClient([resp([text("ok")], "end_turn")])
    run_agent(EchoAgent(), "hi", client, Settings(effort="medium"), log=lambda m: None)
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"] == {"effort": "medium"}
    assert req["fallbacks"] == "default"
    assert "temperature" not in req
    assert all(t["strict"] for t in req["tools"])


def test_unknown_tool_is_reported_to_model():
    client = FakeClient(
        [
            resp([tool_use("1", "rm_rf", {})], "tool_use"),
            resp([text("done")], "end_turn"),
        ]
    )
    result = run_agent(EchoAgent(), "x", client, Settings(), log=lambda m: None)
    assert result.tool_calls[0].is_error


def test_pause_turn_continues():
    client = FakeClient([resp([], "pause_turn"), resp([text("done")], "end_turn")])
    assert run_agent(EchoAgent(), "x", client, Settings(), log=lambda m: None).turns == 2


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_stop_reasons_raise(stop):
    client = FakeClient([resp([text("partial")], stop)])
    with pytest.raises(AgentError):
        run_agent(EchoAgent(), "x", client, Settings(), log=lambda m: None)


def test_turn_limit():
    client = FakeClient(
        [resp([tool_use(str(i), "add", {"a": 1, "b": 1})], "tool_use") for i in range(3)]
    )
    with pytest.raises(AgentError, match="turns"):
        run_agent(EchoAgent(), "x", client, Settings(max_turns=3), log=lambda m: None)


@pytest.mark.parametrize(
    "secret",
    [
        "Password=FAKE-demo-password-not-real",
        "client_secret: abcdef123456",
        "Authorization: Bearer abcdefghijklmnop",
        "DefaultEndpointsProtocol=https;AccountName=x;AccountKey=bm90LWEta2V5Cg==;",
        "token=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
    ],
)
def test_redaction(secret):
    out = redact_text(f"start {secret} end")
    assert MASK in out
    assert "Sup3r" not in out and "abcdef123456" not in out and "bm90LWEta2V5Cg" not in out


def test_settings_validate_effort():
    with pytest.raises(ValueError):
        Settings.from_env(effort="extreme")
