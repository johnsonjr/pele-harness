import asyncio
import io
import zipfile

import pytest

import harness
from conftest import FakeSession, make_xlsx

D = harness.Deliverable


def test_extract_output_not_input():
  text = ("Read the loads from /app/data/loads.csv. Write the cable schedule to "
          "/app/output/schedule.xlsx, and save a short report as report.md. Put drawings in /app/out/dwg/.")
  paths = [d.path for d in harness.extract_deliverables(text)]
  assert paths == ["/app/output/schedule.xlsx", "/app/report.md", "/app/out/dwg/"]


def test_xlsx_populated_and_sheet():
  data = make_xlsx({"Summary": [["a", "1"]], "Empty": [], "Notes": [["Title"]], "Stubs": [["h"], ["TODO"]]})
  cases = [
      ("Summary", True, "xlsx, populated sheets: ['Summary', 'Notes', 'Stubs']"),
      ("Empty", False, "sheet 'Empty' has no populated cell"),
      ("Missing", False, "sheet 'Missing' is missing (sheets: ['Empty', 'Notes', 'Stubs', 'Summary'])"),
      ("Notes", False, "sheet 'Notes': only a header row, no data row"),
      ("Stubs", False, "sheet 'Stubs': every data cell is a placeholder"),
  ]
  for sheet, ok, detail in cases:
    o = harness.inspect_bytes(D("/a.xlsx", sheet=sheet), data)
    assert o.ok is ok
    assert (o.path, o.detail, o.size) == ("/a.xlsx", detail, len(data))
  empty = make_xlsx({"S": []})
  o = harness.inspect_bytes(D("/a.xlsm"), empty)
  assert o.ok is False
  assert (o.path, o.detail, o.size) == ("/a.xlsm", "no sheet has a populated cell", len(empty))


def test_xlsm_counts_data_after_empty_and_placeholder_rows():
  data = make_xlsx({"Loads": [["Load", "Units"], [], ["TODO", "N/A"], ["0", "kN"]]})
  o = harness.inspect_bytes(D("/a.xlsm"), data)
  assert o.ok is True
  assert (o.path, o.detail, o.size) == ("/a.xlsm", "xlsx, populated sheets: ['Loads']", len(data))


