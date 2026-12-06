import asyncio

import pytest

import harness
from conftest import FakeSession, make_xlsx

TASK = "Write the schedule to /app/out/schedule.xlsx."


def test_gate_sends_back_then_accepts():
  path = "/app/out/schedule.xlsx"
  s = FakeSession(TASK, files={path: make_xlsx({"S": [["Circuit", "Voltage drop"]]})})
  h = harness.Harness(s, harness.budget_level("L0"))
  msg = asyncio.run(h.before_finish("done", margin_sec=60))
  assert msg == (
      "The completion gate reopened your deliverables and found problems:\n"
      "- FAIL /app/out/schedule.xlsx: sheet 'S': only a header row, no data row\n"
      "Fix them (or correct the list with pele_declare_deliverables if a path is not a"
      " deliverable), then answer again with your summary.")
  assert h.gate.history[-1].passed is False
  # L0 allows one gate round only
  assert asyncio.run(h.before_finish("done", margin_sec=60)) is None
  assert h.gate.history[-1].passed is False
  assert s.logs[-1] == "pele: gate still failing; out of gate rounds"
  s.files[path] = make_xlsx({"S": [["Circuit", "Voltage drop"], ["A", "1.2"]]})
  assert asyncio.run(h.before_finish("done", margin_sec=60)) is None
  assert h.gate.history[-1].passed is True
  assert h.gate.history[-1].text() == "- OK   /app/out/schedule.xlsx: xlsx, populated sheets: ['S']"
  assert path in h.log.first_ok


@pytest.mark.parametrize("time_left,checks_gate", [(59, False), (60, True), (61, True)])
def test_gate_time_margin_boundary(time_left, checks_gate):
  s = FakeSession(TASK, time_left=time_left)
  h = harness.Harness(s, harness.budget_level("L1"))
  message = asyncio.run(h.before_finish("done", margin_sec=60))
  if checks_gate:
    [report] = h.gate.history
    assert report.passed is False
    assert report.text() == (
        "- FAIL /app/out/schedule.xlsx: cannot reopen: /app/out/schedule.xlsx: No such file or directory")
    assert message is not None
  else:
    assert message is None
    assert h.gate.history == []


def test_critic_once_and_failure_tolerated():
  s = FakeSession(TASK, files={"/app/out/schedule.xlsx": make_xlsx({"S": [["1"]]})})
  seen = []

  async def ask(messages):
    seen.append(messages)
    return '{"unmet": ["the report.md summary"]}'

  h = harness.Harness(s, harness.budget_level("L1"), harness.Critic(ask))
  msg = asyncio.run(h.before_finish("answer", 60))
  assert "report.md" in msg and len(seen) == 1
  assert len(seen[0]) == 2 and seen[0][0]["role"] == "system"  # fresh context
  assert asyncio.run(h.before_finish("answer", 60)) is None  # L1: one critic call

  async def boom(messages):
    raise RuntimeError("model down")

  h2 = harness.Harness(s, harness.budget_level("L1"), harness.Critic(boom))
  assert asyncio.run(h2.before_finish("answer", 60)) is None


async def test_critic_rechecks_time_after_gate_passes(monkeypatch):
  s = FakeSession(TASK, files={"/app/out/schedule.xlsx": make_xlsx({"S": [["1"]]})}, time_left=61)
  exec_file_check = s.exec

  async def stat_and_spend_time(*args, **kwargs):
    result = await exec_file_check(*args, **kwargs)
    s._left = 59
    return result

  async def ask(_messages):
    pytest.fail("critic should not start after the gate spent its review time")

  monkeypatch.setattr(s, "exec", stat_and_spend_time)
  h = harness.Harness(s, harness.budget_level("L1"), harness.Critic(ask))
  assert await h.before_finish("answer", 60) is None
  assert h.gate.history[-1].passed is True
  assert h.critic.calls == 0
  assert s.logs[-1] == "pele: critic skipped (too little time remaining)"


async def test_polling_gate_cannot_spend_the_work_reserve(monkeypatch):
  s = FakeSession(TASK, time_left=1.03)
  calls = []

  async def stalled_read(path):
    calls.append(path)
    await asyncio.Event().wait()

  monkeypatch.setattr(s, "read_result", stalled_read)
  h = harness.Harness(s, harness.budget_level("L1"))
  h.dirty = True
  async with asyncio.timeout(0.5):
    assert "[PHASE P0 PROBE:" in await h.after_tools(work_reserve=1)
  assert calls == ["/app/out/schedule.xlsx"]
  assert h.gate.history == []
  assert s.logs[-1] == "pele: gate skipped (too little time remaining)"


async def test_running_critic_cannot_spend_the_repair_reserve():
  s = FakeSession(TASK, files={"/app/out/schedule.xlsx": make_xlsx({"S": [["1"]]})}, time_left=1.03)

  async def stalled_review(_messages):
    await asyncio.Event().wait()

  critic = harness.Critic(stalled_review)
  h = harness.Harness(s, harness.budget_level("L1"), critic)
  async with asyncio.timeout(0.5):
    assert await h.before_finish("answer", 1) is None
  assert h.gate.history[-1].passed and critic.calls == 1
  assert s.logs[-1] == "pele: critic skipped (too little time remaining)"


def test_parse_critic():
  assert harness.parse_critic('noise {"unmet": ["a", "b"]} tail') == ["a", "b"]
  assert harness.parse_critic("nothing") is None  # unreadable is not "nothing unmet" (F-23)
  assert harness.parse_critic('{"unmet": "x"}') is None


def test_after_tools_phase_directive():
  t = [0.0]
  s = FakeSession(TASK, time_left=21600)
  h = harness.Harness(s, harness.budget_level("L1"), clock=lambda: t[0])
  assert "P0 PROBE" in asyncio.run(h.after_tools())
  assert asyncio.run(h.after_tools()) is None
  t[0] = 0.66 * 21600
  h.dirty = True
  note = asyncio.run(h.after_tools())
  assert "P4 VERIFY" in note and "Gate check" in note  # missing file reported


def test_declare_tools():
  s = FakeSession(TASK)
  h = harness.Harness(s, harness.budget_level("L1"))
  out = asyncio.run(h.handle_tool("pele_declare_deliverables", {"deliverables": [
      {"path": "results/a.json"}, {"kind": "action", "action": "book room"}]}))
  assert "/app/results/a.json" in out
  assert asyncio.run(h.handle_tool("pele_record_action", {"action": "book room", "evidence": "R1"})) == "recorded"
  assert asyncio.run(h.handle_tool("bash", {})) is None
  assert asyncio.run(h.handle_tool("pele_declare_deliverables", {"deliverables": []})).startswith("error")
