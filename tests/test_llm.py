"""Provider-neutral LLM layer: wire formats, parsing, validation, loop."""
import json
import pytest
import requests

from core_tools.llm import (
    AnthropicProvider, LLMError, OllamaProvider, ToolCall, Turn, get_provider,
    run_tool_loop, validate_arguments,
)
from tests.llm_fakes import ScriptedProvider

TOOL = {"name": "get_schedule_data", "description": "d", "input_schema": {
    "type": "object", "properties": {"project_id": {"type": "string"}}, "required": ["project_id"]}}
ALERT = {"name": "send_slack_alert", "description": "d", "input_schema": {
    "type": "object",
    "properties": {"message": {"type": "string"},
                   "severity": {"type": "string", "enum": ["LOW", "HIGH"]}},
    "required": ["message", "severity"]}}


class TestFactory:
    @pytest.mark.parametrize("spec,cls,model", [
        ("anthropic:claude-sonnet-4-6", AnthropicProvider, "claude-sonnet-4-6"),
        ("claude-opus-4-7", AnthropicProvider, "claude-opus-4-7"),
        ("ollama:qwen2.5:7b", OllamaProvider, "qwen2.5:7b"),
    ])
    def test_specs(self, spec, cls, model):
        p = get_provider(spec)
        assert isinstance(p, cls) and p.model == model

    def test_unknown_spec(self):
        with pytest.raises(ValueError):
            get_provider("gpt-whatever")


class TestValidation:
    @pytest.mark.parametrize("args,err", [
        ({"project_id": "PRJ-001"}, None),
        ({}, "missing required"),
        ({"project_id": "PRJ-001", "extra": 1}, "unknown argument"),
        ({"project_id": 1}, "must be string"),
    ])
    def test_schema(self, args, err):
        result = validate_arguments(TOOL, args)
        assert (result is None) if err is None else (err in result)

    def test_enum(self):
        assert "must be one of" in validate_arguments(ALERT, {"message": "m", "severity": "SEVERE"})


class TestAnthropicWireFormat:
    def test_parallel_tool_results_share_one_user_message(self):
        a, b = ToolCall("1", "x", {}), ToolCall("2", "y", {})
        turns = [Turn.user("hi"), Turn("assistant", tool_calls=[a, b]),
                 Turn.tool_result(a, "r1"), Turn.tool_result(b, "r2", is_error=True)]
        msgs = AnthropicProvider("claude-sonnet-4-6", client=object())._messages(turns)
        assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
        assert [blk["tool_use_id"] for blk in msgs[2]["content"]] == ["1", "2"]
        assert msgs[2]["content"][1]["is_error"] is True

    def test_own_raw_content_is_replayed_verbatim(self):
        raw = [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "x"}]
        turn = Turn("assistant", text="x", raw=raw, raw_provider="anthropic")
        msgs = AnthropicProvider("m", client=object())._messages([Turn.user("q"), turn])
        assert msgs[1]["content"] is raw

    def test_foreign_raw_content_is_rebuilt(self):
        turn = Turn("assistant", text="x", tool_calls=[ToolCall("1", "t", {"a": 1})],
                    raw={"role": "assistant"}, raw_provider="ollama")
        content = AnthropicProvider("m", client=object())._messages([Turn.user("q"), turn])[1]["content"]
        assert content == [{"type": "text", "text": "x"},
                           {"type": "tool_use", "id": "1", "name": "t", "input": {"a": 1}}]

    def test_unknown_model_cost_is_none(self):
        from core_tools.llm import Usage
        assert AnthropicProvider("claude-future", client=object()).cost_usd(Usage(1, 1)) is None


class FakeResponse:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._data


class TestOllama:
    def _complete(self, monkeypatch, data, tools=(TOOL,), status=200):
        sent = {}

        def post(url, json, timeout):
            sent.update(url=url, body=json)
            return FakeResponse(data, status)
        monkeypatch.setattr(requests, "post", post)
        p = OllamaProvider("qwen2.5:7b", base_url="http://h:1")
        return p.complete(system="sys", turns=[Turn.user("q")], tools=list(tools), max_tokens=100), sent

    def test_request_shape(self, monkeypatch):
        _, sent = self._complete(monkeypatch, {"message": {"content": "hi"}, "done_reason": "stop"})
        body = sent["body"]
        assert sent["url"] == "http://h:1/api/chat" and body["stream"] is False
        assert body["messages"][0] == {"role": "system", "content": "sys"}
        assert body["tools"][0]["function"]["parameters"] == TOOL["input_schema"]
        assert body["options"]["temperature"] == 0

    def test_native_tool_calls(self, monkeypatch):
        resp, _ = self._complete(monkeypatch, {
            "message": {"content": "", "tool_calls": [
                {"function": {"name": "get_schedule_data", "arguments": {"project_id": "PRJ-001"}}}]},
            "prompt_eval_count": 50, "eval_count": 7})
        assert resp.stop_reason == "tool_use"
        assert resp.tool_calls[0].arguments == {"project_id": "PRJ-001"}
        assert (resp.usage.input_tokens, resp.usage.output_tokens) == (50, 7)

    def test_tool_call_written_as_text_is_recovered(self, monkeypatch):
        text = 'Sure: {"name": "get_schedule_data", "arguments": {"project_id": "PRJ-002"}}'
        resp, _ = self._complete(monkeypatch, {"message": {"content": text}})
        assert resp.stop_reason == "tool_use" and resp.recovered_text_tool_calls == 1
        assert resp.tool_calls[0].arguments == {"project_id": "PRJ-002"}

    def test_plain_json_answer_is_not_mistaken_for_tool_call(self, monkeypatch):
        resp, _ = self._complete(monkeypatch, {"message": {"content": '{"severity": "LOW"}'}})
        assert resp.stop_reason == "end_turn" and resp.tool_calls == []

    def test_length_stop(self, monkeypatch):
        resp, _ = self._complete(monkeypatch, {"message": {"content": "abc"}, "done_reason": "length"})
        assert resp.stop_reason == "max_tokens"

    def test_server_down(self, monkeypatch):
        def post(*a, **k):
            raise requests.ConnectionError()
        monkeypatch.setattr(requests, "post", post)
        with pytest.raises(LLMError, match="ollama serve"):
            OllamaProvider("m", base_url="http://h:1").complete(system="s", turns=[], tools=[], max_tokens=1)

    def test_tool_results_use_tool_role(self):
        call = ToolCall("c", "get_schedule_data", {"project_id": "P"})
        msgs = OllamaProvider("m")._messages("s", [Turn.user("q"), Turn("assistant", tool_calls=[call]),
                                                   Turn.tool_result(call, "boom", is_error=True)])
        assert msgs[2]["tool_calls"][0]["function"]["name"] == "get_schedule_data"
        assert msgs[3] == {"role": "tool", "content": "ERROR: boom", "tool_name": "get_schedule_data"}