@pytest.mark.parametrize("path,data,detail", [
    ("/a.xlsx", b"not a zip", "not a valid .xlsx (zip) file"),
    ("/a.json", b"{bad", "cannot parse as .json: JSONDecodeError: "
     "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
    ("/a.json", b"{}", "JSON is empty"),
    ("/a.csv", b"h1,h2\n", "CSV has a header but no data row"),
    ("/a.pdf", b"hello", "does not start with %PDF-"),
    ("/a.py", b"def (:", "cannot parse as .py: SyntaxError: invalid syntax (a.py, line 1)"),
    ("/a.md", b"   \n", "file is empty"),
    ("/a.md", b"\xff", "cannot parse as .md: UnicodeDecodeError: "
     "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"),
    ("/a.ifc", b"hello", "IFC lacks the ISO-10303-21 header"),
    ("/a.dxf", b"0\nEOF\n", "DXF has no SECTION"),
])
def test_bad_formats(path, data, detail):
  o = harness.inspect_bytes(D(path), data)
  assert o.ok is False
  assert (o.path, o.detail, o.size) == (path, detail, len(data))


def test_must_contain_and_docx():
  data = b"# Intro\nThe LOAD was measured."
  o = harness.inspect_bytes(D("/r.md", must_contain=("Conclusion", "load", "Units")), data)
  assert o.ok is False
  assert (o.detail, o.size) == ("md lacks required text: ['Conclusion', 'Units']", len(data))
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("word/document.xml", "<w:document><w:t>Conclusion here</w:t></w:document>")
  data = buf.getvalue()
  o = harness.inspect_bytes(D("/r.docx", must_contain=("conclusion", "HERE")), data)
  assert o.ok is True
  assert (o.detail, o.size) == (f"docx, {len(data)} bytes", len(data))
  o = harness.inspect_bytes(D("/r.docx", must_contain=("units",)), data)
  assert o.ok is False
  assert (o.detail, o.size) == ("docx lacks required text: ['units']", len(data))


def test_gate_reopens_files_folders_actions():
  s = FakeSession(files={"/app/a.csv": b"x\n1\n", "/app/dwg/1.dxf": b"0\nSECTION\n"})
  reg = harness.ConstraintRegister()
  gate = harness.CompletionGate(s, reg)
  gate.deliverables = [D("/app/a.csv"), D("/app/missing.json"), D("/app/dwg/", "folder"),
                       D("", "action", action="create ticket", evidence="TCK-42")]
  first = asyncio.run(gate.check())
  assert first.passed is False
  assert first.text() == (
      "- OK   /app/a.csv: csv, 4 bytes\n"
      "- FAIL /app/missing.json: cannot reopen: /app/missing.json: No such file or directory\n"
      "- OK   /app/dwg/: folder with 1 non-empty files\n"
      "- FAIL (action): action 'create ticket': evidence not found in any successful tool result")
  gate.note_tool_output('{"id": "TCK-42"}')
  s.files["/app/missing.json"] = b'{"v": 1}'
  second = asyncio.run(gate.check())
  assert second.passed is True
  assert second.text() == (
      "- OK   /app/a.csv: csv, 4 bytes\n"
      "- OK   /app/missing.json: json, 8 bytes\n"
      "- OK   /app/dwg/: folder with 1 non-empty files\n"
      "- OK   (action): action 'create ticket' confirmed by a tool result")
  assert len(gate.history) == 2
  assert gate.history[0] is first and gate.history[1] is second
  assert first.passed is False


@pytest.mark.parametrize("age,ok", [(149, True), (150, True), (151, False)])
def test_gate_stale_file_slack_boundary(age, ok, monkeypatch):
  path = "/app/result.json"
  s = FakeSession(files={path: b'{"v": 1}'})

  async def exec_stat(command, timeout_sec):
    return {"exit_code": 0, "output": f"1000\n{1000 - age}|regular file|{path}\n"}

  monkeypatch.setattr(s, "exec", exec_stat)
  gate = harness.CompletionGate(s, harness.ConstraintRegister(), elapsed=lambda: 30.0)
  gate.deliverables = [D(path)]
  report = asyncio.run(gate.check())
  [o] = report.observations
  assert report.passed is ok
  assert o.ok is ok
  assert (o.path, o.size) == (path, 8)
  if ok:
    assert o.detail == "json, 8 bytes"
  else:
    assert o.detail == ("was last modified 2 min ago, before this task started: it looks like an"
                        " untouched template or input; write the real result to it")


@pytest.mark.parametrize("length", [199, 200, 201])
@pytest.mark.parametrize("raises", [False, True])
def test_gate_read_error_is_bounded(length, raises, monkeypatch):
  s = FakeSession()
  path = "/app/report.md"
  message = "x" * length

  async def read_result(path):
    if raises:
      raise ValueError(message)
    return {"ok": False, "error": message}

  monkeypatch.setattr(s, "read_result", read_result)
  gate = harness.CompletionGate(s, harness.ConstraintRegister())
  gate.deliverables = [D(path)]
  report = asyncio.run(gate.check())
  [o] = report.observations
  assert report.passed is False
  assert o.ok is False
  category = "ValueError: " if raises else ""
  assert (o.path, o.detail, o.size) == (path, f"cannot reopen: {category}{'x' * min(length, 200)}", 0)


def test_gate_status_reports_the_inspection_verdict_and_reason():
  path = "/app/schedule.csv"
  s = FakeSession(files={path: b"load,unit\nTODO,N/A\n"})
  h = harness.Harness(s, harness.budget_level("L0"))
  h.gate.deliverables = [D(path)]
  assert asyncio.run(h.gate_status()) == "FAIL\n- FAIL /app/schedule.csv: every CSV data cell is a placeholder"
  s.files[path] = b"load,unit\n0,kN\n"
  assert asyncio.run(h.gate_status()) == "PASS\n- OK   /app/schedule.csv: csv, 15 bytes"


def test_constraints_block_gate():
  reg = harness.ConstraintRegister()
  gate = harness.CompletionGate(FakeSession(), reg)
  reg.upsert({"id": "vd", "quantity": "voltage drop", "comparator": "<=", "limit": 3, "unit": "%",
              "source_quote": "shall not exceed 3%"})
  assert [c.id for c in reg.blocking()] == ["vd"]  # no value yet
  report = asyncio.run(gate.check())
  assert report.passed is False
  assert report.text() == "- FAIL constraint vd (voltage drop <= 3 %): unknown, value None"
  reg.upsert({"id": "vd", "value": 3.4})
  assert reg.verdicts() == {"vd": "violated"}
  report = asyncio.run(gate.check())
  assert report.passed is False
  assert report.text() == "- FAIL constraint vd (voltage drop <= 3 %): violated, value 3.4"
  reg.upsert({"id": "vd", "value": 2.9})
  assert reg.blocking() == []
  reg.upsert({"id": "soft", "quantity": "q", "comparator": ">=", "limit": 1, "hard": False})
  assert reg.blocking() == []
  report = asyncio.run(gate.check())
  assert report.passed is True
  assert report.text() == "- no deliverables declared"


def test_constraint_errors():
  h = harness.Harness(FakeSession("x"), harness.budget_level("L0"))
  assert h.constraint({"id": "a", "quantity": "q", "comparator": "~", "limit": 1}).startswith("error")
  assert h.constraint({"id": "", "limit": 1}).startswith("error")
  assert h.constraint({"id": "b", "quantity": "q", "comparator": "<", "limit": "nan"}).startswith("error")


def test_artifact_log_first_ok():
  t = [0.0]
  log = harness.ArtifactLog(lambda: t[0])
  O = harness.Observation
  t[0] = 10
  assert log.record([O("/a", True, ""), O("/b", False, "")]) == ["/a"]
  t[0] = 20
  assert log.record([O("/a", True, ""), O("/b", True, "")]) == ["/b"]
  assert log.summary() == {"first_ok_sec": {"/a": 10.0, "/b": 20.0}, "first_all_ok_sec": 20.0}
