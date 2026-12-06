"""Exercise the submission entry point with a scripted loopback evaluator and model."""

import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import struct
import sys

import pytest

from tools.chaos_proxy import ChaosProxy, Completion

pytestmark = [pytest.mark.area5, pytest.mark.timeout(8)]

SERVE = Path(__file__).resolve().parents[1] / "serve.py"
MODEL = "claude-opus-5-5"
REPORT = "/app/report.json"
REPORT_BYTES = b'{"result": 42}\n'
INPUT = "/app/input.txt"
PROBE = "printf 42"
PROBE_ERROR = "evaluator could not start the command"
STAT = f"date +%s; stat -c '%Y|%F|%n' -- '{REPORT}' 2>/dev/null; true"
TASK = {"type": "task", "protocol": 1, "session": "offline-e2e", "workdir": "/app",
        "instruction": "Calculate the result and provide a JSON report.", "mcp_servers": [],
        "limits": {"agent_timeout_sec": 600, "exec_timeout_sec": 60}}


@asynccontextmanager
async def entry_point(model_url, budget_level):
  with socket.socket() as reservation:
    reservation.bind(("127.0.0.1", 0))
    port = reservation.getsockname()[1]
  # A clean environment keeps the child independent of local proxy and model settings.
  env = {"PORT": str(port), "MODEL_NAME": MODEL, "MODEL_BASE_URL": model_url,
         "PELE_BUDGET_LEVEL": budget_level, "PELE_REQUEST_LINT": "strict"}
  if "COVERAGE_PROCESS_CONFIG" in os.environ:
    env["COVERAGE_PROCESS_CONFIG"] = os.environ["COVERAGE_PROCESS_CONFIG"]
  proc = await asyncio.create_subprocess_exec(
      sys.executable, str(SERVE), env=env, stdout=asyncio.subprocess.PIPE,
      stderr=asyncio.subprocess.STDOUT)
  try:
    startup = await asyncio.wait_for(proc.stdout.readline(), 3)
    assert startup == f"listening on {port}\n".encode(), startup.decode(errors="replace")
    yield port
  finally:
    if proc.returncode is None:
      proc.send_signal(signal.SIGINT)  # taskbridge exits cleanly, including coverage shutdown
      try:
        await asyncio.wait_for(proc.wait(), 0.5)
      except TimeoutError:
        proc.kill()
        await proc.wait()


@asynccontextmanager
async def evaluator_socket(port):
  """Minimal stdlib WebSocket client for the server's uncompressed text frames."""
  reader, writer = await asyncio.open_connection("127.0.0.1", port)
  try:
    key = base64.b64encode(os.urandom(16)).decode()
    writer.write((f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                  "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    status, *headers = (await reader.readuntil(b"\r\n\r\n")).strip().split(b"\r\n")
    assert status.startswith(b"HTTP/1.1 101 "), status
    fields = {name.lower(): value.strip() for name, value in (h.split(b":", 1) for h in headers)}
    digest = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
    assert fields[b"sec-websocket-accept"] == base64.b64encode(digest)
    yield reader, writer
  finally:
    writer.close()
    await writer.wait_closed()


async def send_json(writer, message):
  payload = json.dumps(message).encode()
  mask = os.urandom(4)
  size = len(payload)
  length = bytes([0x80 | size]) if size < 126 else b"\xfe" + struct.pack("!H", size)
  writer.write(b"\x81" + length + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)))
  await writer.drain()


async def recv_json(reader):
  opcode, size = await reader.readexactly(2)
  assert opcode == 0x81 and not size & 0x80, (opcode, size)
  if size in (126, 127):
    size = int.from_bytes(await reader.readexactly(2 if size == 126 else 8), "big")
  return json.loads(await reader.readexactly(size))


def exec_result(output=""):
  return {"exit_code": 0, "output": output, "truncated": False, "timed_out": False}


