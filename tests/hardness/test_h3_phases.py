"""Area 3: phase time-budget enforcement with a fake clock."""

import asyncio

import pytest
from hypothesis import given, strategies as st

import agent_core
import harness
from _hard import FsSession, call, reply

pytestmark = pytest.mark.area3
ORDER = [p.name for p in harness.PHASES]


def idx(phase):
  return ORDER.index(phase.name)


@pytest.mark.parametrize("total,elapsed,expected", [
    (1, 0, "P0_probe"), (1, 0.5, "P3_optimize"), (1, 1, "P5_finalize"), (1, 50, "P5_finalize"),
    (60, 7.3, "P2_draft"), (60, 59, "P5_finalize"),
    (600, 71, "P0_probe"), (600, 73, "P2_draft"),
    (21600, 299.9, "P0_probe"), (21600, 300, "P1_plan"), (21600, 2591.9, "P1_plan"),
    (21600, 2592, "P2_draft"), (21600, 9720, "P3_optimize"), (21600, 14040, "P4_verify"),
    (21600, 19008, "P5_finalize"), (21600, 1e9, "P5_finalize"),
])
def test_boundaries(total, elapsed, expected):
  assert harness.PhaseController(total).phase_at(elapsed).name == expected


@given(total=st.floats(1e-3, 1e6), a=st.floats(0, 2e6), b=st.floats(0, 2e6))
def test_phase_order_never_goes_backwards(total, a, b):
  pc = harness.PhaseController(total)
  lo, hi = sorted((a, b))
  assert idx(pc.phase_at(lo)) <= idx(pc.phase_at(hi))


@given(total=st.floats(1e-3, 1e6))
def test_end_of_budget_is_finalize(total):
  pc = harness.PhaseController(total)
  assert pc.phase_at(total).name == "P5_finalize"
  assert pc.phase_at(0).name == "P0_probe"


@given(total=st.floats(1, 1e6), steps=st.lists(st.floats(0, 1e6), max_size=30))
def test_advance_reports_each_phase_at_most_once_on_a_forward_clock(total, steps):
  pc = harness.PhaseController(total)
  seen = []
  for t in sorted(steps):
    p = pc.advance(t)
    if p is not None:
      seen.append(p.name)
  assert len(seen) == len(set(seen))


def test_untimed_is_draft_and_announced_once():
  s = FsSession("/tmp", "Write /tmp/x.json.", time_left=None)
  h = harness.Harness(s, harness.budget_level("L1"))
  assert "P2 DRAFT" in asyncio.run(h.after_tools())
  assert asyncio.run(h.after_tools()) is None


@pytest.mark.parametrize("total", [0, -5])
def test_zero_or_negative_budget_is_finalize(total):
  assert harness.PhaseController(total).phase_at(0).name == "P5_finalize"


def test_gate_round_allowed_just_above_margin_and_refused_below(tmp_path):
  s = FsSession(tmp_path, f"Write the result to {tmp_path}/out.json.", time_left=300.01)
  h = harness.Harness(s, harness.budget_level("L1"))
  assert asyncio.run(h.before_finish("done", margin_sec=300)) is not None
  s._left = 299.99
  assert asyncio.run(h.before_finish("done", margin_sec=300)) is None


def test_gate_poll_interval_respected(tmp_path):
  t = [0.0]
  s = FsSession(tmp_path, f"Write the result to {tmp_path}/out.json.", time_left=21600)
  h = harness.Harness(s, harness.budget_level("L2"), clock=lambda: t[0])  # poll 120 s
  h.dirty = True
  asyncio.run(h.after_tools())
  first = len(h.gate.history)
  t[0] = 60.0
  h.dirty = True
  asyncio.run(h.after_tools())
  assert len(h.gate.history) == first  # too soon
  t[0] = 200.0
  h.dirty = True
  asyncio.run(h.after_tools())
  assert len(h.gate.history) == first + 1


class Shrinking:
  """time_left that drops by `step` seconds on every call."""

  def __init__(self, start, step):
    self.left, self.step = start, step

  def __call__(self):
    self.left -= self.step
    return self.left


def scripted(agent, script, calls, obey_none=True):
  async def fake_complete(tool_choice="auto", reserve=None, head=None):
    calls.append(tool_choice)
    if tool_choice == "none" and obey_none:
      return reply("final summary: wrote what I could")
    return script.pop(0) if script else reply("final summary: wrote what I could")
  agent.complete = fake_complete


@pytest.mark.parametrize("start", [0.0, -30.0])
def test_zero_and_exceeded_budget_still_returns_final_message(tmp_path, start):
  s = FsSession(tmp_path, f"Write {tmp_path}/a.json.", time_left=start)
  agent = harness.build_agent(s, harness.budget_level("L1"))
  calls = []
  scripted(agent, [reply("summary: nothing written")], calls)
  out = asyncio.run(agent.run())
  assert out and "summary" in out
  assert len(calls) == 1  # one call, no gate round trips when there is no time


