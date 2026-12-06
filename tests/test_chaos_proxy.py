"""B16: run the real harness and OpenAI SDK against a scripted loopback model."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from dataclasses import replace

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
INSTRUCTION = "Report the result of the calculation."
CONTEXT_LIMIT = 16384
OVERFLOW = HTTPError(
    400, f"This model's maximum context length is {CONTEXT_LIMIT} tokens, "
    "and you requested 15800 input tokens.", code="context_length_exceeded",
)
NOTES = "Earlier checks established the inputs and calculation method."


class RecordingEvaluator:
  """Record evaluator frames without starting a separate WebSocket server."""

  def __init__(self):
    self.frames = []
    self.frame_times = []

  async def send(self, frame):
    self.frames.append(json.loads(frame))
    self.frame_times.append(time.monotonic())


def model_client(proxy):
  return openai.AsyncOpenAI(
      base_url=proxy.base_url, api_key="offline", max_retries=0, timeout=3,
      http_client=openai.DefaultAsyncHttpxClient(trust_env=False),
  )


@asynccontextmanager
async def chaos_session(monkeypatch, *steps, budget=TASK_BUDGET):
  monkeypatch.setattr(agent_core, "MODEL", MODEL)
  monkeypatch.setattr(agent_core, "CACHE_MARK", False)
  monkeypatch.setenv("PELE_BUDGET_LEVEL", "L0")
  monkeypatch.setenv("MAX_OUTPUT_TOKENS", "32000")
  with ChaosProxy(*steps) as proxy:
    async with model_client(proxy) as client:
      monkeypatch.setattr(agent_core, "client", client)
      session = taskbridge.Session(RecordingEvaluator(), {
          "instruction": INSTRUCTION,
          "workdir": "/app",
          "limits": {"agent_timeout_sec": budget},
      })
      yield session, proxy


async def run_agent(monkeypatch, *steps, budget=TASK_BUDGET):
  async with chaos_session(monkeypatch, *steps, budget=budget) as (session, proxy):
    answer = await asyncio.wait_for(harness.solve(session), timeout=budget + 0.5)
    assert session.time_left() > 0, "harness returned after the task deadline"
    assert answer and answer.strip()
    return answer, proxy.requests, session.ws.frames


def user_turns(messages):
  return [message for message in messages if message["role"] == "user"]


def tool_rounds(text=""):
  return [
      Completion(text, tool="pele_check", tool_call_id=f"call_{step}",
                 arguments=json.dumps({"name": "sum", "args": {"values": [step, 2]}}),
                 prompt_tokens=step * 1900)
      for step in range(1, 9)
  ]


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
      monkeypatch, Completion("Too late", delay=4), Completion(delay=4), Completion(FINAL),
  )

  assert answer == FINAL
  work, finalize, summary = requests
  assert work["tool_choice"] == finalize["tool_choice"] == "auto"
  assert finalize["messages"][-1]["content"].startswith("[PHASE P5 FINALIZE")
  assert summary["tool_choice"] == "none"
  assert summary["messages"][-1]["content"].startswith("Time is almost up.")


async def test_phase_directives_follow_elapsed_budget(monkeypatch):
  budget = 2.4
  monkeypatch.setattr(harness, "PROBE_CAP_SEC", 0.05)  # Give P1 a window in a short task.
  rounds = [replace(step, delay=delay)
            for step, delay in zip(tool_rounds(), (0.12, 0.43, 0.68, 0.51))]
  answer, requests, frames = await run_agent(
      monkeypatch, *rounds, Completion(delay=4), Completion(FINAL), budget=budget,
  )
  assert answer == FINAL
  phases = ["P1 PLAN", "P2 DRAFT", "P3 OPTIMIZE", "P4 VERIFY", "P5 FINALIZE"]
  for request, phase in zip(requests[1:], phases, strict=True):
    content = request["messages"][-1]["content"]
    assert f"[PHASE {phase}:" in content
    assert all(f"[PHASE {other}:" not in content for other in phases if other != phase)
  assert [frame["text"].split()[2] for frame in frames
          if frame.get("text", "").startswith("pele: phase ")] == [
      "P1_plan", "P2_draft", "P3_optimize", "P4_verify", "P5_finalize",
  ]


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


async def test_long_session_compacts_once_then_finishes(monkeypatch):
  monkeypatch.delenv("PELE_REQUEST_LINT", raising=False)
  monkeypatch.setattr(agent_core, "COMPACT_AT_TOKENS", CONTEXT_LIMIT)
  rounds = tool_rounds("Intermediate calculation. " * 240)
  answer, requests, frames = await run_agent(
      monkeypatch, Completion(), *rounds, OVERFLOW, Completion(NOTES), Completion(FINAL),
  )

  assert answer == FINAL
  *work, rejected, summary, resumed = requests
  assert len(work) == 1 + len(rounds)
  assert all(request["tool_choice"] == "auto" for request in [*work, rejected, resumed])
  assert summary["tool_choice"] == "none"
  summary_prompt = {"role": "user", "content": agent_core.SUMMARY_PROMPT}
  assert summary["messages"][-1] == summary_prompt
  assert summary["messages"][:-1] == rejected["messages"][:len(summary["messages"]) - 1]
  assert all(len(a["messages"]) < len(b["messages"])
             for a, b in zip(work, [*work[1:], rejected]))
  assert len(json.dumps(resumed["messages"])) < len(json.dumps(rejected["messages"]))
  original, latest = user_turns(rejected["messages"])
  assert original["content"] == INSTRUCTION
  assert latest["content"].startswith("Continue the task")
  assert all(user_turns(request["messages"]) == [original, latest] for request in work[1:])
  assert user_turns(summary["messages"]) == [original, latest, summary_prompt]
  kept_original, notes, kept_latest = user_turns(resumed["messages"])
  assert (kept_original, kept_latest) == (original, latest)
  assert notes["content"].endswith(NOTES)
  # The rejected call never delivered the newest tool result to the model.
  assert resumed["messages"][-2:] == rejected["messages"][-2:]
  logs = [frame["text"] for frame in frames if frame["type"] == "log"]
  assert sum(line.startswith("context: replaced ") for line in logs) == 1
  assert not any(line.startswith("pele: lint") for line in logs)


async def test_default_lint_keeps_user_order_and_pending_calls_across_compaction(monkeypatch):
  monkeypatch.delenv("PELE_REQUEST_LINT", raising=False)
  monkeypatch.setattr(agent_core, "COMPACT_AT_TOKENS", CONTEXT_LIMIT)

  def calls(*ids):
    return {"role": "assistant", "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": "read_file", "arguments": json.dumps({"path": call_id})}}
        for call_id in ids
    ]}

  def result(call_id, content):
    return {"role": "tool", "tool_call_id": call_id, "content": content}

  users = [{"role": "user", "content": text}
           for text in (INSTRUCTION, "Use SI units.", "Use SI units.",
                        "Use the revised load case.")]
  partial = calls("pending_a", "answered")
  pending = calls("pending_b", "pending_c")
  recent = calls("pending_d")
  answered = result("answered", "Measured value")
  orphan = result("orphan", "No matching call")
  tail = [{"role": "assistant", "content": f"Calculation {step}: " + "work " * 200}
          for step in range(12)]
  # The normal tool loop answers calls before requesting the next completion.
  # Seed a history with gaps to exercise repair and compaction together.
  history = [users[0], partial, answered, answered, orphan, users[1],
             pending, users[2], users[3], *tail, recent]
  async with chaos_session(
      monkeypatch, OVERFLOW, Completion(NOTES), Completion(FINAL),
  ) as (session, proxy):
    agent = harness.build_agent(session)
    agent.finish_margin = 0
    system = {"role": "system", "content": "Check the calculations."}
    agent.messages = [system, *history]
    assert (await agent.complete()).text == FINAL
    rejected, summary, resumed = proxy.requests

  assert user_turns(rejected["messages"]) == users
  assert user_turns(summary["messages"]) == [
      *users, {"role": "user", "content": agent_core.SUMMARY_PROMPT},
  ]
  assert [message for message in resumed["messages"] if "tool_calls" in message] == [
      partial, pending, recent,
  ]
  original, notes, latest = user_turns(resumed["messages"])
  assert [original, latest] == [users[0], users[-1]]
  assert notes["content"].endswith(NOTES)
  missing = "error: no result recorded"
  expected_results = [answered, *(result(f"pending_{suffix}", missing) for suffix in "abcd")]
  for request in (rejected, resumed):
    assert [message for message in request["messages"] if message["role"] == "tool"] == expected_results
  assert [message for message in agent.messages if message["role"] == "tool"] == [
      answered, answered, orphan,
  ]
  logs = [frame["text"] for frame in session.ws.frames if frame["type"] == "log"]
  assert sum(line.startswith("context: replaced ") for line in logs) == 1
  assert sum(line.startswith("pele: lint repaired: ") for line in logs) == 3


async def test_repeated_429s_back_off_and_leave_deadline_for_final_message(monkeypatch):
  waits = (0.03, 0.06, 1.0)
  budget = 0.8
  monkeypatch.setattr(agent_core, "RETRY_WAITS", waits)
  async with chaos_session(
      monkeypatch, HTTPError(429), HTTPError(429), HTTPError(429),
      Completion("Too late", delay=3), budget=budget,
  ) as (session, proxy):
    answer = await asyncio.wait_for(harness.solve(session), timeout=budget + 0.3)
    assert answer.startswith("Final status (written by the harness:")
    assert session.final_message == answer
    first, second, third, final = proxy.requests
    assert first == second == third
    assert [first["tool_choice"], final["tool_choice"]] == ["auto", "none"]
    retry_logs = [(frame["text"], at) for frame, at in
                  zip(session.ws.frames, session.ws.frame_times)
                  if frame.get("text", "").startswith("model call failed")]
    assert [line.rsplit("); ", 1)[1] for line, _ in retry_logs] == [
        "again in 0.03s", "again in 0.06s", "no time left to wait 1.0s",
    ]
    for (_, before), (_, after), wait in zip(retry_logs, retry_logs[1:], waits):
      assert after - before >= wait


@pytest.mark.parametrize("force", [True, False], ids=["context-400", "proactive"])
async def test_compaction_timeout_still_returns_a_final_message(monkeypatch, force):
  rounds = tool_rounds()
  threshold = CONTEXT_LIMIT if force else rounds[-2].prompt_tokens
  monkeypatch.setattr(agent_core, "COMPACT_AT_TOKENS", threshold)
  fault = [OVERFLOW] if force else []
  answer, requests, frames = await run_agent(
      monkeypatch, *rounds, *fault, Completion(NOTES, delay=3),
      Completion(delay=3), Completion(), budget=1.2,
  )

  assert answer.startswith("Final status (written by the harness:")
  *work, notes, finalize, final = requests
  assert len(work) == len(rounds) + len(fault)
  assert notes["tool_choice"] == final["tool_choice"] == "none"
  assert notes["messages"][-1]["content"] == agent_core.SUMMARY_PROMPT
  assert finalize["tool_choice"] == "auto"
  assert finalize["messages"][-1]["content"].startswith("[PHASE P5 FINALIZE")
  assert final["messages"][-1]["content"].startswith("Time is almost up.")
  assert len(final["messages"]) == 2 + 2 * len(rounds) + 2  # P5 directive and summary prompt.
  if not force:
    assert any(frame.get("text") == "context: notes failed (out of time)" for frame in frames)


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
