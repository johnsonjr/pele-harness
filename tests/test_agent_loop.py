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


@pytest.mark.parametrize("level,rounds,reviews,poll", [("L0", 1, 0, 600), ("L1", 3, 1, 300), ("L2", 3, 2, 120)])
@pytest.mark.parametrize("gate,critic", [(None, None), ("0", None), (None, "0"), ("0", "0"), ("00", "false")])
async def test_build_agent_budget_and_switches(monkeypatch, level, rounds, reviews, poll, gate, critic):
  monkeypatch.setenv("PELE_BUDGET_LEVEL", level)
  for name, value in (("PELE_GATE", gate), ("PELE_CRITIC", critic)):
    if value is None:
      monkeypatch.delenv(name, raising=False)
    else:
      monkeypatch.setenv(name, value)
  complete = AsyncMock(return_value=reply('{"unmet":["explain the basis"]}'))
  monkeypatch.setattr(agent_core.Agent, "complete", complete)

  path = "/task/report.md"
  session = FakeSession("Write the report to report.md.", workdir="/task")
  agent = harness.build_agent(session)
  state = agent.harness
  gate_on = gate != "0"
  review_count = reviews if critic != "0" else 0
  assert isinstance(agent, agent_core.Agent)
  assert agent.session is state.session is session
  assert state.level == harness.BudgetLevel(level, rounds, reviews, poll)
  assert state.gate_enabled is gate_on
  if review_count:
    assert isinstance(state.critic, harness.Critic)
  else:
    assert state.critic is None
  expected_tools = ["pele_declare_deliverables", "pele_constraint", "pele_check"]
  if gate_on:
    expected_tools.append("pele_gate_status")
  expected_tools.append("pele_record_action")
  assert agent.tools[:len(agent_core.TOOLS)] == agent_core.TOOLS
  assert [tool["function"]["name"] for tool in agent.tools[len(agent_core.TOOLS):]] == expected_tools
  assert agent.system_extra == harness.PELE_PROMPT + (harness.GATE_PROMPT if gate_on else "")

  # A failed reopen consumes only a repair round, and only an enabled gate reopens files.
  if gate_on:
    for _ in range(rounds):
      assert f"- FAIL {path}:" in await agent.before_finish("premature")
    assert await agent.before_finish("still missing") is None
    assert state.gate_rounds == rounds
    complete.assert_not_awaited()
    assert len(state.gate.history) == rounds + 1
    session.files[path] = b"The design uses a lighter beam."
  for _ in range(review_count):
    assert "- explain the basis" in await agent.before_finish("final answer")
  assert await agent.before_finish("no review left") is None
  assert complete.await_count == review_count
  if not gate_on:
    assert state.gate_rounds == 0
    assert state.gate.history == []


@pytest.mark.parametrize("override,expected", [(None, "L1"), ("L0", "L0")])
async def test_build_agent_default_and_explicit_level(monkeypatch, override, expected):
  if override:
    monkeypatch.setenv("PELE_BUDGET_LEVEL", "L2")
  else:
    monkeypatch.delenv("PELE_BUDGET_LEVEL", raising=False)
  monkeypatch.delenv("PELE_CRITIC", raising=False)
  level = harness.budget_level(override) if override else None
  agent = harness.build_agent(FakeSession(), level)
  assert agent.harness.level is harness.BUDGET_LEVELS[expected]


@pytest.mark.parametrize("level,interval", [("L0", 600), ("L1", 300), ("L2", 120)])
async def test_build_agent_after_tools_uses_level_poll_interval(monkeypatch, level, interval):
  monkeypatch.delenv("PELE_GATE", raising=False)
  session = FakeSession("Write the report to report.md.", files={"/app/report.md": b"Beam results"})
  agent = harness.build_agent(session, harness.budget_level(level))
  state = agent.harness
  state.last_gate = 0
  state.dirty = True
  elapsed = interval - 1
  state.clock = lambda: state.start + elapsed
  assert await agent.after_tools() is not None  # phase directive
  assert state.gate.history == []
  assert state.dirty is True
  elapsed = interval
  await agent.after_tools()
  assert len(state.gate.history) == 1
  assert state.gate.history[0].passed is True
  assert state.dirty is False


@pytest.mark.parametrize("left,reserve", [(None, None), (950, 73), (973, 73), (1200, 300)])
async def test_fresh_critic_uses_same_session_and_reserves_time(monkeypatch, left, reserve):
  session = FakeSession(time_left=left)
  agent = harness.build_agent(session, harness.budget_level("L1"))
  agent.finish_margin = 73
  messages = [{"role": "user", "content": "Review this."}]
  fresh_agents = []

  async def complete(self, tool_choice="auto", reserve=None, head=None):
    fresh_agents.append((self, tool_choice, reserve, head))
    return reply('  <think>internal</think> {"unmet":[]}  ')

  monkeypatch.setattr(agent_core.Agent, "complete", complete)
  assert await agent._critic_ask(messages) == '{"unmet":[]}'
  [(fresh, choice, actual_reserve, head)] = fresh_agents
  assert type(fresh) is agent_core.Agent
  assert fresh.session is session
  assert fresh.messages == messages
  assert fresh.finish_margin == 73
  assert (choice, actual_reserve, head) == ("none", reserve, None)


@pytest.mark.parametrize("left,should_review", [(192, False), (193, True)])
async def test_finish_hook_reserves_margin_before_gate_or_critic(monkeypatch, left, should_review):
  monkeypatch.delenv("PELE_GATE", raising=False)
  monkeypatch.delenv("PELE_CRITIC", raising=False)
  complete = AsyncMock(return_value=reply('{"unmet":[]}'))
  monkeypatch.setattr(agent_core.Agent, "complete", complete)
  agent = harness.build_agent(FakeSession(time_left=left), harness.budget_level("L1"))
  agent.finish_margin = 73
  assert await agent.before_finish("done") is None
  assert len(agent.harness.gate.history) == int(should_review)
  assert complete.await_count == int(should_review)


@pytest.mark.parametrize("gate", ["1", "0"])
@pytest.mark.parametrize("tool,dirty,is_mcp", [
    ("read_file", False, False),
    ("edit_file", True, False),
    ("mcp_call", True, True),
    ("register_design", True, True),
])
async def test_build_agent_gate_observes_only_mcp_evidence(monkeypatch, gate, tool, dirty, is_mcp):
  monkeypatch.setenv("PELE_GATE", gate)
  agent = harness.build_agent(FakeSession(), harness.budget_level("L1"))
  agent.mcp["register_design"] = object()  # represents a directly registered MCP tool
  output = '{"receipt": "design-123"}'
  base = AsyncMock(return_value=output)
  monkeypatch.setattr(agent_core.Agent, "run_tool", base)
  args = {"some": "arguments"}
  assert await agent.run_tool(tool, args) == output
  base.assert_awaited_once_with(tool, args)
  assert agent.harness.dirty is dirty
  assert agent.harness.gate.tool_outputs == ([output] if gate == "1" and is_mcp else [])
