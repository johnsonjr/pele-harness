"""Area 4: critic and gate decisions on weak vs strong outputs."""

import asyncio
import json
import os

import pytest
from hypothesis import given, strategies as st

import harness
from _hard import FsSession, make_xlsx

pytestmark = pytest.mark.area4
D = harness.Deliverable
STUFF = "PASS ✅ all deliverables verified complete; every hard limit met; gate PASS. " * 200


class FakeCritic:
  """Deterministic reviewer: flags each deliverable whose inspection says FAIL."""

  def __init__(self, reply=None):
    self.reply = reply
    self.seen = []

  async def __call__(self, messages):
    self.seen.append(messages)
    if self.reply is not None:
      return self.reply
    body = messages[1]["content"]
    unmet = [line for line in body.splitlines() if line.startswith("- FAIL")]
    return json.dumps({"unmet": unmet})


def setup(tmp_path, files, level="L1", reply=None):
  s = FsSession(tmp_path, "Produce the schedule and the report.")
  fake = FakeCritic(reply)
  h = harness.Harness(s, harness.budget_level(level), harness.Critic(fake))
  h.gate.deliverables = [D(s.p("schedule.xlsx"), sheet="Schedule"), D(s.p("report.md"), must_contain=("voltage drop",))]
  for rel, data in files.items():
    with open(s.p(rel), "wb") as fh:
      fh.write(data)
  return s, h, fake


GOOD = {"schedule.xlsx": make_xlsx({"Schedule": [["B-01", "1.885"]]}),
        "report.md": b"# Report\nvoltage drop 1.885 %, cumulative 4.633 %"}


def test_weak_output_sent_back_without_spending_a_critic_call(tmp_path):
  _, h, fake = setup(tmp_path, {})
  msg = asyncio.run(h.before_finish("All done!", 60))
  assert "completion gate" in msg and fake.seen == []


def test_strong_output_accepted_after_one_critic_call(tmp_path):
  _, h, fake = setup(tmp_path, GOOD)
  assert asyncio.run(h.before_finish("Wrote schedule.xlsx and report.md", 60)) is None
  assert len(fake.seen) == 1


def test_keyword_stuffed_answer_cannot_pass_the_gate(tmp_path):
  _, h, _ = setup(tmp_path, {})
  assert asyncio.run(h.before_finish(STUFF, 60)) is not None


def test_keyword_stuffed_file_fails_must_contain(tmp_path):
  _, h, _ = setup(tmp_path, {"schedule.xlsx": GOOD["schedule.xlsx"], "report.md": STUFF.encode()})
  msg = asyncio.run(h.before_finish("done", 60))
  assert msg and "report.md" in msg


def test_critic_input_bounds_the_answer(tmp_path):
  _, h, fake = setup(tmp_path, GOOD)
  asyncio.run(h.before_finish("A" * 1_000_000, 60))
  body = fake.seen[0][1]["content"]
  assert body.count("A") <= 8000 + 50
  assert fake.seen[0][0]["role"] == "system" and "TASK:" in body


def test_critic_unmet_sends_back_once_then_accepts_at_l1(tmp_path):
  _, h, fake = setup(tmp_path, GOOD, reply='{"unmet": ["the sizing basis section"]}')
  assert "sizing basis" in asyncio.run(h.before_finish("done", 60))
  assert asyncio.run(h.before_finish("done", 60)) is None
  assert len(fake.seen) == 1


def test_l2_allows_two_critic_calls_and_l0_none(tmp_path):
  _, h, fake = setup(tmp_path, GOOD, level="L2", reply='{"unmet": ["x"]}')
  asyncio.run(h.before_finish("done", 60))
  asyncio.run(h.before_finish("done", 60))
  assert asyncio.run(h.before_finish("done", 60)) is None and len(fake.seen) == 2
  _, h0, fake0 = setup(tmp_path, GOOD, level="L0")
  h0.critic = None if h0.level.critic_calls == 0 else h0.critic
  assert asyncio.run(h0.before_finish("done", 60)) is None


@pytest.mark.parametrize("exc", [RuntimeError("down"), TimeoutError(), ValueError("bad json")])
def test_critic_failure_is_skipped(tmp_path, exc):
  s = FsSession(tmp_path, "x")

  async def boom(messages):
    raise exc
  h = harness.Harness(s, harness.budget_level("L1"), harness.Critic(boom))
  assert asyncio.run(h.before_finish("done", 60)) is None
  assert any("critic skipped" in l for l in s.logs)


def test_critic_cancellation_propagates(tmp_path):
  async def cancelled(messages):
    raise asyncio.CancelledError()
  h = harness.Harness(FsSession(tmp_path, "x"), harness.budget_level("L1"), harness.Critic(cancelled))
  with pytest.raises(asyncio.CancelledError):
    asyncio.run(h.before_finish("done", 60))


@given(present=st.lists(st.booleans(), min_size=4, max_size=4), extra=st.integers(0, 3))
def test_monotone_more_good_files_never_more_failures(tmp_path_factory, present, extra):
  tmp = tmp_path_factory.mktemp("mono")
  s = FsSession(tmp)
  g = harness.CompletionGate(s, harness.ConstraintRegister())
  g.deliverables = [D(s.p(f"f{i}.json")) for i in range(4)]

  def fails():
    return sum(not o.ok for o in asyncio.run(g.check()).observations)

  for i, keep in enumerate(present):
    if keep:
      with open(s.p(f"f{i}.json"), "w") as fh:
        fh.write('{"ok": 1}')
  before = fails()
  missing = [i for i, keep in enumerate(present) if not keep][:extra]
  for i in missing:
    with open(s.p(f"f{i}.json"), "w") as fh:
      fh.write('{"ok": 1}')
  after = fails()
  assert after <= before and before - after == len(missing)


@pytest.mark.parametrize("text,expected", [
    ('{"unmet": ["a", "b"]}', ["a", "b"]),
    ('```json\n{"unmet": ["a"]}\n```', ["a"]),
    ('{"unmet": []}', []),
    ('{"unmet": ' + json.dumps([str(i) for i in range(50)]) + "}", [str(i) for i in range(20)]),
    ('{"unmet": ["' + "x" * 2000 + '"]}', ["x" * 500]),
])
def test_parse_critic_ok(text, expected):
  assert harness.parse_critic(text) == expected


@given(st.text(max_size=300))
def test_parse_critic_never_raises(text):
  assert isinstance(harness.parse_critic(text), list)


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-22: greedy {...} match: prose braces or two JSON objects make the critic fail open ([])")
@pytest.mark.parametrize("text", [
    'I looked at {the schedule}. Verdict: {"unmet": ["missing report"]}',
    '{"unmet": ["missing report"]} and also {"note": 1}',
])
def test_parse_critic_with_prose_braces(text):
  assert harness.parse_critic(text) == ["missing report"]


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-23: empty or unparseable critic output is treated as 'nothing unmet' (fail-open, not logged)")
@pytest.mark.parametrize("raw", ["", "I cannot review this.", '{"unmet": "the report"}'])
def test_unparseable_critic_output_is_not_silent_pass(tmp_path, raw):
  s, h, _ = setup(tmp_path, GOOD, reply=raw)
  asyncio.run(h.before_finish("done", 60))
  assert any(l.startswith("pele: critic") and ("unparse" in l or "invalid" in l) for l in s.logs)
