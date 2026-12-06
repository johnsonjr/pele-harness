"""B16: run the real harness and OpenAI SDK against a scripted loopback model."""

import asyncio
import json

import openai
import pytest

import agent_core
import harness
import taskbridge
from tools.chaos_proxy import ChaosProxy, Completion, HTTPError

pytestmark = [pytest.mark.area5, pytest.mark.timeout(4)]

MODEL = "chaos-model"
FINAL = "The result is 42."
TASK_BUDGET = 2.0


class RecordingEvaluator:
  """Record evaluator frames without starting a separate WebSocket server."""

  def __init__(self):
    self.frames = []

  async def send(self, frame):
    self.frames.append(json.loads(frame))


def model_client(proxy):
  return openai.AsyncOpenAI(
      base_url=proxy.base_url, api_key="offline", max_retries=0, timeout=3,
      http_client=openai.DefaultAsyncHttpxClient(trust_env=False),
  )


async def run_agent(monkeypatch, *steps):
  monkeypatch.setattr(agent_core, "MODEL", MODEL)
  monkeypatch.setattr(agent_core, "CACHE_MARK", False)
  monkeypatch.setenv("PELE_BUDGET_LEVEL", "L0")
  monkeypatch.setenv("MAX_OUTPUT_TOKENS", "32000")
  evaluator = RecordingEvaluator()
  with ChaosProxy(*steps) as proxy:
    async with model_client(proxy) as client:
      monkeypatch.setattr(agent_core, "client", client)
      session = taskbridge.Session(evaluator, {
          "instruction": "Report the result of the calculation.",
          "workdir": "/app",
          "limits": {"agent_timeout_sec": TASK_BUDGET},
      })
      answer = await asyncio.wait_for(harness.solve(session), timeout=TASK_BUDGET + 0.5)
      assert session.time_left() > 0, "harness returned after the task deadline"
      assert answer and answer.strip()
  return answer, proxy.requests, evaluator.frames


@pytest.mark.parametrize("fault", [
    pytest.param(HTTPError(429, retry_after=1), id="429"),
    pytest.param(HTTPError(500), id="500"),
    pytest.param(HTTPError(503), id="503"),
    pytest.param(Completion("Unfinished output", cut=True), id="stream-cut"),
])
async def test_transient_failure_retries_current_turn(monkeypatch, fault):
  monkeypatch.setattr(agent_core, "RETRY_WAITS", (0.01,))
  answer, requests, frames = await run_agent(monkeypatch, fault, Completion(FINAL))

  assert answer == FINAL
  first, retry = requests
  assert first == retry
  assert first["model"] == MODEL and first["stream"] is True
  assert any("again in" in frame.get("text", "") for frame in frames)
  assert [frame for frame in frames if frame["type"] == "usage"] == [{
      "type": "usage", "model": MODEL, "input_tokens": 10, "output_tokens": 2,
      "cache_read_tokens": 0,
  }]


async def test_slow_response_leaves_time_to_request_a_final_summary(monkeypatch):
  answer, requests, _ = await run_agent(
      monkeypatch, Completion("Too late", delay=4), Completion(FINAL),
  )

  assert answer == FINAL
  work, summary = requests
  assert work["tool_choice"] == "auto"
  assert summary["tool_choice"] == "none"
  assert summary["messages"][-1]["content"].startswith("Time is almost up.")


async def test_retry_that_cannot_fit_leaves_a_fallback_final_message(monkeypatch):
  answer, requests, frames = await run_agent(monkeypatch, HTTPError(503), HTTPError(503))

  assert answer.startswith("Final status (written by the harness:")
  assert [request["tool_choice"] for request in requests] == ["auto", "none"]
  assert sum("no time left to wait" in frame.get("text", "") for frame in frames) == 2


@pytest.mark.parametrize("fault, error", [
    pytest.param(Completion(tool="bash", arguments='{"command":'),
                 "the arguments are not a valid JSON object", id="malformed-arguments"),
    pytest.param(Completion(tool="missing_tool"),
                 "there is no tool named missing_tool", id="unknown-tool"),
])
async def test_invalid_tool_call_is_reported_back_to_model(monkeypatch, fault, error):
  answer, requests, frames = await run_agent(monkeypatch, fault, Completion(FINAL))

  assert answer == FINAL
  _, followup = requests
  assistant_turn, tool_result = followup["messages"][-2:]
  call, = assistant_turn["tool_calls"]
  assert call["function"] == {"name": fault.tool, "arguments": "{}"}
  assert tool_result["role"] == "tool" and tool_result["tool_call_id"] == call["id"]
  assert tool_result["content"].startswith(f"error: {error}")
  assert all(frame["type"] in ("log", "usage") for frame in frames)


async def test_repeated_empty_replies_get_two_nudges_then_a_final_message(monkeypatch):
  answer, requests, _ = await run_agent(monkeypatch, Completion(), Completion(), Completion())

  assert answer.startswith("Final status (written by the harness:")
  initial, first_nudge, second_nudge = [request["messages"] for request in requests]
  assert first_nudge[:-1] == initial
  assert second_nudge[:-1] == first_nudge
  assert first_nudge[-1] == second_nudge[-1]
  assert first_nudge[-1]["role"] == "user"
  assert "summary of the deliverables" in first_nudge[-1]["content"]


async def test_context_length_400_retries_with_a_smaller_output_limit(monkeypatch):
  fault = HTTPError(400, "This model's maximum context length is 8192 tokens, "
                    "and you requested 2048 input tokens.", code="context_length_exceeded")
  answer, requests, _ = await run_agent(monkeypatch, fault, Completion(FINAL))

  assert answer == FINAL
  original, retry = requests
  assert original["max_completion_tokens"] == 32000
  assert retry == {**original, "max_completion_tokens": 5120}


async def test_non_streaming_completions_and_retry_after_header():
  with ChaosProxy(HTTPError(429, retry_after=1), Completion(FINAL)) as proxy:
    async with model_client(proxy) as client:
      request = {"model": MODEL, "messages": [{"role": "user", "content": "Calculate."}]}
      with pytest.raises(openai.RateLimitError) as exc:
        await client.chat.completions.create(**request)
      assert exc.value.response.headers["Retry-After"] == "1"
      reply = await client.chat.completions.create(**request)

  assert reply.choices[0].message.content == FINAL
  assert reply.choices[0].finish_reason == "stop"
  first, second = proxy.requests
  assert first == second
  assert not first.get("stream")
