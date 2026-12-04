"""Drives agent_core's loop with harness hooks and a scripted fake model."""

import asyncio
import json
import types

import harness
from conftest import FakeSession


def reply(text="", calls=None):
  calls = calls or {}
  msg = {"role": "assistant", "content": text or None}
  if calls:
    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                          "function": {"name": c["name"], "arguments": c["arguments"]}}
                         for c in calls.values()]
  return types.SimpleNamespace(text=text, calls=calls, finish="tool_calls" if calls else "stop",
                               usage=None, message=lambda: msg)


def call(i, name, **args):
  return {str(i): {"id": f"c{i}", "name": name, "arguments": json.dumps(args)}}


def test_gate_reopens_and_loop_continues():
  s = FakeSession("Save the result to /app/out/result.json.", time_left=3600)
  agent = harness.build_agent(s, harness.budget_level("L0"))
  script = [
      reply("All done."),  # premature: the file does not exist
      reply(calls=call(1, "write_file", path="/app/out/result.json", content='{"ok": 1}')),
      reply("Wrote /app/out/result.json."),
  ]
  prompts = []

  async def fake_complete(tool_choice="auto", reserve=None, head=None):
    prompts.append([m.get("content") for m in agent.messages])
    return script.pop(0)

  agent.complete = fake_complete
  final = asyncio.run(agent.run())
  assert final == "Wrote /app/out/result.json."
  assert s.files["/app/out/result.json"] == b'{"ok": 1}'
  assert any("completion gate" in (c or "") for c in prompts[1])
  assert "pele_declare_deliverables" in prompts[0][0]  # system prompt extra
  names = {t["function"]["name"] for t in agent.tools}
  assert {"bash", "pele_check", "pele_gate_status"} <= names


def test_pele_tool_routed_by_agent():
  s = FakeSession("x", time_left=3600)
  agent = harness.build_agent(s, harness.budget_level("L0"))
  out = asyncio.run(agent.run_tool("pele_check", {"name": "compare", "args": {"value": 1, "limit": 2}}))
  assert json.loads(out)["ok"] is True
