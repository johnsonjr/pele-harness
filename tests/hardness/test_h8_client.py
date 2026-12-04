"""B12: model-client fault injection (agent_core.Agent.complete), offline.

`stream` is replaced by a scripted fake, so these tests exercise the retry,
remedy and deadline logic without a network or a model.
"""

import asyncio

import openai
import pytest

import agent_core
import harness
from _hard import FsSession, reply

pytestmark = pytest.mark.area5


class Status(openai.APIStatusError):
  """An HTTP error without a real httpx response."""

  def __init__(self, code, message="boom"):  # pylint: disable=super-init-not-called
    Exception.__init__(self, message)
    self.status_code, self.message = code, message


class Conn(openai.OpenAIError):
  pass


def make(tmp_path, steps, time_left=3600.0):
  """An agent whose stream() plays `steps` (exceptions are raised, Replies returned)."""
  s = FsSession(tmp_path, "x", time_left=time_left)
  agent = harness.build_agent(s, harness.budget_level("L0"))
  agent.calls = 0
  agent.sleeps = []

  async def stream(messages, tool_choice, reserve, head):
    agent.calls += 1
    step = steps.pop(0)
    if isinstance(step, BaseException):
      raise step
    return step
  agent.stream = stream
  return s, agent


def done_reply(text="ok"):
  r = agent_core.Reply()
  r.text, r.finish = text, "stop"
  return r


@pytest.fixture(autouse=True)
def fast_sleep(monkeypatch):
  waits = []

  async def fake_sleep(sec):
    waits.append(sec)
  monkeypatch.setattr(agent_core.asyncio, "sleep", fake_sleep)
  return waits


def test_plain_reply_is_returned_and_usage_recorded(tmp_path):
  s, agent = make(tmp_path, [done_reply("hi")])
  assert asyncio.run(agent.complete()).text == "hi"
  assert agent.calls == 1


@pytest.mark.parametrize("code", [408, 409, 429, 500, 502, 503, 529])
def test_transient_http_errors_are_retried(tmp_path, fast_sleep, code):
  s, agent = make(tmp_path, [Status(code), Status(code), done_reply()])
  assert asyncio.run(agent.complete()).text == "ok"
  assert agent.calls == 3 and fast_sleep == list(agent_core.RETRY_WAITS[:2])


@pytest.mark.parametrize("code", [401, 403, 404, 422])
def test_client_errors_are_never_retried(tmp_path, code):
  s, agent = make(tmp_path, [Status(code), done_reply()])
  with pytest.raises(openai.APIStatusError):
    asyncio.run(agent.complete())
  assert agent.calls == 1


def test_unremediable_400_is_not_resent_unchanged(tmp_path):
  s, agent = make(tmp_path, [Status(400, "Invalid value for 'foo'"), done_reply()])
  with pytest.raises(openai.APIStatusError):
    asyncio.run(agent.complete())
  assert agent.calls == 1


def test_400_is_resent_only_after_the_request_changed(tmp_path):
  s, agent = make(tmp_path, [Status(400, "Unsupported parameter: 'max_completion_tokens'. Use 'max_tokens'"),
                             done_reply()])
  before = agent.token_limit
  assert asyncio.run(agent.complete()).text == "ok"
  assert agent.calls == 2 and agent.token_limit != before


def test_the_same_remedy_cannot_loop_forever(tmp_path):
  msg = "Unsupported parameter: 'max_completion_tokens'. Use 'max_tokens'"
  s, agent = make(tmp_path, [Status(400, msg)] * 5 + [done_reply()])
  with pytest.raises(openai.APIStatusError):
    asyncio.run(agent.complete())
  assert agent.calls == 2  # remedy applied once; the repeat is not resent


def test_reasoning_effort_400_drops_the_parameter_then_succeeds(tmp_path):
  s, agent = make(tmp_path, [Status(400, "Unknown parameter: reasoning_effort"), done_reply()])
  agent.effort = {"reasoning_effort": "high"}
  assert asyncio.run(agent.complete()).text == "ok"
  assert agent.effort == {} and agent.calls == 2


def test_context_overflow_compacts_before_retrying(tmp_path):
  s, agent = make(tmp_path, [Status(400, "This model's maximum context length is 1000 tokens"),
                             done_reply()])
  compacted = []

  async def compact(force=False):
    compacted.append(force)
    return True
  agent.compact = compact
  assert asyncio.run(agent.complete()).text == "ok"
  assert agent.calls == 2 and compacted


def test_context_overflow_with_nothing_to_shrink_raises_not_loops(tmp_path):
  s, agent = make(tmp_path, [Status(400, "maximum context length exceeded")] * 4)

  async def compact(force=False):
    return False
  agent.compact = compact
  agent.cut_unread = lambda: False
  agent.output_limit = lambda: agent.max_output  # nothing left to shrink
  with pytest.raises(openai.APIStatusError):
    asyncio.run(agent.complete())
  assert agent.calls == 1


def test_in_stream_bad_request_is_remedied_not_retried_blindly(tmp_path):
  s, agent = make(tmp_path, [agent_core.StreamBadRequest("some invalid_request_error")])
  with pytest.raises(agent_core.StreamBadRequest):
    asyncio.run(agent.complete())
  assert agent.calls == 1


def test_stream_ended_without_finish_is_retried(tmp_path):
  cut = agent_core.Reply()
  cut.text = "partial"
  s, agent = make(tmp_path, [cut, done_reply("whole")])
  assert asyncio.run(agent.complete()).text == "whole"
  assert agent.calls == 2


def test_retries_are_bounded_and_raise_the_last_failure(tmp_path, fast_sleep):
  s, agent = make(tmp_path, [Status(503)] * 20)
  with pytest.raises(openai.APIStatusError):
    asyncio.run(agent.complete())
  assert agent.calls == len(agent_core.RETRY_WAITS) + 1
  assert fast_sleep == list(agent_core.RETRY_WAITS)


def test_no_retry_wait_that_overruns_the_deadline(tmp_path, fast_sleep):
  s, agent = make(tmp_path, [Status(503), done_reply()], time_left=100.0)
  with pytest.raises(agent_core.OutOfTime):
    asyncio.run(agent.complete(reserve=98.0))  # waiting 5 s would cross the reserve
  assert agent.calls == 1 and fast_sleep == []
  assert any("no time left" in line for line in s.logs)


def test_retry_proceeds_when_time_is_enough(tmp_path, fast_sleep):
  s, agent = make(tmp_path, [Status(503), done_reply()], time_left=1000.0)
  assert asyncio.run(agent.complete(reserve=60.0)).text == "ok"
  assert fast_sleep == [agent_core.RETRY_WAITS[0]]


def test_connection_errors_are_retried(tmp_path):
  s, agent = make(tmp_path, [openai.APIError.__new__(openai.APIError), done_reply()])
  assert asyncio.run(agent.complete()).text == "ok"


@pytest.mark.parametrize("err,expected", [
    ({"type": "invalid_request_error", "message": "x"}, agent_core.StreamBadRequest),
    ({"code": "context_length_exceeded", "message": "x"}, agent_core.StreamBadRequest),
    ({"message": "maximum context length is 10 tokens"}, agent_core.StreamBadRequest),
    ({"type": "server_error", "message": "oops"}, agent_core.StreamCut),
    ({}, agent_core.StreamCut),
])
def test_stream_error_classification(err, expected):
  assert isinstance(agent_core.stream_error(err), expected)
