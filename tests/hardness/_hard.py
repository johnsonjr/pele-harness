"""Shared helpers for the hardness suite (no conftest name clash with tests/conftest.py)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import socket
import subprocess
import sys
import types
import zipfile
from xml.sax.saxutils import escape, quoteattr

import logging

from hypothesis import HealthCheck, settings

# wait_port() opens bare TCP probes; silence the handshake-failed noise they cause
logging.getLogger("websockets.server").setLevel(logging.CRITICAL)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
  sys.path.insert(0, ROOT)
KIT_REPO = "/workspace/pele-comp/repos/ple"

settings.register_profile("dev", max_examples=100, deadline=None,
                          suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("ci", max_examples=300, deadline=None,
                          suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))

READ_LIMIT = 10_000_000  # evaluator returns at most 10 MB per read (docs/protocol.md)


class FsSession:
  """A task container stand-in backed by a real directory (workdir = tmp dir).

  Container paths are real absolute paths, so symlinks, directories, sparse
  files, unicode names and mtimes behave as on a Linux container. read_result
  follows the evaluator contract: ok/content_b64/size/truncated, 10 MB cap.
  """

  def __init__(self, workdir, instruction="", time_left=3600.0):
    self.workdir = str(workdir)
    self.instruction = instruction
    self.limits = {"exec_timeout_sec": 600}
    self.mcp_servers = []
    self.final_message = ""
    self._left = time_left
    self.logs, self.usages, self.execs = [], [], []

  def time_left(self):
    return self._left() if callable(self._left) else self._left

  def p(self, rel):
    return os.path.join(self.workdir, rel)

  async def read_result(self, path):
    try:
      with open(path, "rb") as fh:
        data = fh.read(READ_LIMIT + 1)
      size = os.path.getsize(path)
    except OSError as exc:
      return {"ok": False, "error": f"{path}: {exc.strerror}"}
    return {"ok": True, "content_b64": base64.b64encode(data[:READ_LIMIT]).decode(),
            "size": size, "truncated": size > READ_LIMIT}

  async def read_file(self, path):
    with open(path, "rb") as fh:
      return fh.read()

  async def write_file(self, path, data, append=False):
    data = data.encode() if isinstance(data, str) else data
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "ab" if append else "wb") as fh:
      fh.write(data)
    return os.path.getsize(path)

  async def exec(self, command, timeout_sec=120):
    self.execs.append(command)
    proc = subprocess.run(["bash", "-c", command], cwd=self.workdir, capture_output=True,
                          text=True, timeout=timeout_sec)
    return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr,
            "truncated": False, "timed_out": False}

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, model, input_tokens, output_tokens, cache_read_tokens=0):
    self.usages.append((model, input_tokens, output_tokens, cache_read_tokens))


def make_xlsx(sheets, shared=False):
  """Minimal xlsx: {name: [[cell, ...], ...]}; shared=True uses a sharedStrings part."""
  buf = io.BytesIO()
  strings = []
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("[Content_Types].xml", "<Types/>")
    entries, rels = [], []
    for i, (name, rows) in enumerate(sheets.items(), 1):
      entries.append(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>')
      rels.append(f'<Relationship Id="rId{i}" Type="worksheet" Target="worksheets/sheet{i}.xml"/>')
      body = ""
      for row in rows:
        cells = ""
        for v in row:
          if v is None:
            cells += '<c r="A1"/>'
          elif shared:
            strings.append(escape(str(v)))
            cells += f'<c t="s"><v>{len(strings) - 1}</v></c>'
          else:
            cells += f'<c t="inlineStr"><is><t>{escape(str(v))}</t></is></c>'
        body += f"<row>{cells}</row>"
      z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet><sheetData>{body}</sheetData></worksheet>")
    z.writestr("xl/workbook.xml", '<workbook xmlns:r="r"><sheets>' + "".join(entries) + "</sheets></workbook>")
    z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>" + "".join(rels) + "</Relationships>")
    if shared:
      z.writestr("xl/sharedStrings.xml", "<sst>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
  return buf.getvalue()


def reply(text="", calls=None, finish=None):
  """A scripted agent_core Reply stand-in."""
  calls = calls or {}
  msg = {"role": "assistant", "content": text or None}
  if calls:
    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                          "function": {"name": c["name"], "arguments": c["arguments"]}}
                         for c in calls.values()]
  return types.SimpleNamespace(text=text, calls=calls,
                               finish=finish or ("tool_calls" if calls else "stop"),
                               usage=None, message=lambda: msg)


def call(i, name, **args):
  return {str(i): {"id": f"c{i}", "name": name, "arguments": json.dumps(args)}}


def free_port():
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


async def wait_port(port, timeout=10.0):
  loop = asyncio.get_running_loop()
  end = loop.time() + timeout
  while loop.time() < end:
    try:
      _, w = await asyncio.open_connection("127.0.0.1", port)
      w.close()
      return True
    except OSError:
      await asyncio.sleep(0.05)
  return False


TASK = {"type": "task", "protocol": 1, "session": "t1", "instruction": "x", "workdir": "/app",
        "limits": {"agent_timeout_sec": 60, "exec_timeout_sec": 600,
                   "max_output_bytes": 100000, "max_write_bytes": 10000000},
        "mcp_servers": []}
