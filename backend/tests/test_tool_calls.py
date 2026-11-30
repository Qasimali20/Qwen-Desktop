"""Tool calls the model leaves as invalid JSON (usually cut off by the output limit) must not break the chat."""
import asyncio
import json

import pytest

from app.chat import ChatService
from app.tools import ToolContext, broken_call_note, run_tool, truncated_call, valid_arguments

CUT_OFF = '{"code": "import openpyxl\\nrows = [\\"unfinished'


@pytest.mark.parametrize("raw, valid", [
    ('{"code": "print(1)"}', True),
    ("", True),                 # no arguments
    (CUT_OFF, False),
    ("[1, 2]", False),          # valid JSON but not an object
])
def test_valid_arguments(raw, valid):
    assert valid_arguments(raw) is valid


def test_history_never_replays_a_broken_call():
    msg = {"content": "", "blocks": [
        {"type": "text", "text": "Let me build it."},
        {"type": "tool", "call_id": "c0", "name": "run_python", "arguments": '{"code": "print(1)"}',
         "result": "1", "ok": True},
        {"type": "tool", "call_id": "c1", "name": "run_python", "arguments": CUT_OFF,
         "result": truncated_call("run_python", 16384, 73_612), "ok": False},
        {"type": "text", "text": "I'll do it in parts."},
    ]}
    out = ChatService._assistant_messages(msg)
    assert out[0]["tool_calls"][0]["function"]["arguments"] == '{"code": "print(1)"}'
    assert out[1] == {"role": "tool", "tool_call_id": "c0", "content": "1"}
    assert out[2] == {"role": "assistant", "content": broken_call_note("run_python") + "I'll do it in parts."}
    for m in out:                                   # whatever is replayed parses
        for c in m.get("tool_calls") or ():
            json.loads(c["function"]["arguments"])


def test_truncation_message_tells_the_model_what_to_do():
    text = truncated_call("run_python", 16384, 73_612)
    assert text.startswith("Error:") and "16,384-token" in text and "not run" in text
    assert "73,612 characters" in text and "under about 24,000 characters" in text


def test_invalid_arguments_are_reported_not_raised():
    result, ok, _ = asyncio.run(run_tool(ToolContext.__new__(ToolContext), "run_python", CUT_OFF))
    assert not ok and result.startswith("Error: invalid arguments")


@pytest.mark.parametrize("used, server_says, expected", [(300, "tool_calls", "length"), (120, "tool_calls", "tool_calls")])
def test_a_reply_that_used_its_whole_budget_counts_as_cut_off(used, server_says, expected):
    from app.config import ChatModel
    from app.llm import LLMClient, StreamEvent

    async def fake_stream(*_a):
        yield StreamEvent("finish", finish_reason=server_says, usage={"completion_tokens": used})

    client = LLMClient.__new__(LLMClient)
    client._stream = fake_stream
    client._charge = lambda *a: None
    model = ChatModel(id="m", label="M", model="m", replicas=["http://x"], max_tokens=300)

    async def finish():
        return [ev async for ev in client.stream(model, [])][-1].finish_reason
    assert asyncio.run(finish()) == expected
