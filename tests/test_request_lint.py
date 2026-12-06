# Copyright 2026 pele-harness authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""B09: check the payload at the Chat Completions send point, offline."""

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import agent_core
from conftest import FakeSession
import harness


USER = {"role": "user", "content": "Check the beam at 40 kN."}


def call(*ids):
  return {"role": "assistant", "content": None, "tool_calls": [
      {"id": call_id, "type": "function", "function": {"name": "bash", "arguments": "{}"}}
      for call_id in ids
  ]}


def result(call_id, content="ok"):
  return {"role": "tool", "tool_call_id": call_id, "content": content}


@pytest.fixture
def sender(monkeypatch):
  session = FakeSession()
  agent = harness.build_agent(session, harness.BUDGET_LEVELS["L0"])
  agent.responses = False
  agent.messages = [dict(USER)]
  monkeypatch.setattr(agent_core, "MODEL", "offline-model")
  monkeypatch.setattr(agent_core, "CACHE_MARK", False)
  monkeypatch.delenv("PELE_MAX_REQUEST_BYTES", raising=False)
  monkeypatch.setenv("PELE_REQUEST_LINT", "strict")  # most tests pin the rejecting mode

  async def events():
    delta = SimpleNamespace(content="done", tool_calls=[])
    choice = SimpleNamespace(delta=delta, finish_reason="stop")
    yield SimpleNamespace(choices=[choice], usage=None)

  create = AsyncMock(side_effect=lambda **kwargs: events())
  monkeypatch.setattr(agent_core, "client", SimpleNamespace(
      chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
  return agent, create


async def test_clean_request_preserves_messages_tools_and_model(sender):
  agent, create = sender
  agent.messages = [
      {"role": "system", "content": "Solve the task."},
      {"role": "developer", "content": "Use SI units."},
      {"role": "user", "content": [{"type": "text", "text": ""},
                                   {"type": "image_url", "image_url": {"url": "https://example.test/diagram"}}]},
      USER,
      call("a", "b"), result("b", [{"type": "text", "text": "value"}]), result("a"),
      {"role": "assistant", "content": "Found a solution."}, USER,
  ]
  agent.tools += [{"type": "function", "function": {"name": "no_arguments"}}]
  before = deepcopy(agent.messages)
  assert (await agent.complete(tool_choice="none")).text == "done"
  request = create.call_args.kwargs
  assert request["model"] == "offline-model"
  assert request["messages"] == agent.messages == before
  assert request["tools"] == agent.tools
  assert request["tool_choice"] == "none"
  assert agent.session.logs == []


async def test_repairs_are_grouped_and_leave_history_intact(sender):
  agent, create = sender
  agent.messages = [
      result("orphan", "private evidence"), USER, call("a", "b", "c"),
      result("b", " "), result("b", " "), result("unknown"), USER,
      call("d"), result("d"),
  ]
  before = deepcopy(agent.messages)
  await agent.complete()
  create.assert_awaited_once()
  assert create.call_args.kwargs["messages"] == [
      USER, call("a", "b", "c"), result("b", "(empty tool result)"),
      result("a", "error: no result recorded"), result("c", "error: no result recorded"),
      USER, call("d"), result("d"),
  ]
  assert agent.messages == before
  assert agent.session.logs == ["pele: lint repaired: orphan tool results=2, "
                                "empty tool results=1, duplicate tool results=1, missing tool results=2"]


@pytest.mark.parametrize("content", [None, "", "\t\n", [], [{"type": "text", "text": " "}]])
def test_empty_matched_tool_content_gets_a_placeholder(content):
  clean, repairs = harness.lint_chat_messages([USER, call("a"), result("a", content)])
  assert clean[-1] == result("a", "(empty tool result)")
  assert repairs == {"empty tool results": 1}


@pytest.mark.parametrize(("history", "reason"), [
    (None, "messages must be a list"),
    ([], "must include a user"),
    (["text"], "must be a JSON object"),
    ([{"role": "other", "content": "x"}], "invalid role"),
    ([call("a"), USER], "assistant role must follow"),
    ([USER, {"role": "system", "content": "late"}], "instruction role must precede"),
    ([USER | {"tool_calls": []}], "tool_calls require an assistant"),
    ([{"role": "user"}], "user content is empty"),
    ([USER | {"content": "  "}], "user content is empty"),
    ([USER | {"content": []}], "user content is empty"),
    ([USER | {"content": [{"type": "text", "text": " "}]}], "user content is empty"),
    ([USER | {"content": 1}], "content must be text"),
    ([USER | {"content": [{}]}], "invalid content part"),
    ([USER, call("a") | {"tool_calls": {}}], "tool_calls must be a list"),
    ([USER, call(None)], "tool call id must be a non-empty string"),
    ([USER, call("a", "a")], "repeats an assistant tool call id"),
    ([USER, call("a"), result("a"), USER, call("a")], "repeats an assistant tool call id"),
    ([USER, call("a"), result(" ")], "tool_call_id must be a non-empty string"),
    ([USER, call("a"), result("a", False)], "content must be text"),
    ([USER, call("a"), result("a"), result("a", "different")], "conflicting duplicate tool result"),
    ([USER, call("a"), USER, result("a")], "tool result is outside its assistant turn"),
])
async def test_invalid_history_is_logged_and_stops_before_send(sender, history, reason):
  agent, create = sender
  agent.messages = history
  with pytest.raises(harness.RequestLintError, match=reason) as error:
    await agent.complete()
  create.assert_not_awaited()
  assert agent.session.logs == [f"pele: lint rejected: {error.value}"]


@pytest.mark.parametrize(("tools", "reason"), [
    ({}, "tools must be a list"),
    (["schema"], "must be a function tool object"),
    ([{"type": "function", "function": []}], "function must be a JSON object"),
    ([agent_core.tool("", "x", [])], "function.name is invalid"),
    ([agent_core.tool("bad name", "x", [])], "function.name is invalid"),
    ([agent_core.tool("a" * 65, "x", [])], "function.name is invalid"),
    ([{"type": "function", "function": {"name": "x", "parameters": []}}], "must be an object schema"),
    ([{"type": "function", "function": {"name": "x", "parameters": {"type": "array"}}}],
     "must be an object schema"),
    ([agent_core.tool("x", "first", []), agent_core.tool("x", "second", [])], "repeats a tool name"),
    ([agent_core.tool("x", "x", [], x={"type": {"string"}})], "JSON-serialisable"),
])
async def test_invalid_tools_stop_before_send(sender, tools, reason):
  agent, create = sender
  agent.tools = tools
  with pytest.raises(harness.RequestLintError, match=reason):
    await agent.complete()
  create.assert_not_awaited()
  assert len(agent.session.logs) == 1


@pytest.mark.parametrize("bad_value", [object(), float("nan"), float("inf"), "\ud800"])
async def test_messages_require_strict_utf8_json(sender, bad_value):
  agent, create = sender
  agent.messages = [USER | {"provider_metadata": {"detail": bad_value}}]
  with pytest.raises(harness.RequestLintError, match="JSON-serialisable"):
    await agent.complete()
  create.assert_not_awaited()


async def test_circular_message_is_rejected_before_send(sender):
  agent, create = sender
  agent.messages[0]["metadata"] = agent.messages
  with pytest.raises(harness.RequestLintError, match="JSON-serialisable"):
    await agent.complete()
  create.assert_not_awaited()


async def test_size_cap_counts_full_utf8_body_after_repair_and_cache_marks(sender, monkeypatch):
  agent, create = sender
  monkeypatch.setattr(agent_core, "CACHE_MARK", True)
  agent.messages = [
      {"role": "system", "content": "Check deflection."},
      {"role": "user", "content": "Verify Δ at 40 kN."},
      call("a"),
  ]
  await agent.complete()
  wire = create.call_args.kwargs
  assert wire["messages"][-1] == result("a", [
      {"type": "text", "text": "error: no result recorded", "cache_control": {"type": "ephemeral"}},
  ])
  raw = json.dumps(wire, separators=(",", ":"), ensure_ascii=False)
  size = len(raw.encode("utf-8"))
  assert size > len(raw)
  # A dropped orphan does not count against the cap.
  agent.messages.append(result("orphan", "x" * size))
  monkeypatch.setenv("PELE_MAX_REQUEST_BYTES", str(size))
  await agent.complete()
  assert create.call_args.kwargs == wire
  monkeypatch.setenv("PELE_MAX_REQUEST_BYTES", str(size - 1))
  agent.session.logs.clear()
  with pytest.raises(harness.RequestLintError, match=f"size {size} bytes exceeds limit {size - 1}"):
    await agent.complete()
  assert create.await_count == 2
  assert len(agent.session.logs) == 1
  assert agent.session.logs[0].startswith("pele: lint rejected:")


@pytest.mark.parametrize("limit", ["0", "-1", "unlimited"])
async def test_invalid_size_configuration_is_rejected(sender, monkeypatch, limit):
  agent, create = sender
  monkeypatch.setenv("PELE_MAX_REQUEST_BYTES", limit)
  with pytest.raises(harness.RequestLintError, match="PELE_MAX_REQUEST_BYTES must be a positive integer"):
    await agent.complete()
  create.assert_not_awaited()


async def test_compaction_and_fresh_critic_use_the_same_linter(sender):
  agent, create = sender
  orphan = result("orphan")
  agent.messages = [{"role": "system", "content": "Check the work."}, USER, orphan] + [USER] * 14
  assert await agent.compact()
  assert orphan not in create.call_args.kwargs["messages"]
  assert create.call_args.kwargs["messages"][-1]["content"] == agent_core.SUMMARY_PROMPT
  assert await agent._critic_ask([USER, orphan]) == "done"
  assert create.call_args.kwargs["messages"] == [USER]
  assert create.await_count == 2
  assert [line for line in agent.session.logs if line.startswith("pele: lint")] == [
      "pele: lint repaired: orphan tool results=1",
      "pele: lint repaired: orphan tool results=1",
  ]


async def test_compaction_skips_notes_when_all_older_turns_are_pending_calls(sender):
  agent, create = sender
  system = {"role": "system", "content": "Check the work."}
  agent.messages = [system, USER, *(call(f"pending_{n}") for n in range(14))]
  before = deepcopy(agent.messages)

  assert await agent.compact(force=True) is False
  assert agent.messages == before
  create.assert_not_awaited()


async def test_later_compaction_replaces_the_previous_notes(sender):
  agent, _ = sender
  system = {"role": "system", "content": "Check the work."}
  work = [{"role": "assistant", "content": f"Calculation {n}"} for n in range(14)]
  agent.messages = [system, USER, *work]

  assert await agent.compact()
  previous_notes = agent.messages[2]
  agent.messages.extend(work)
  assert await agent.compact()

  original, notes = [message for message in agent.messages if message["role"] == "user"]
  assert original == USER
  assert notes is not previous_notes


@pytest.fixture
def lenient(sender, monkeypatch):
  monkeypatch.delenv("PELE_REQUEST_LINT", raising=False)
  return sender


def test_mode_defaults_to_repair_and_ignores_garbage(monkeypatch):
  monkeypatch.delenv("PELE_REQUEST_LINT", raising=False)
  assert harness.request_lint_mode() == "repair"
  for raw, want in [("strict", "strict"), (" OFF ", "off"), ("repair", "repair"), ("bogus", "repair"), ("", "repair")]:
    monkeypatch.setenv("PELE_REQUEST_LINT", raw)
    assert harness.request_lint_mode() == want


async def test_default_mode_sends_unrepairable_history_unchanged_with_a_warning(lenient):
  agent, create = lenient
  agent.messages = [call("a"), USER]  # assistant before any user: ambiguous, not repairable
  before = deepcopy(agent.messages)
  assert (await agent.complete()).text == "done"
  assert create.call_args.kwargs["messages"] == before
  assert agent.session.logs == ["pele: lint warning, sending unchanged: messages[0] assistant role must follow a user message"]


async def test_default_mode_oversize_and_bad_limit_only_warn(lenient, monkeypatch):
  agent, create = lenient
  monkeypatch.setenv("PELE_MAX_REQUEST_BYTES", "10")
  await agent.complete()
  monkeypatch.setenv("PELE_MAX_REQUEST_BYTES", "nope")
  await agent.complete()
  assert create.await_count == 2
  assert [line.split(":")[1] for line in agent.session.logs] == [" lint warning, sending unchanged"] * 2


async def test_default_mode_still_applies_and_logs_repairs(lenient):
  agent, create = lenient
  agent.messages = [USER, call("a")]
  await agent.complete()
  assert create.call_args.kwargs["messages"][-1] == result("a", "error: no result recorded")
  assert agent.session.logs == ["pele: lint repaired: missing tool results=1"]


@pytest.mark.parametrize("model", ["other-model", None])
async def test_strict_mode_rejects_a_model_other_than_model_name(sender, model):
  agent, create = sender
  agent.effort["model"] = model
  message = "chat request model must match MODEL_NAME"
  with pytest.raises(harness.RequestLintError, match=message):
    await agent.complete()
  create.assert_not_awaited()
  assert agent.session.logs == [f"pele: lint rejected: {message}"]


@pytest.mark.parametrize("field", ["temperature", "top_p", "top_k", "budget_tokens"])
async def test_strict_mode_rejects_each_unsupported_parameter(sender, field):
  agent, create = sender
  agent.effort[field] = None  # even an explicit null field must be absent from the wire
  message = f"chat request must omit {field}"
  with pytest.raises(harness.RequestLintError, match=message):
    await agent.complete()
  create.assert_not_awaited()
  assert agent.session.logs == [f"pele: lint rejected: {message}"]


@pytest.mark.parametrize("invalid_history", [False, True], ids=["clean", "warn-and-send"])
async def test_repair_mode_enforces_parameters_on_every_send(lenient, invalid_history):
  agent, create = lenient
  agent.effort.update(model="other-model", temperature=0, top_p=1, top_k=2, budget_tokens=4)
  before = agent.effort.copy()
  if invalid_history:
    agent.messages = [call("a"), USER]

  await agent.complete()

  create.assert_awaited_once()
  request = create.call_args.kwargs
  assert request["model"] == "offline-model"
  assert {"temperature", "top_p", "top_k", "budget_tokens"}.isdisjoint(request)
  assert request["reasoning_effort"] == before["reasoning_effort"]
  assert request["max_completion_tokens"] == agent.max_output
  assert agent.effort == before
  warnings = (["pele: lint warning, sending with parameter repairs: "
               "messages[0] assistant role must follow a user message"] if invalid_history else [])
  assert agent.session.logs == warnings + [
      "pele: lint repaired: model set to MODEL_NAME=1, removed temperature=1, "
      "removed top_p=1, removed top_k=1, removed budget_tokens=1"]


async def test_off_mode_skips_the_linter(lenient, monkeypatch):
  agent, create = lenient
  monkeypatch.setenv("PELE_REQUEST_LINT", "off")
  agent.messages = [USER, call("a")]
  agent.effort.update(model="other-model", temperature=0)
  await agent.complete()
  request = create.call_args.kwargs
  assert request["messages"] == [USER, call("a")]
  assert request["model"] == "other-model" and request["temperature"] == 0
  assert agent.session.logs == []
