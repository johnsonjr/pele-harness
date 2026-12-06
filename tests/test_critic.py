"""R3-2: exact critic messages and bounded review accounting, offline."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import agent_core
from conftest import FakeSession, make_xlsx
import harness


SYSTEM = (
    "You are a strict reviewer. You see a task, the list of its deliverables with the harness's "
    "inspection when available, and its registered constraints. The deliverable list describes what the agent plans to "
    "deliver. Use the inspection and final answer to assess the evidence. You cannot run tools. List every explicit "
    "ask in the task that the evidence does not show as done (a missing file, a missing sheet or section, an unmet "
    'limit, an unanswered question). Answer with JSON only: {"unmet": ["..."]}, an empty list when everything is covered.'
)
RETRY = (
    "Your last reply was not the JSON object asked for. Answer again with JSON only, exactly"
    ' {"unmet": ["..."]}, or {"unmet": []} when every ask is covered.'
)
UNREADABLE = (
    "The reviewer's reply could not be read, so the harness cannot confirm every ask is done."
    " Re-check each explicit ask in the task against your deliverables yourself."
)


@pytest.fixture
def sdk_create(monkeypatch):
  monkeypatch.setattr(agent_core, "MODEL", "claude-offline")
  monkeypatch.setattr(agent_core, "EFFORT", "max")
  monkeypatch.setattr(agent_core, "CACHE_MARK", True)
  monkeypatch.setenv("MAX_OUTPUT_TOKENS", "256")
  monkeypatch.setenv("PELE_REQUEST_LINT", "strict")
  monkeypatch.delenv("PELE_MAX_REQUEST_BYTES", raising=False)

  async def events():
    delta = SimpleNamespace(content='<think>{"unmet":["ignore me"]}</think> {"unmet":[]}', tool_calls=[])
    yield SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason="stop")], usage=None)

  create = AsyncMock(side_effect=lambda **kwargs: events())
  monkeypatch.setattr(agent_core, "client", SimpleNamespace(
      chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
  return create


@pytest.mark.parametrize("gate", ["1", "0"])
async def test_fresh_critic_wire_body(monkeypatch, sdk_create, gate):
  monkeypatch.setenv("PELE_GATE", gate)
  monkeypatch.delenv("PELE_CRITIC", raising=False)
  instruction = "Save the draft to /app/draft.md. Include every result and flag open issues."
  session = FakeSession(instruction, files={
      "/app/report.md": b"Design basis: 9 kN",
      "/app/schedule.xlsx": make_xlsx({"Loads": [["Load", "kN"], ["Design", "9"]]}),
      "/app/figures/load.png": b"data",
  })
  agent = harness.build_agent(session, harness.budget_level("L1"))
  agent.messages = [{"role": "user", "content": "old main-agent history"}]
  await agent.run_tool("pele_declare_deliverables", {"deliverables": [
      {"path": "report.md", "must_contain": ["Design basis"]},
      {"path": "schedule.xlsx", "sheet": "Loads"},
      {"path": "figures/"},
      {"kind": "action", "action": "publish design note", "evidence": "receipt-123"},
  ]})
  agent.harness.gate.note_tool_output('{"result":"receipt-123","private":"raw tool output"}')
  await agent.run_tool("pele_constraint", {
      "id": "load", "quantity": "Load", "comparator": "<=", "limit": 10,
      "unit": "kN", "source_quote": "At most 10 kN", "value": 9, "tolerance": 0.1,
  })
  await agent.run_tool("pele_constraint", {
      "id": "target", "quantity": "Mass", "comparator": "<", "limit": 5,
      "unit": "kg", "hard": False, "value": 6,
  })
  await agent.run_tool("pele_constraint", {
      "id": "noise", "quantity": "Noise", "comparator": "<=", "limit": 55,
      "unit": "dB", "hard": False,
  })
  answer = "α" * 7999 + "✓"  # the last preserved character is multibyte
  assert await agent.before_finish(answer + "omitted answer tail") is None

  inspection = (
      "- OK   /app/report.md: md, 18 bytes\n"
      "- OK   /app/schedule.xlsx: xlsx, populated sheets: ['Loads']\n"
      "- OK   /app/figures/: folder with 1 non-empty files\n"
      "- OK   (action): action 'publish design note' confirmed by a tool result"
      if gate == "1" else "The harness did not inspect the deliverables."
  )
  body = (
      f"TASK:\n{instruction}\n\n"
      "DELIVERABLE LIST:\n"
      '{"kind": "file", "path": "/app/report.md", "must_contain": ["Design basis"]}\n'
      '{"kind": "file", "path": "/app/schedule.xlsx", "sheet": "Loads"}\n'
      '{"kind": "folder", "path": "/app/figures/"}\n'
      '{"kind": "action", "action": "publish design note"}\n\n'
      f"INSPECTION OF DELIVERABLES:\n{inspection}\n\n"
      "CONSTRAINTS:\n"
      '[{"id": "load", "quantity": "Load", "comparator": "<=", "limit": 10.0, "unit": "kN", '
      '"hard": true, "source_quote": "At most 10 kN", "value": 9.0, "tolerance": 0.1, "verdict": "met"}, '
      '{"id": "target", "quantity": "Mass", "comparator": "<", "limit": 5.0, "unit": "kg", '
      '"hard": false, "source_quote": "", "value": 6.0, "tolerance": 0.0, "verdict": "violated"}, '
      '{"id": "noise", "quantity": "Noise", "comparator": "<=", "limit": 55.0, "unit": "dB", '
      '"hard": false, "source_quote": "", "value": null, "tolerance": 0.0, "verdict": "unknown"}]'
      f"\n\nTHE AGENT'S FINAL ANSWER:\n{answer}"
  )
  messages = [
      {"role": role, "content": [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]}
      for role, content in (("system", SYSTEM), ("user", body))
  ]
  sdk_create.assert_awaited_once_with(
      model="claude-offline", messages=messages, tools=agent_core.TOOLS,
      tool_choice="none", stream=True, stream_options={"include_usage": True},
      reasoning_effort="max", max_completion_tokens=256,
  )


@pytest.mark.parametrize("over_limit", [0, 1])
async def test_critic_deliverable_section_at_size_boundary(over_limit):
  omitted = "[Additional deliverable details omitted.]"
  entry = {"kind": "action", "action": ""}
  entry["action"] = "é" * (8000 - len(omitted) - 1 - len(json.dumps(entry)) + over_limit)
  ask = AsyncMock(return_value='{"unmet":[]}')
  critique = harness.Critic(ask)
  await critique.review("Task", None, harness.ConstraintRegister(), "Answer", deliverables=[
      harness.Deliverable("", kind="action", action=entry["action"]),
      harness.Deliverable("/app/another.md"),
  ])
  body = ask.call_args.args[0][1]["content"]
  section = body.split("DELIVERABLE LIST:\n", 1)[1].split("\n\nINSPECTION", 1)[0]
  if over_limit:
    assert section == omitted
  else:
    assert len(section) == 8000
    line, marker = section.splitlines()
    assert json.loads(line) == entry
    assert marker == omitted


@pytest.mark.parametrize("text,expected", [
    ('{"unmet": {}} {"unmet": ["use this"]}', ["use this"]),
    ('{"unmet": ["first {value}", 0, false, null]} {"unmet": []}',
     ["first {value}", "0", "False", "None"]),
    ('{"unmet": null} {"unmet": 0} {"unmet": "yes"}', None),
    (json.dumps({"unmet": ["α" * 499 + "✓" + "tail", *range(20)]}),
     ["α" * 499 + "✓", *map(str, range(19))]),
])
def test_critic_verdict_shape_order_and_bounds(text, expected):
  assert harness.parse_critic(text) == expected


@pytest.mark.parametrize("second_reply,last_bad_reply", [({"unmet": []}, "{'unmet': []}"), (None, "")])
async def test_retries_send_only_latest_bad_reply_and_preserve_report(second_reply, last_bad_reply):
  first_reply = "β" * 1999 + "✓"
  ask = AsyncMock(side_effect=[first_reply + "tail", second_reply, '{"unmet":["missing appendix"]}'])
  critic = harness.Critic(ask)
  report = harness.GateReport([harness.Observation("/app/report.md", False, "missing appendix")], [])
  result = await critic.review("Write a report.", report, harness.ConstraintRegister(), "I wrote it.")
  assert result == ["missing appendix"]
  prefix = [
      {"role": "system", "content": SYSTEM},
      {"role": "user", "content": (
          "TASK:\nWrite a report.\n\nDELIVERABLE LIST:\n(none)\n\n"
          "INSPECTION OF DELIVERABLES:\n- FAIL /app/report.md: missing appendix\n\n"
          "CONSTRAINTS:\n[]\n\nTHE AGENT'S FINAL ANSWER:\nI wrote it.")},
  ]
  assert [call.args[0] for call in ask.await_args_list] == [
      prefix,
      prefix + [{"role": "assistant", "content": first_reply}, {"role": "user", "content": RETRY}],
      prefix + [{"role": "assistant", "content": last_bad_reply}, {"role": "user", "content": RETRY}],
  ]
  assert critic.calls == 1
  assert critic.unreadable is False


@pytest.mark.parametrize("level,review_limit", [("L0", 0), ("L1", 1), ("L2", 2)])
@pytest.mark.parametrize("recover", [False, True])
async def test_critic_accounting_on_repeated_finish(monkeypatch, level, review_limit, recover):
  monkeypatch.delenv("PELE_GATE", raising=False)
  monkeypatch.delenv("PELE_CRITIC", raising=False)
  session = FakeSession("Provide a closing summary.")
  # The first review always fails closed. If L2 buys a second review, start it clean.
  ask = AsyncMock(side_effect=["bad", "", None] + (['{"unmet":[]}'] if recover else ["bad", "", None]))
  critic = harness.Critic(ask)
  state = harness.Harness(session, harness.budget_level(level), critic)
  for index in range(review_limit):
    session.logs.clear()
    repair = await state.before_finish(f"answer {index}", 300)
    assert critic.calls == index + 1
    assert len(ask.await_args_list[3 * index].args[0]) == 2
    if recover and index == 1:
      assert repair is None
      assert critic.unreadable is False
      assert session.logs == []
    else:
      assert repair == (
          "A reviewer with fresh eyes says these asks are not shown as done:\n"
          f"- {UNREADABLE}\n"
          "Do the ones that are real; ignore any that are wrong. Then answer again.")
      assert critic.unreadable is True
      assert session.logs == [
          "pele: critic output unparseable after 3 attempts; using the conservative verdict",
          "pele: critic listed 1 unmet asks",
      ]
  assert await state.before_finish("no review left", 300) is None
  assert critic.calls == review_limit
  assert ask.await_count == (4 if recover and review_limit == 2 else 3 * review_limit)
  assert state.gate_rounds == 0


@pytest.mark.parametrize("error", [TimeoutError, asyncio.CancelledError])
async def test_critic_error_during_retry_consumes_one_review(monkeypatch, error):
  monkeypatch.delenv("PELE_GATE", raising=False)
  monkeypatch.delenv("PELE_CRITIC", raising=False)
  session = FakeSession()
  ask = AsyncMock(side_effect=["bad", error()])
  critic = harness.Critic(ask)
  state = harness.Harness(session, harness.budget_level("L1"), critic)
  if error is asyncio.CancelledError:
    with pytest.raises(error):
      await state.before_finish("answer", 300)
    assert session.logs == []
  else:
    assert await state.before_finish("answer", 300) is None
    assert session.logs == ["pele: critic skipped (TimeoutError)"]
  assert critic.unreadable is False
  assert await state.before_finish("answer again", 300) is None
  assert critic.calls == 1
  assert ask.await_count == 2


@pytest.mark.parametrize("error", [TimeoutError, asyncio.CancelledError])
async def test_interrupted_critic_stream_preserves_main_answer(monkeypatch, sdk_create, error):
  monkeypatch.delenv("PELE_GATE", raising=False)
  monkeypatch.delenv("PELE_CRITIC", raising=False)

  async def interrupted():
    delta = SimpleNamespace(content='{"unmet": [', tool_calls=[])
    yield SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)], usage=None)
    raise error()

  sdk_create.side_effect = lambda **kwargs: interrupted()
  session = FakeSession("Summarize the design.")
  answer = session.final_message = "The design uses the lighter beam."
  agent = harness.build_agent(session, harness.budget_level("L1"))
  if error is asyncio.CancelledError:
    with pytest.raises(error):
      await agent.before_finish(answer)
  else:
    assert await agent.before_finish(answer) is None
    assert session.logs == ["pele: critic skipped (CutOff)"]
  sdk_create.assert_awaited_once()
  assert session.final_message == answer