class Evaluator:
  def __init__(self, *, files=None, instruction=TASK["instruction"], fail_exec=False,
               cancel=False, budget=600, withhold=None):
    self.files = dict(files or {})
    self.instruction = instruction
    self.fail_exec = fail_exec
    self.cancel = cancel
    self.budget = budget
    self.withhold = withhold
    self.requests = []
    self.logs = []

  def tool_result(self, request):
    kind = request["type"]
    if kind == "read_file":
      data = self.files[request["path"]]
      return {"ok": True, "content_b64": base64.b64encode(data).decode(),
              "size": len(data), "truncated": False}
    if kind == "write_file":
      assert request["path"] == REPORT + ".pele-tmp" and request["append"] is False
      data = base64.b64decode(request["content_b64"], validate=True)
      self.files[request["path"]] = data
      return {"ok": True, "size": len(data)}
    assert kind == "exec", request
    command = request["command"]
    if command == PROBE:
      return {"ok": False, "error": PROBE_ERROR} if self.fail_exec else exec_result("42")
    if command.endswith(f"mv -f '{REPORT}.pele-tmp' '{REPORT}'"):
      self.files[REPORT] = self.files.pop(REPORT + ".pele-tmp")
      return exec_result()
    assert command == STAT and REPORT in self.files, request
    return exec_result(f"1000\n1000|regular file|{REPORT}\n")

  async def run(self, reader, writer):
    limits = {**TASK["limits"], "agent_timeout_sec": self.budget}
    await send_json(writer, {**TASK, "instruction": self.instruction, "limits": limits})
    while True:
      frame = await recv_json(reader)
      if frame["type"] == "done":
        return frame["final_message"]
      assert frame["type"] != "error", frame
      if frame["type"] == "log":
        self.logs.append(frame["text"])
      elif frame["type"] == "usage":
        assert frame["model"] == MODEL
      else:
        assert isinstance(frame["id"], str) and frame["id"]
        self.requests.append(frame)
        if self.cancel:
          assert len(self.requests) == 1
          assert frame["type"] == "exec" and frame["command"] == PROBE
          await send_json(writer, {"type": "cancel", "reason": "timeout"})
        elif frame["type"] != self.withhold:
          await send_json(writer, {"type": "result", "id": frame["id"], **self.tool_result(frame)})


def tool(name, *, text="", **args):
  return Completion(text=text, tool=name, arguments=json.dumps(args))


WRITE = tool("write_file", path="report.json", content=REPORT_BYTES.decode())
DECLARE = tool("pele_declare_deliverables", deliverables=[{"path": "report.json", "must_contain": ["42"]}])


async def run_task(evaluator, *steps, budget_level="L0"):
  with ChaosProxy(*steps) as proxy:
    async with asyncio.timeout(6), entry_point(proxy.base_url, budget_level) as port, evaluator_socket(port) as ws:
      async with asyncio.timeout(evaluator.budget):
        answer = await evaluator.run(*ws)
    requests = proxy.requests
  assert len(requests) == len(steps)
  for request in requests:
    assert request["model"] == MODEL and request["stream"] is True
    assert {"temperature", "top_p", "top_k", "budget_tokens"}.isdisjoint(request)
  assert not any(line.startswith("harness error") for line in evaluator.logs), evaluator.logs
  return answer, requests


def last_tool_result(request):
  assistant, result = request["messages"][-2:]
  call, = assistant["tool_calls"]
  assert result["role"] == "tool" and result["tool_call_id"] == call["id"]
  return result["content"][0]["text"]  # Claude cache mark on the last message


async def test_serve_writes_declares_and_reopens_a_deliverable():
  evaluator = Evaluator()
  final = f"The result is 42, saved in {REPORT}."
  answer, requests = await run_task(
      evaluator, tool("bash", command=PROBE), WRITE, tool("read_file", path="report.json"),
      DECLARE, Completion(final))

  assert answer == final
  assert evaluator.files == {REPORT: REPORT_BYTES}
  assert last_tool_result(requests[1]).startswith("exit code 0\n42")
  assert last_tool_result(requests[2]).startswith(f"report.json now holds {len(REPORT_BYTES)} bytes")
  assert last_tool_result(requests[3]).startswith(REPORT_BYTES.decode())
  assert last_tool_result(requests[4]).startswith(f"declared:\n- file {REPORT}\n")
  assert any(line.startswith(f"pele: first OK {REPORT} at ") for line in evaluator.logs)
  assert [frame["path"] for frame in evaluator.requests if frame["type"] == "read_file"] == [REPORT] * 3


