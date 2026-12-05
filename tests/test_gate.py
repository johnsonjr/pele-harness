import asyncio
import io
import zipfile

import harness
from conftest import FakeSession, make_xlsx

D = harness.Deliverable


def test_extract_output_not_input():
  text = ("Read the loads from /app/data/loads.csv. Write the cable schedule to "
          "/app/output/schedule.xlsx, and save a short report as report.md. Put drawings in /app/out/dwg/.")
  paths = [d.path for d in harness.extract_deliverables(text)]
  assert paths == ["/app/output/schedule.xlsx", "/app/report.md", "/app/out/dwg/"]


def test_xlsx_populated_and_sheet():
  data = make_xlsx({"Summary": [["a", "1"]], "Empty": []})
  assert harness.inspect_bytes(D("/a.xlsx", sheet="Summary"), data).ok
  o = harness.inspect_bytes(D("/a.xlsx", sheet="Empty"), data)
  assert not o.ok and "no populated" in o.detail
  o = harness.inspect_bytes(D("/a.xlsx", sheet="Missing"), data)
  assert not o.ok and "missing" in o.detail
  assert not harness.inspect_bytes(D("/a.xlsx"), make_xlsx({"S": []})).ok


def test_bad_formats():
  assert not harness.inspect_bytes(D("/a.xlsx"), b"not a zip").ok
  assert not harness.inspect_bytes(D("/a.json"), b"{bad").ok
  assert not harness.inspect_bytes(D("/a.json"), b"{}").ok
  assert not harness.inspect_bytes(D("/a.csv"), b"h1,h2\n").ok
  assert harness.inspect_bytes(D("/a.csv"), b"h1,h2\n1,2\n").ok
  assert not harness.inspect_bytes(D("/a.pdf"), b"hello").ok
  assert harness.inspect_bytes(D("/a.pdf"), b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n").ok
  assert not harness.inspect_bytes(D("/a.py"), b"def (:").ok
  assert not harness.inspect_bytes(D("/a.md"), b"   \n").ok
  assert not harness.inspect_bytes(D("/a.ifc"), b"hello").ok


def test_must_contain_and_docx():
  assert not harness.inspect_bytes(D("/r.md", must_contain=("Conclusion",)), b"# Intro").ok
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("word/document.xml", "<w:document><w:t>Conclusion here</w:t></w:document>")
  assert harness.inspect_bytes(D("/r.docx", must_contain=("conclusion",)), buf.getvalue()).ok


def test_gate_reopens_files_folders_actions():
  s = FakeSession(files={"/app/a.csv": b"x\n1\n", "/app/dwg/1.dxf": b"0\nSECTION\n"})
  reg = harness.ConstraintRegister()
  gate = harness.CompletionGate(s, reg)
  gate.deliverables = [D("/app/a.csv"), D("/app/missing.json"), D("/app/dwg/", "folder"),
                       D("", "action", action="create ticket", evidence="TCK-42")]
  report = asyncio.run(gate.check())
  oks = [o.ok for o in report.observations]
  assert oks == [True, False, True, False]
  gate.note_tool_output('{"id": "TCK-42"}')
  report = asyncio.run(gate.check())
  assert [o.ok for o in report.observations] == [True, False, True, True]
  assert len(gate.history) == 2  # failed observations are kept


def test_constraints_block_gate():
  reg = harness.ConstraintRegister()
  reg.upsert({"id": "vd", "quantity": "voltage drop", "comparator": "<=", "limit": 3, "unit": "%",
              "source_quote": "shall not exceed 3%"})
  assert [c.id for c in reg.blocking()] == ["vd"]  # no value yet
  reg.upsert({"id": "vd", "value": 3.4})
  assert reg.verdicts() == {"vd": "violated"}
  reg.upsert({"id": "vd", "value": 2.9})
  assert reg.blocking() == []
  reg.upsert({"id": "soft", "quantity": "q", "comparator": ">=", "limit": 1, "hard": False})
  assert reg.blocking() == []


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
