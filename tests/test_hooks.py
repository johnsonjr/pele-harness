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
