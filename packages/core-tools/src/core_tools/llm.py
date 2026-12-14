"""Provider-neutral LLM layer: one tool-use loop, Claude or a self-hosted model.

    provider = get_provider("anthropic:claude-sonnet-4-6")   # Claude via Anthropic SDK
    provider = get_provider("ollama:qwen2.5:7b")             # local model via Ollama

The conversation is kept as provider-neutral `Turn`s; each provider converts it
to its own wire format. An assistant turn also keeps the provider's raw content
(`raw`), which the same provider replays verbatim — required for Claude, whose
thinking blocks must be passed back unchanged.

Tools are declared once in Anthropic-style JSON schema form
({"name", "description", "input_schema"}) and converted per provider.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol

import requests

StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "other"]


class LLMError(RuntimeError):
    """Provider unreachable or returned an unusable response."""


# ---------------------------------------------------------------- neutral types

@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __iadd__(self, other: "Usage") -> "Usage":
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens
        return self


@dataclass
class Turn:
    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)   # assistant
    tool_call_id: str | None = None                             # tool
    tool_name: str | None = None                                # tool
    is_error: bool = False                                      # tool
    raw: Any = None                                             # assistant, provider-native
    raw_provider: str | None = None

    @classmethod
    def user(cls, text: str) -> "Turn":
        return cls(role="user", text=text)

    @classmethod
    def tool_result(cls, call: ToolCall, content: str, is_error: bool = False) -> "Turn":
        return cls(role="tool", text=content, tool_call_id=call.id, tool_name=call.name, is_error=is_error)


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: StopReason
    usage: Usage
    assistant_turn: Turn
    latency_s: float
    recovered_text_tool_calls: int = 0  # tool calls parsed out of plain text (local models)


class LLMProvider(Protocol):
    name: str
    model: str

    def complete(self, *, system: str, turns: list[Turn], tools: list[dict], max_tokens: int,
                 json_mode: bool = False) -> LLMResponse: ...

    def cost_usd(self, usage: Usage) -> float | None: ...


# ---------------------------------------------------------------- Claude

# $ per 1M tokens: input, output, cache read, cache write (5-min TTL)
_CLAUDE_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-4-7": (5.0, 25.0, 0.50, 6.25),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
    "claude-haiku-4-5": (1.0, 5.0, 0.10, 1.25),
}


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, client: Any = None):
        self.model = model
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import anthropic  # imported lazily: local-only deployments needn't configure it
            self._client = anthropic.Anthropic()  # ANTHROPIC_API_KEY / ant auth profile
        return self._client

    def _messages(self, turns: list[Turn]) -> list[dict]:
        out: list[dict] = []
        for t in turns:
            if t.role == "user":
                out.append({"role": "user", "content": t.text})
            elif t.role == "assistant":
                if t.raw is not None and t.raw_provider == self.name:
                    content = t.raw  # replay verbatim (keeps thinking blocks valid)
                else:
                    content = ([{"type": "text", "text": t.text}] if t.text else []) + [
                        {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                        for c in t.tool_calls
                    ]
                out.append({"role": "assistant", "content": content})
            else:  # tool results: all results of one step go in ONE user message
                block = {"type": "tool_result", "tool_use_id": t.tool_call_id, "content": t.text}
                if t.is_error:
                    block["is_error"] = True
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    def complete(self, *, system: str, turns: list[Turn], tools: list[dict], max_tokens: int,
                 json_mode: bool = False) -> LLMResponse:
        # json_mode is a hint for providers that support constrained decoding; Claude
        # follows a JSON-only instruction reliably and callers validate the result anyway.
        start = time.perf_counter()
        kwargs: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens,
                                  "messages": self._messages(turns)}
        if system:
            kwargs["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        if tools:
            kwargs["tools"] = tools
        response = self.client.messages.create(**kwargs)
        latency = time.perf_counter() - start

        text = "".join(b.text for b in response.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"]
        stop = {
            "end_turn": "end_turn", "tool_use": "tool_use",
            "max_tokens": "max_tokens", "refusal": "refusal",
        }.get(response.stop_reason, "other")
        u = response.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        turn = Turn(role="assistant", text=text, tool_calls=calls, raw=response.content, raw_provider=self.name)
        return LLMResponse(text, calls, stop, usage, turn, latency)

    def cost_usd(self, usage: Usage) -> float | None:
        prices = _CLAUDE_PRICES.get(self.model)
        if prices is None:
            return None
        p_in, p_out, p_read, p_write = prices
        return round((usage.input_tokens * p_in + usage.output_tokens * p_out
                      + usage.cache_read_tokens * p_read + usage.cache_write_tokens * p_write) / 1e6, 5)


# ---------------------------------------------------------------- Ollama (self-hosted)

_TEXT_TOOL_CALL = re.compile(r"\{.*\}", re.DOTALL)


class OllamaProvider:
    """Self-hosted model through Ollama's native /api/chat endpoint.

    Data never leaves the machine; cost is reported as 0 (hardware not priced).
    """
    name = "ollama"

    def __init__(self, model: str, base_url: str | None = None, num_ctx: int | None = None,
                 timeout_s: float = 900):
        self.model = model
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
        self.num_ctx = num_ctx or int(os.getenv("OLLAMA_NUM_CTX", "16384"))
        self.timeout_s = timeout_s

    @staticmethod
    def _tools(tools: list[dict]) -> list[dict]:
        return [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
        }} for t in tools]

    def _messages(self, system: str, turns: list[Turn]) -> list[dict]:
        out: list[dict] = [{"role": "system", "content": system}]
        for t in turns:
            if t.role == "user":
                out.append({"role": "user", "content": t.text})
            elif t.role == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": t.text}
                if t.tool_calls:
                    msg["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}}
                                         for c in t.tool_calls]
                out.append(msg)
            else:
                content = f"ERROR: {t.text}" if t.is_error else t.text
                out.append({"role": "tool", "content": content, "tool_name": t.tool_name})
        return out

    def complete(self, *, system: str, turns: list[Turn], tools: list[dict], max_tokens: int,
                 json_mode: bool = False) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": self._messages(system, turns),
            "tools": self._tools(tools),
            "stream": False,
            "options": {"temperature": 0, "num_ctx": self.num_ctx, "num_predict": max_tokens},
        }
        if json_mode:
            body["format"] = "json"  # constrained decoding: output must parse as JSON
        start = time.perf_counter()
        try:
            resp = requests.post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout_s)
        except requests.ConnectionError as exc:
            raise LLMError(f"Ollama not reachable at {self.base_url} — is `ollama serve` running?") from exc
        if resp.status_code != 200:
            raise LLMError(f"Ollama error {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        latency = time.perf_counter() - start

        msg = data.get("message", {})
        text = msg.get("content") or ""
        calls = [
            ToolCall(f"call_{uuid.uuid4().hex[:8]}", tc["function"]["name"], _as_dict(tc["function"].get("arguments")))
            for tc in msg.get("tool_calls") or []
        ]
        recovered = 0
        if not calls and tools:
            # Small models sometimes write the call as JSON text instead of a tool call.
            parsed = _parse_text_tool_call(text, {t["name"] for t in tools})
            if parsed:
                calls, text, recovered = [parsed], "", 1

        if calls:
            stop: StopReason = "tool_use"
        elif data.get("done_reason") == "length":
            stop = "max_tokens"
        else:
            stop = "end_turn"
        usage = Usage(input_tokens=data.get("prompt_eval_count", 0) or 0,
                      output_tokens=data.get("eval_count", 0) or 0)
        turn = Turn(role="assistant", text=text, tool_calls=calls, raw=msg, raw_provider=self.name)
        return LLMResponse(text, calls, stop, usage, turn, latency, recovered)

    def cost_usd(self, usage: Usage) -> float | None:
        return 0.0


def _as_dict(arguments: Any) -> dict[str, Any]:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            value = json.loads(arguments)
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _parse_text_tool_call(text: str, tool_names: set[str]) -> ToolCall | None:
    match = _TEXT_TOOL_CALL.search(text or "")
    if not match:
        return None
    try:
        obj = json.loads(match.group())
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    fn = obj.get("function")
    if isinstance(fn, dict):
        name, args = fn.get("name"), fn.get("arguments", {})
    else:
        name, args = obj.get("name"), obj.get("arguments", obj.get("parameters", {}))
    if name in tool_names:
        return ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, _as_dict(args))
    return None


# ---------------------------------------------------------------- argument validation

def validate_arguments(tool: dict, arguments: dict[str, Any]) -> str | None:
    """Check a tool call against its input_schema (the subset our tools use).

    Returns an error message for the model, or None if valid. Catches the
    usual small-model mistakes: missing/unknown keys, wrong types, bad enums.
    """
    schema = tool.get("input_schema", {})
    props: dict[str, dict] = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if k not in arguments]
    if missing:
        return f"missing required argument(s): {', '.join(missing)}"
    unknown = [k for k in arguments if k not in props]
    if unknown:
        return f"unknown argument(s): {', '.join(unknown)}; expected: {', '.join(props)}"
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
    for key, value in arguments.items():
        spec = props[key]
        expected = types.get(spec.get("type", ""))
        if expected and not isinstance(value, expected):
            return f"argument {key!r} must be {spec['type']}, got {type(value).__name__}"
        if "enum" in spec and value not in spec["enum"]:
            return f"argument {key!r} must be one of {spec['enum']}, got {value!r}"
    return None


# ---------------------------------------------------------------- tool-use loop

@dataclass
class ToolStep:
    name: str
    arguments: dict[str, Any]
    ok: bool
    error: str | None = None


@dataclass
class LoopResult:
    final_text: str
    stop_reason: StopReason | Literal["max_iterations"]
    iterations: int
    usage: Usage
    cost_usd: float | None
    elapsed_s: float
    llm_latency_s: float
    trace: list[ToolStep]
    invalid_tool_calls: int        # schema violations / unknown tools
    recovered_text_tool_calls: int  # local-model calls parsed from plain text


def run_tool_loop(
    provider: LLMProvider,
    *,
    system: str,
    user_message: str,
    tools: list[dict],
    execute: Callable[[ToolCall], tuple[str, bool]],
    max_iterations: int = 10,
    max_tokens: int = 4096,
    max_identical_calls: int = 2,
) -> LoopResult:
    """Drive request -> tool calls -> results until the model stops.

    `execute(call)` returns (content, is_error); it is only called for calls
    that name a known tool and pass schema validation.
    """
    tool_index = {t["name"]: t for t in tools}
    turns = [Turn.user(user_message)]
    usage = Usage()
    trace: list[ToolStep] = []
    seen: dict[str, int] = {}
    invalid = recovered = 0
    llm_latency = 0.0
    start = time.perf_counter()

    def done(text: str, stop, iterations: int) -> LoopResult:
        return LoopResult(text, stop, iterations, usage, provider.cost_usd(usage),
                          round(time.perf_counter() - start, 2), round(llm_latency, 2),
                          trace, invalid, recovered)

    for iteration in range(1, max_iterations + 1):
        resp = provider.complete(system=system, turns=turns, tools=tools, max_tokens=max_tokens)
        usage += resp.usage
        llm_latency += resp.latency_s
        recovered += resp.recovered_text_tool_calls
        turns.append(resp.assistant_turn)

        if resp.stop_reason != "tool_use":
            return done(resp.text, resp.stop_reason, iteration)

        for call in resp.tool_calls:
            tool = tool_index.get(call.name)
            error = f"unknown tool {call.name!r}" if tool is None else validate_arguments(tool, call.arguments)
            if error:
                invalid += 1
                trace.append(ToolStep(call.name, call.arguments, ok=False, error=error))
                turns.append(Turn.tool_result(call, f"Invalid tool call: {error}", is_error=True))
                continue
            key = f"{call.name}:{json.dumps(call.arguments, sort_keys=True)}"
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > max_identical_calls:
                trace.append(ToolStep(call.name, call.arguments, ok=False, error="repeated call"))
                turns.append(Turn.tool_result(
                    call, "Error: repeated identical tool call — proceed with the data you have", is_error=True))
                continue
            content, is_error = execute(call)
            trace.append(ToolStep(call.name, call.arguments, ok=not is_error, error=content if is_error else None))
            turns.append(Turn.tool_result(call, content, is_error=is_error))

    return done("", "max_iterations", max_iterations)


# ---------------------------------------------------------------- Claude Code CLI

_CLI_TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)

_CLI_TOOL_PROTOCOL = """