def test_tight_budget_loop_hits_finish_and_exports(tmp_path):
  s = FsSession(tmp_path, f"Write {tmp_path}/a.json.", time_left=Shrinking(400, 40))
  agent = harness.build_agent(s, harness.budget_level("L1"))
  calls = []
  script = [reply(calls=call(i, "write_file", path=f"{tmp_path}/a.json", content='{"i": %d}' % i))
            for i in range(50)]
  scripted(agent, script, calls)
  out = asyncio.run(agent.run())
  assert out
  assert calls[-1] == "none"  # finish(): the last call is the no-tool summary
  assert (tmp_path / "a.json").exists()


def test_solve_emits_artifact_log_even_when_the_model_crashes(tmp_path, monkeypatch):
  s = FsSession(tmp_path, "x", time_left=3600)
  real = harness.build_agent

  def broken(session, level=None):
    agent = real(session, level)

    async def boom(**_):
      raise RuntimeError("model endpoint exploded")
    agent.complete = boom
    return agent

  monkeypatch.setattr(harness, "build_agent", broken)
  with pytest.raises(RuntimeError):
    asyncio.run(harness.solve(s))
  assert any(l.startswith("pele: artifact log") for l in s.logs)


def test_out_of_time_from_model_goes_to_finish(tmp_path):
  s = FsSession(tmp_path, "x", time_left=3600)
  agent = harness.build_agent(s, harness.budget_level("L0"))
  seen = []

  async def complete(tool_choice="auto", reserve=None, head=None):
    seen.append(tool_choice)
    if tool_choice == "auto":
      raise agent_core.OutOfTime("429 and no time left")
    return reply("summary after out-of-time")
  agent.complete = complete
  assert asyncio.run(agent.run()) == "summary after out-of-time"
  assert seen == ["auto", "none"]


def test_backwards_clock_does_not_crash():
  pc = harness.PhaseController(1000)
  assert pc.advance(900).name == "P5_finalize"
  assert pc.advance(10) is not None  # re-announces an earlier phase (documented, harmless)


def test_finish_with_disobedient_model_still_has_a_final_message(tmp_path):
  s = FsSession(tmp_path, f"Write {tmp_path}/a.json.", time_left=Shrinking(400, 40))
  agent = harness.build_agent(s, harness.budget_level("L1"))
  script = [reply(calls=call(i, "write_file", path=f"{tmp_path}/a.json", content="{}")) for i in range(50)]
  scripted(agent, script, [], obey_none=False)
  out = asyncio.run(agent.run())
  assert out and "written by the harness" in out and "a.json" in out
  assert s.final_message == out  # taskbridge sends this as the done message


def test_fallback_summary_shapes(tmp_path):  # F-21
  s = FsSession(tmp_path, "Write nothing in particular.")
  h = harness.Harness(s, harness.budget_level("L1"))
  h.gate.deliverables = []
  assert "No deliverables were declared" in h.fallback_summary()
  h.gate.deliverables = [harness.Deliverable("/app/x.json")]
  assert "Deliverables (not checked)" in h.fallback_summary() and "/app/x.json" in h.fallback_summary()
  asyncio.run(h.run_gate())
  summary = h.fallback_summary()
  assert "last completion check" in summary and "FAIL" in summary
  h.constraints.upsert({"id": "vd", "quantity": "drop", "comparator": "<=", "limit": 5, "value": 6})
  assert "vd violated" in h.fallback_summary()


@pytest.mark.parametrize("text", ["", "   \n", None])
def test_empty_model_output_gets_the_fallback_but_real_output_is_untouched(tmp_path, text):  # F-21
  s = FsSession(tmp_path, f"Write {tmp_path}/a.json.")
  agent = harness.build_agent(s, harness.budget_level("L0"))
  scripted(agent, [], [])

  async def fake_super_run():
    return text
  import agent_core  # pylint: disable=import-outside-toplevel
  orig = agent_core.Agent.run
  agent_core.Agent.run = lambda self: fake_super_run()
  try:
    assert "written by the harness" in asyncio.run(agent.run())
    text2 = "my real summary"
    async def real():
      return text2
    agent_core.Agent.run = lambda self: real()
    assert asyncio.run(agent.run()) == "my real summary"
  finally:
    agent_core.Agent.run = orig


@pytest.mark.parametrize("total,expected", [(None, "P2_draft"), (0, "P5_finalize"), (-5, "P5_finalize")])
def test_untimed_and_exhausted_announce_once(total, expected):  # F-20
  controller = harness.PhaseController(total)
  assert controller.advance(-1).name == expected
  assert controller.advance(10) is None
  assert controller.total is total  # None stays None; 0 is not rewritten to None


def test_untimed_none_is_not_exhausted():  # F-20: only None is untimed
  assert harness.PhaseController(None).phase_at(0).name == "P2_draft"
  assert harness.PhaseController(None).phase_at(1e9).name == "P2_draft"
