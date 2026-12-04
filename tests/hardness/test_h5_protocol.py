"""Area 5: serve protocol v1 compliance (docs/protocol.md), in-process evaluator client."""

import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import time

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

import harness
import taskbridge
from _hard import ROOT, TASK, call, free_port, reply, wait_port

pytestmark = [pytest.mark.area5, pytest.mark.timeout(60)]
BIG = 32 << 20


class Server:
  def __init__(self, handler):
    self.handler, self.port, self.task = handler, free_port(), None

  async def __aenter__(self):
    self.task = asyncio.create_task(taskbridge.serve_forever(self.handler, self.port))
    assert await wait_port(self.port)
    return self

  async def __aexit__(self, *exc):
    self.task.cancel()
    try:
      await self.task
    except (asyncio.CancelledError, Exception):
      pass

  def connect(self):
    return connect(f"ws://127.0.0.1:{self.port}", max_size=BIG, ping_interval=None)


async def recv_json(ws, timeout=10):
  frame = await asyncio.wait_for(ws.recv(), timeout)
  assert isinstance(frame, str), "harness frames must be UTF-8 text frames"
  return json.loads(frame)


class MiniEvaluator:
  """Answers exec/read_file/write_file from an in-memory filesystem until done/error."""

  def __init__(self, files=None, fail_writes=False):
    self.files = dict(files or {})
    self.frames, self.requests = [], []
    self.fail_writes = fail_writes

  async def serve(self, ws, task=None, timeout=20):
    await ws.send(json.dumps(task or TASK))
    while True:
      msg = await recv_json(ws, timeout)
      self.frames.append(msg)
      kind, rid = msg.get("type"), msg.get("id")
      if kind in ("done", "error"):
        return msg
      if kind in ("log", "usage"):
        continue
      self.requests.append(msg)
      assert isinstance(rid, str) and rid, f"request without id: {msg}"
      if kind == "write_file":
        assert msg.get("path") and "content_b64" in msg
        if self.fail_writes:
          res = {"ok": False, "error": "No space left on device"}
        else:
          data = base64.b64decode(msg["content_b64"])
          self.files[msg["path"]] = (self.files.get(msg["path"], b"") if msg.get("append") else b"") + data
          res = {"ok": True, "size": len(self.files[msg["path"]])}
      elif kind == "read_file":
        assert msg.get("path")
        if msg["path"] in self.files:
          d = self.files[msg["path"]]
          res = {"ok": True, "content_b64": base64.b64encode(d).decode(), "size": len(d), "truncated": False}
        else:
          res = {"ok": False, "error": f"{msg['path']}: No such file or directory"}
      elif kind == "exec":
        assert msg.get("command")
        mv = re.search(r"mv -f '([^']*)' '([^']*)'$", msg["command"])
        if mv and mv.group(1) in self.files:  # the atomic-write swap
          self.files[mv.group(2)] = self.files.pop(mv.group(1))
        res = {"ok": True, "exit_code": 0, "output": "0\n", "truncated": False, "timed_out": False}
      else:
        res = {"ok": False, "error": f"unknown type {kind}"}
      await ws.send(json.dumps({"type": "result", "id": rid, **res}))


def scripted_solve(monkeypatch, script, finished=None):
  """Patches harness.build_agent so harness.solve runs a scripted model."""
  real = harness.build_agent

  def build(session, level=None):
    agent = real(session, harness.budget_level("L0"))

    async def complete(tool_choice="auto", reserve=None, head=None):
      if tool_choice == "none":
        return reply("final summary")
      return script.pop(0) if script else reply("final summary")
    agent.complete = complete
    if finished is not None:
      run = agent.run

      async def wrapped():
        try:
          return await run()
        finally:
          finished.set()
      agent.run = wrapped
    return agent
  monkeypatch.setattr(harness, "build_agent", build)
  return harness.solve


# ------------------------------------------------------------- first frame