# Tools
You can call the tools listed below. To call tools, reply with one or more blocks, each exactly:
<tool_call>{{"name": "<tool name>", "arguments": {{...}}}}</tool_call>
and nothing after the last block. The results come back in the next message as [TOOL RESULT] sections.
When you need no more tools, reply with your final answer as plain text and no <tool_call> block.

Available tools (JSON Schema for arguments):
{tools}"""


class ClaudeCLIProvider:
    """Completions through the local `claude --print` CLI.

    Uses the Claude subscription the CLI is logged in with, not API billing. The
    CLI cannot hand tool calls back to a caller, so tool use is emulated in text:
    the tool schemas go into the system prompt, the conversation so far is sent
    as a transcript, and <tool_call>{...}</tool_call> blocks in the reply are
    parsed into ToolCalls. Native tool use (the API) can behave differently, so
    results with tools are labelled as emulated. The CLI's own built-in tools and
    MCP servers are disabled and it runs in an empty directory.
    """

    name = "claude-cli"

    def __init__(self, model: str, binary: str | None = None, timeout_s: float = 300):
        self.model = model
        self.binary = binary or os.getenv("CLAUDE_CLI_BIN") or shutil.which("claude") \
            or os.path.expanduser("~/.local/bin/claude")
        self.timeout_s = timeout_s

    @staticmethod
    def _transcript(turns: list[Turn]) -> str:
        parts = []
        for t in turns:
            if t.role == "user":
                parts.append(f"[USER]\n{t.text}")
            elif t.role == "assistant":
                calls = "".join(
                    f"\n<tool_call>{json.dumps({'name': c.name, 'arguments': c.arguments})}</tool_call>"
                    for c in t.tool_calls)
                parts.append(f"[ASSISTANT]\n{t.text}{calls}")
            else:
                status = "ERROR" if t.is_error else "OK"
                parts.append(f"[TOOL RESULT {t.tool_name} {status}]\n{t.text}")
        parts.append("[ASSISTANT]")
        return "\n\n".join(parts)

    def _run(self, system: str, prompt: str) -> dict:
        args = [self.binary, "--print", "--output-format", "json", "--model", self.model,
                "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                "--no-session-persistence", "--system-prompt", system]
        # A nested CLI started from inside a Claude Code session must not inherit its session.
        env = {k: v for k, v in os.environ.items()
               if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "ANTHROPIC_API_KEY")}
        with tempfile.TemporaryDirectory() as cwd:
            try:
                proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                      cwd=cwd, env=env, timeout=self.timeout_s)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise LLMError(f"claude CLI failed: {exc}") from exc
        if proc.returncode != 0:
            raise LLMError(f"claude CLI exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:300]}")
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise LLMError(f"claude CLI returned non-JSON output: {proc.stdout[:200]}") from exc
        if out.get("is_error"):
            raise LLMError(f"claude CLI error: {str(out.get('result', ''))[:300]}")
        return out

    def complete(self, *, system: str, turns: list[Turn], tools: list[dict], max_tokens: int,
                 json_mode: bool = False) -> LLMResponse:
        system = system or "You are a careful evaluator. Follow the instructions exactly."
        if tools:
            specs = "\n".join(json.dumps({"name": t["name"], "description": t["description"],
                                          "arguments": t["input_schema"]}) for t in tools)
            system += _CLI_TOOL_PROTOCOL.format(tools=specs)
        if len(turns) == 1 and turns[0].role == "user" and not tools:
            prompt = turns[0].text
        else:
            prompt = self._transcript(turns)

        started = time.monotonic()
        out = self._run(system, prompt)
        text = str(out.get("result", ""))
        calls: list[ToolCall] = []
        if tools:
            names = {t["name"] for t in tools}
            for block in _CLI_TOOL_CALL.findall(text):
                parsed = _parse_text_tool_call(block, names)
                if parsed is None:  # unknown tool name: let the loop count it as invalid
                    try:
                        obj = json.loads(block)
                        parsed = ToolCall(f"call_{uuid.uuid4().hex[:8]}", str(obj.get("name")),
                                          _as_dict(obj.get("arguments", {})))
                    except (json.JSONDecodeError, AttributeError):
                        continue
                calls.append(parsed)
            if calls:
                text = _CLI_TOOL_CALL.sub("", text).strip()

        u = out.get("usage") or {}
        usage = Usage(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
                      cache_read_tokens=u.get("cache_read_input_tokens", 0),
                      cache_write_tokens=u.get("cache_creation_input_tokens", 0))
        stop: StopReason = "tool_use" if calls else "end_turn"
        return LLMResponse(text=text, tool_calls=calls, stop_reason=stop, usage=usage,
                           assistant_turn=Turn(role="assistant", text=text, tool_calls=calls,
                                               raw_provider=self.name),
                           latency_s=time.monotonic() - started)

    def cost_usd(self, usage: Usage) -> float | None:
        return 0.0  # covered by the CLI's subscription, not billed per token


# ---------------------------------------------------------------- factory

def get_provider(spec: str) -> LLMProvider:
    """'anthropic:<model>', 'ollama:<model>', 'claude-cli:<model>' or a bare 'claude-*' model id."""
    provider, _, model = spec.partition(":")
    if provider == "anthropic" and model:
        return AnthropicProvider(model)
    if provider == "ollama" and model:
        return OllamaProvider(model)
    if provider == "claude-cli" and model:
        return ClaudeCLIProvider(model)
    if spec.startswith("claude-"):
        return AnthropicProvider(spec)
    raise ValueError(f"Unknown model spec {spec!r}; use 'anthropic:<model>', 'ollama:<model>' or 'claude-cli:<model>'")