async def test_serve_continues_after_an_evaluator_tool_error():
  evaluator = Evaluator(files={INPUT: b"42 from input"}, fail_exec=True,
                        instruction="Report the result using the command or the input file.")
  final = "The command failed. The input file gave the result 42."
  answer, requests = await run_task(
      evaluator, tool("bash", command=PROBE), tool("read_file", path="input.txt"), Completion(final))

  assert answer == final
  assert last_tool_result(requests[1]).startswith(f"error: {PROBE_ERROR}\n")
  assert last_tool_result(requests[2]).startswith("42 from input\n")
  assert [frame["type"] for frame in evaluator.requests] == ["exec", "read_file"]
  assert evaluator.files == {INPUT: b"42 from input"}


async def test_serve_uses_the_gate_report_when_the_model_final_is_empty():
  evaluator = Evaluator()
  answer, _ = await run_task(evaluator, WRITE, DECLARE, Completion(), Completion(), Completion())

  assert answer.splitlines() == [
      "Final status (written by the harness: the model gave no closing message).",
      "Deliverables at the last completion check:",
      f"- OK   {REPORT}: json, {len(REPORT_BYTES)} bytes",
  ]
  assert evaluator.files == {REPORT: REPORT_BYTES}


async def test_serve_cancel_releases_pending_exec_and_keeps_visible_text():
  evaluator = Evaluator(cancel=True)
  partial = "I started checking the result."
  answer, _ = await run_task(evaluator, tool("bash", command=PROBE, text=partial))

  assert answer == partial
  assert evaluator.files == {}


async def test_serve_writes_in_finalize_and_sends_done_before_a_stalled_summary():
  evaluator = Evaluator(instruction=f"Write the result to {REPORT}.", budget=2.4)
  answer, requests = await run_task(
      evaluator, Completion("Work arrived too late", delay=4), WRITE,
      Completion("Finalize arrived too late", delay=4), Completion("Summary arrived too late", delay=4),
      budget_level="L1")

  assert evaluator.files == {REPORT: REPORT_BYTES}
  assert answer.splitlines()[-1] == f"- OK   {REPORT}: json, {len(REPORT_BYTES)} bytes"
  assert [request["tool_choice"] for request in requests] == ["auto", "auto", "auto", "none"]
  phase_prompt = requests[1]["messages"][-1]["content"][0]["text"]
  assert phase_prompt.startswith("[PHASE P5 FINALIZE:")
  assert last_tool_result(requests[2]).startswith(f"report.json now holds {len(REPORT_BYTES)} bytes")
  assert "pele: gate skipped (too little time remaining)" in evaluator.logs
  assert "pele: critic skipped (too little time remaining)" in evaluator.logs


async def test_serve_logs_gate_and_critic_skips_with_too_little_time_for_review():
  evaluator = Evaluator(instruction=f"Write the result to {REPORT}.", budget=1.2)
  final = "The result is 42."
  answer, _ = await run_task(evaluator, Completion(final, delay=0.7), budget_level="L1")

  assert answer == final
  assert evaluator.requests == []
  assert "pele: gate skipped (too little time remaining)" in evaluator.logs
  assert "pele: critic skipped (too little time remaining)" in evaluator.logs


async def test_serve_sends_done_when_the_evaluator_leaves_a_tool_unanswered():
  evaluator = Evaluator(budget=0.8, withhold="exec")
  partial = "The calculation is in progress."
  answer, _ = await run_task(evaluator, tool("bash", command=PROBE, text=partial))

  assert answer == partial
  assert [request["type"] for request in evaluator.requests] == ["exec"]