@pytest.mark.parametrize("frame", [
    "{not json", json.dumps({"instruction": "x"}), json.dumps({"type": "hello"}),
    json.dumps({"type": "task"}), json.dumps({"type": "task", "instruction": 5}), json.dumps([1, 2]),
    "", "null",
])
async def test_bad_first_frame_gets_error(frame):
  async with Server(lambda s: asyncio.sleep(0, "x")) as srv:
    async with srv.connect() as ws:
      await ws.send(frame)
      msg = await recv_json(ws)
      assert msg["type"] == "error" and "task message first" in msg["message"]


async def test_wrong_protocol_version_is_accepted_informational():
  async def handler(s):
    return "ran"
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps({**TASK, "protocol": 2}))
      assert (await recv_json(ws)) == {"type": "done", "final_message": "ran"}


async def test_binary_task_frame_accepted_and_replies_are_text():
  async def handler(s):
    return "ok"
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK).encode())
      assert (await recv_json(ws))["type"] == "done"


async def test_oversize_frame_closes_connection_and_server_survives():
  async def handler(s):
    return "ok"
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send("x" * ((16 << 20) + 1))
      with pytest.raises(ConnectionClosed) as info:
        await asyncio.wait_for(ws.recv(), 10)
      assert info.value.rcvd is None or info.value.rcvd.code == 1009
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      assert (await recv_json(ws))["type"] == "done"


async def test_oversize_result_frame_mid_task_ends_session_cleanly():
  ended = asyncio.Event()

  async def handler(s):
    try:
      await s.read_file("/app/a")
    finally:
      ended.set()
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      req = await recv_json(ws)
      await ws.send(json.dumps({"type": "result", "id": req["id"], "ok": True,
                                "content_b64": "A" * ((16 << 20) + 10)}))
      with pytest.raises(ConnectionClosed):
        await asyncio.wait_for(ws.recv(), 10)
    await asyncio.wait_for(ended.wait(), 10)


# --------------------------------------------------------- mid-task behavior

async def test_out_of_order_results_matched_by_id():
  async def handler(s):
    a, b, c = await asyncio.gather(s.read_file("/app/a"), s.read_file("/app/b"), s.read_file("/app/c"))
    return (a + b + c).decode()
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      reqs = [await recv_json(ws) for _ in range(3)]
      for r in reversed(reqs):
        await ws.send(json.dumps({"type": "result", "id": r["id"], "ok": True, "size": 1, "truncated": False,
                                  "content_b64": base64.b64encode(r["path"][-1].encode()).decode()}))
      assert (await recv_json(ws))["final_message"] == "abc"


async def test_unknown_duplicate_and_garbage_frames_ignored():
  async def handler(s):
    return (await s.read_file("/app/a")).decode()
  async with Server(handler) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      req = await recv_json(ws)
      ok = {"type": "result", "id": req["id"], "ok": True, "size": 2, "truncated": False,
            "content_b64": base64.b64encode(b"hi").decode()}
      for junk in ["{bad", "[]", json.dumps({"type": "result", "id": "999", "ok": True}),
                   json.dumps({"type": "mystery"}), json.dumps({"type": "result"})]:
        await ws.send(junk)
      await ws.send(json.dumps(ok))
      await ws.send(json.dumps(ok))  # duplicate
      assert (await recv_json(ws))["final_message"] == "hi"


async def test_connection_drop_mid_task_then_next_task_runs(monkeypatch):
  finished = asyncio.Event()
  script = [reply("Working", calls=call(1, "bash", command="sleep 1"))]
  solve = scripted_solve(monkeypatch, script, finished)
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      while (await recv_json(ws))["type"] != "exec":
        pass
    await asyncio.wait_for(finished.wait(), 15)  # the handler ended, nothing leaked
    script[:] = []
    async with srv.connect() as ws:
      done = await MiniEvaluator().serve(ws)
      assert done == {"type": "done", "final_message": "final summary"}


