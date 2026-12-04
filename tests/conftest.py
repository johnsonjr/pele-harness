"""Offline test helpers: a fake taskbridge-like session and xlsx builder."""

import base64
import io
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeSession:
  """In-memory stand-in for taskbridge.Session (no WebSocket)."""

  def __init__(self, instruction="", files=None, time_left=3600.0, workdir="/app"):
    self.instruction = instruction
    self.workdir = workdir
    self.limits = {"exec_timeout_sec": 600}
    self.mcp_servers = []
    self.files = dict(files or {})
    self._left = time_left
    self.logs, self.usages, self.execs = [], [], []
    self.final_message = ""

  def time_left(self):
    return self._left

  async def read_result(self, path):
    if path not in self.files:
      return {"ok": False, "error": f"{path}: No such file or directory"}
    data = self.files[path]
    return {"ok": True, "content_b64": base64.b64encode(data).decode(),
            "size": len(data), "truncated": False}

  async def read_file(self, path):
    return self.files[path]

  async def write_file(self, path, data, append=False):
    data = data.encode() if isinstance(data, str) else data
    self.files[path] = (self.files.get(path, b"") if append else b"") + data
    return len(self.files[path])

  async def exec(self, command, timeout_sec=120):
    self.execs.append(command)
    mv = re.search(r"mv -f '([^']*)' '([^']*)'$", command)
    if mv and mv.group(1) in self.files:  # the atomic-write swap
      self.files[mv.group(2)] = self.files.pop(mv.group(1))
    if command.startswith("find "):
      folder = command.split("'")[1].rstrip("/") + "/"
      n = sum(1 for p, d in self.files.items() if p.startswith(folder) and d)
      return {"exit_code": 0, "output": f"{n}\n", "truncated": False, "timed_out": False}
    return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, model, input_tokens, output_tokens, cache_read_tokens=0):
    self.usages.append((model, input_tokens, output_tokens, cache_read_tokens))


def make_xlsx(sheets):
  """Builds a minimal xlsx: {name: [[cell, ...], ...]} (inline strings)."""
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("[Content_Types].xml", "<Types/>")
    entries, rels = [], []
    for i, (name, rows) in enumerate(sheets.items(), 1):
      entries.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
      rels.append(f'<Relationship Id="rId{i}" Type="worksheet" Target="worksheets/sheet{i}.xml"/>')
      body = "".join(
          "<row>" + "".join(f'<c t="inlineStr"><is><t>{v}</t></is></c>' for v in row) + "</row>"
          for row in rows)
      z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet><sheetData>{body}</sheetData></worksheet>")
    z.writestr("xl/workbook.xml", "<workbook xmlns:r=\"r\"><sheets>" + "".join(entries) + "</sheets></workbook>")
    z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>" + "".join(rels) + "</Relationships>")
  return buf.getvalue()
