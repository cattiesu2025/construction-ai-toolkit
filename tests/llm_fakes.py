"""Fakes for testing LLM loops without network calls."""
from types import SimpleNamespace

from core_tools.llm import LLMResponse, ToolCall, Turn, Usage


class ScriptedProvider:
    """Returns pre-scripted responses; records what it was sent."""
    name = "fake"
    model = "scripted"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    def complete(self, *, system, turns, tools, max_tokens, json_mode=False):
        self.calls.append({"system": system, "turns": list(turns), "tools": tools, "json_mode": json_mode})
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, str):
            return LLMResponse(step, [], "end_turn", Usage(10, 5), Turn("assistant", text=step), 0.01)
        calls = [ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(step)]
        return LLMResponse("", calls, "tool_use", Usage(10, 5),
                           Turn("assistant", tool_calls=calls), 0.01)

    def cost_usd(self, usage):
        return 0.0


def claude_message(*blocks, stop="end_turn", usage=(100, 50, 0, 0)):
    """A minimal stand-in for an anthropic Message object."""
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop,
        usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1],
                              cache_read_input_tokens=usage[2], cache_creation_input_tokens=usage[3]),
    )


def text_block(text):
    return SimpleNamespace(type="text", text=text)


def tool_use_block(name, args, id_="tu_1"):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=id_)


def fake_anthropic_client(*responses):
    client = SimpleNamespace(messages=SimpleNamespace())
    queue = list(responses)
    sent = []

    def create(**kwargs):
        sent.append(kwargs)
        return queue.pop(0) if len(queue) > 1 else queue[0]
    client.messages.create = create
    client.sent = sent
    return client
