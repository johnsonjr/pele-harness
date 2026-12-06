"""Drives agent_core's loop with harness hooks and a scripted fake model."""

import asyncio
import json
import types
from unittest.mock import AsyncMock

import pytest

import agent_core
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


@pytest.mark.parametrize("gate_enabled,critic_enabled", [(True, True), (True, False),
                                                       (False, True), (False, False)])
def test_canary_switches_in_solve(monkeypatch, gate_enabled, critic_enabled):
  for name, enabled in [("PELE_GATE", gate_enabled), ("PELE_CRITIC", critic_enabled)]:
    monkeypatch.delenv(name, raising=False)
    if not enabled:
      monkeypatch.setenv(name, "0")
  monkeypatch.setenv("PELE_BUDGET_LEVEL", "L1")
  path = "/app/out/result.json"
  s = FakeSession(f"Save the result to {path}.", time_left=3600)
  read = AsyncMock(wraps=s.read_result)
  monkeypatch.setattr(s, "read_result", read)
  script = [reply(calls=call(1, "write_file", path="/app/scratch.txt", content="draft")),
            reply("All done.")]
  if gate_enabled:
    script += [reply(calls=call(2, "write_file", path=path, content='{"ok": 1}')),
               reply("Wrote the result.")]
  main_agents, critic_prompts = [], []

  async def fake_complete(self, tool_choice="auto", reserve=None, head=None):
    if tool_choice == "none":
      critic_prompts.append(self.messages[1]["content"])
      return reply('{"unmet": []}')
    main_agents.append(self)
    return script.pop(0)

  monkeypatch.setattr(agent_core.Agent, "complete", fake_complete)
  final = asyncio.run(harness.solve(s))
  assert final == ("Wrote the result." if gate_enabled else "All done.")
  assert not script
  assert (path in s.files) is gate_enabled
  agent = main_agents[0]
  names = {t["function"]["name"] for t in agent.tools}
  assert ("pele_gate_status" in names) is gate_enabled
  assert {"pele_check", "pele_constraint", "pele_declare_deliverables"} <= names
  assert ("the harness reopens every deliverable" in agent.messages[0]["content"]) is gate_enabled
  if gate_enabled:
    assert read.await_count >= 3  # dirty poll, premature finish and finish after repair
  else:
    assert asyncio.run(agent.run_tool("pele_gate_status", {})) == "error: completion gate is disabled"
    read.assert_not_awaited()
  log = next(line.removeprefix("pele: artifact log ") for line in s.logs
             if line.startswith("pele: artifact log "))
  assert json.loads(log)["gate_rounds"] == int(gate_enabled)
  assert len(critic_prompts) == int(critic_enabled)
  if critic_enabled:
    inspection = f"- OK   {path}:" if gate_enabled else "The harness did not inspect the deliverables."
    assert inspection in critic_prompts[0]