class TestLoop:
    def _loop(self, provider, executed, **kw):
        def execute(call):
            executed.append(call.name)
            return "result", False
        return run_tool_loop(provider, system="s", user_message="u", tools=[TOOL, ALERT],
                             execute=execute, **kw)

    def test_invalid_calls_are_counted_and_not_executed(self):
        executed = []
        p = ScriptedProvider([("get_schedule_data", {}), ("no_such_tool", {})], "done")
        r = self._loop(p, executed)
        assert executed == [] and r.invalid_tool_calls == 2
        assert all(t.is_error for t in p.calls[1]["turns"][-2:])

    def test_repeated_identical_calls_are_capped(self):
        executed = []
        same = [("get_schedule_data", {"project_id": "PRJ-001"})]
        r = self._loop(ScriptedProvider(same, same, same, "done"), executed)
        assert executed == ["get_schedule_data"] * 2 and r.trace[-1].error == "repeated call"

    def test_max_iterations(self):
        r = self._loop(ScriptedProvider([("get_schedule_data", {"project_id": "P"})]), [], max_iterations=3)
        assert r.stop_reason == "max_iterations" and r.iterations == 3


# ---------------------------------------------------------------- claude-cli provider

def test_claude_cli_provider_parses_json_result(monkeypatch):
    import subprocess
    from core_tools.llm import ClaudeCLIProvider, Turn, get_provider

    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["input"], seen["env"] = args, kw["input"], kw["env"]
        out = '{"is_error": false, "result": "{\\"correctness\\": 1}", "usage": {"input_tokens": 12, "output_tokens": 5}}'
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    provider = get_provider("claude-cli:sonnet")
    assert isinstance(provider, ClaudeCLIProvider)
    resp = provider.complete(system="", turns=[Turn.user("grade this")], tools=[], max_tokens=100)
    assert resp.text == '{"correctness": 1}'
    assert resp.usage.input_tokens == 12 and provider.cost_usd(resp.usage) == 0.0
    assert seen["input"] == "grade this"
    assert ["--tools", ""] == seen["args"][seen["args"].index("--tools"):][:2]   # no tool use
    assert "ANTHROPIC_API_KEY" not in seen["env"]                                # subscription, not API billing


def test_claude_cli_provider_reports_errors(monkeypatch):
    import subprocess
    import pytest
    from core_tools.llm import ClaudeCLIProvider, LLMError, Turn

    provider = ClaudeCLIProvider("sonnet", binary="claude")
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(
        args, 1, stdout='{"is_error": true, "result": "Failed to authenticate"}', stderr=""))
    with pytest.raises(LLMError, match="authenticate"):
        provider.complete(system="", turns=[Turn.user("x")], tools=[], max_tokens=10)


def test_claude_cli_provider_emulates_tool_calls(monkeypatch):
    """Tool use goes through text: schemas in the system prompt, <tool_call> blocks parsed back."""
    import json
    import subprocess
    from core_tools.llm import ClaudeCLIProvider, ToolCall, Turn, run_tool_loop

    tools = [{"name": "get_schedule_data", "description": "schedule",
              "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                               "required": ["project_id"]}}]
    replies = iter([
        'Checking.\n<tool_call>{"name": "get_schedule_data", "arguments": {"project_id": "PRJ-001"}}</tool_call>'
        '\n<tool_call>{"name": "nope", "arguments": {}}</tool_call>',
        "PRJ-001 is on track.",
    ])
    prompts = []

    def fake_run(args, **kw):
        prompts.append((args[args.index("--system-prompt") + 1], kw["input"]))
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(
            {"is_error": False, "result": next(replies), "usage": {}}), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    executed: list[ToolCall] = []
    result = run_tool_loop(ClaudeCLIProvider("sonnet", binary="claude"), system="You analyse projects.",
                           user_message="How is PRJ-001?", tools=tools,
                           execute=lambda c: (executed.append(c) or '{"ok": true}', False))
    assert result.final_text == "PRJ-001 is on track."
    assert [c.arguments for c in executed] == [{"project_id": "PRJ-001"}]
    assert result.invalid_tool_calls == 1                      # unknown tool is counted, not executed
    system, second_prompt = prompts[1]
    assert "get_schedule_data" in system and "<tool_call>" in system
    assert "[TOOL RESULT get_schedule_data OK]" in second_prompt and second_prompt.endswith("[ASSISTANT]")