async def test_cancel_with_unanswered_request_sends_done_within_grace(monkeypatch):
  solve = scripted_solve(monkeypatch, [reply("Checkpoint: drafting", calls=call(1, "bash", command="make"))])
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      await ws.send(json.dumps(TASK))
      while (await recv_json(ws))["type"] != "exec":
        pass
      t0 = time.monotonic()
      await ws.send(json.dumps({"type": "cancel", "reason": "timeout"}))
      while True:
        msg = await recv_json(ws, timeout=10)
        if msg["type"] in ("done", "error"):
          break
      assert msg["type"] == "done" and msg["final_message"] == "Checkpoint: drafting"
      assert time.monotonic() - t0 < 10


async def test_full_task_loop_writes_reopens_and_finishes(monkeypatch):
  # 3600 s budget: with TASK's 60 s, finish_margin + 120 s exceeds the time left and the gate never sends back
  task = {**TASK, "instruction": "Save the result to /app/out/result.json.",
          "limits": {**TASK["limits"], "agent_timeout_sec": 3600}}
  script = [reply("All done."),  # premature: the gate reopens and sends it back
            reply(calls=call(1, "write_file", path="/app/out/result.json", content='{"vd_pct": 1.885}')),
            reply("Wrote /app/out/result.json.")]
  solve = scripted_solve(monkeypatch, script)
  ev = MiniEvaluator()
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      done = await ev.serve(ws, task)
      assert done == {"type": "done", "final_message": "Wrote /app/out/result.json."}
      with pytest.raises((asyncio.TimeoutError, ConnectionClosed)):
        await asyncio.wait_for(ws.recv(), 0.5)  # nothing after done
  assert ev.files["/app/out/result.json"] == b'{"vd_pct": 1.885}'
  kinds = [r["type"] for r in ev.requests]
  assert kinds.count("read_file") >= 2 and "write_file" in kinds
  assert all(len(json.dumps(f)) < (16 << 20) for f in ev.frames)
  assert any(f["type"] == "log" and "pele:" in f.get("text", "") for f in ev.frames)


async def test_evaluator_write_error_is_reported_to_model_not_fatal(monkeypatch):
  script = [reply(calls=call(1, "write_file", path="/app/a.md", content="x")), reply("could not write")]
  solve = scripted_solve(monkeypatch, script)
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      done = await MiniEvaluator(fail_writes=True).serve(ws)
      assert done["type"] == "done"


async def test_model_path_with_nul_never_reaches_the_wire(monkeypatch):
  script = [reply(calls=call(1, "read_file", path="/app/a\x00b")), reply("done")]
  solve = scripted_solve(monkeypatch, script)
  ev = MiniEvaluator()
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      done = await ev.serve(ws)
  assert done["type"] == "done"
  assert not any("\x00" in (r.get("path") or "") for r in ev.requests)


async def test_invalid_declared_path_is_refused_not_fatal(monkeypatch):  # F-24
  script = [reply(calls=call(1, "pele_declare_deliverables", deliverables=[{"path": "/app/bad\x00name.json"}])),
            reply("done")]
  solve = scripted_solve(monkeypatch, script)
  task = {**TASK, "limits": {**TASK["limits"], "agent_timeout_sec": 3600}}
  ev = MiniEvaluator()
  async with Server(solve) as srv:
    async with srv.connect() as ws:
      done = await ev.serve(ws, task)
  assert done == {"type": "done", "final_message": "done"}
  assert not any("\x00" in (r.get("path") or "") for r in ev.requests)


def test_real_serve_py_subprocess_speaks_protocol(tmp_path):
  port = free_port()
  env = {**os.environ, "PORT": str(port), "MODEL_NAME": "claude-opus-5-5",
         "MODEL_BASE_URL": "http://127.0.0.1:9/v1", "MODEL_API_KEY": "none"}
  t0 = time.monotonic()
  proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "serve.py")], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
  try:
    line = proc.stdout.readline()
    listen_sec = time.monotonic() - t0
    assert f"listening on {port}" in line and listen_sec < 120

    async def probe():
      async with connect(f"ws://127.0.0.1:{port}", ping_interval=None) as ws:
        await ws.send("{bad")
        return json.loads(await asyncio.wait_for(ws.recv(), 10))
    assert asyncio.run(probe())["type"] == "error"
  finally:
    proc.terminate()
    proc.wait(10)
