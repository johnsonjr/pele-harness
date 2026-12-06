"""Area 1: completion gate reopen-and-verify on a real filesystem."""

import asyncio
import os
import posixpath
import time

import pytest
from hypothesis import given, strategies as st

import harness
from _hard import FsSession, make_xlsx

pytestmark = pytest.mark.area1
D = harness.Deliverable


def gate_for(tmp_path, *deliverables, files=None):
  s = FsSession(tmp_path)
  for rel, data in (files or {}).items():
    path = s.p(rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
      fh.write(data)
  g = harness.CompletionGate(s, harness.ConstraintRegister())
  g.deliverables = [D(s.p(d.path) if d.path and not d.path.startswith("/") else d.path,
                      d.kind, sheet=d.sheet, must_contain=d.must_contain, action=d.action,
                      evidence=d.evidence) for d in deliverables]
  return s, g


def observe(tmp_path, d, files=None):
  _, g = gate_for(tmp_path, d, files=files)
  return asyncio.run(g.check()).observations[0]


# ---------------------------------------------------------------- pass cases

def test_missing_file_fails(tmp_path):
  o = observe(tmp_path, D("out/a.json"))
  assert not o.ok and "cannot reopen" in o.detail


def test_zero_byte_fails(tmp_path):
  o = observe(tmp_path, D("out/a.csv"), {"out/a.csv": b""})
  assert not o.ok and "empty" in o.detail


def test_whitespace_only_fails(tmp_path):
  assert not observe(tmp_path, D("r.md"), {"r.md": b" \n\t\r\n"}).ok


def test_wrong_path_fails_even_if_file_exists_elsewhere(tmp_path):
  o = observe(tmp_path, D("out/result.json"), {"output/result.json": b'{"a": 1}'})
  assert not o.ok


def test_directory_instead_of_file_fails(tmp_path):
  os.makedirs(tmp_path / "out" / "a.json")
  o = observe(tmp_path, D("out/a.json"))
  assert not o.ok and "cannot reopen" in o.detail


def test_dangling_symlink_fails(tmp_path):
  os.symlink(tmp_path / "nowhere.json", tmp_path / "a.json")
  assert not observe(tmp_path, D("a.json")).ok


@pytest.mark.parametrize("name,data", [
    ("a.xlsx", b"a,b\n1,2\n"),               # csv content, xlsx name
    ("a.csv", make_xlsx({"S": [["1"]]})),    # zip content, csv name
    ("a.jpg", b"\x89PNG\r\n\x1a\n" + b"0" * 10),
    ("a.png", b"\xff\xd8\xff\xe0" + b"0" * 10),
    ("a.pdf", b"<html>not a pdf</html>"),
    ("a.json", b"\xff\xfe\x00garbage"),
    ("a.md", b"\xff\xfe\xfd\xfc"),             # invalid UTF-8
    ("a.docx", b"PK\x03\x04truncated zip"),
    ("a.py", b"def broken(:\n"),
    ("a.ifc", b"not ifc"),
    ("a.dxf", b"0\nEOF\n"),
    ("a.pptx", make_xlsx({"S": [["1"]]})),   # a zip without slides
])
def test_wrong_format_or_garbage_fails(tmp_path, name, data):
  assert not observe(tmp_path, D(name), {name: data}).ok


@pytest.mark.parametrize("name,data", [
    ("a.json", b'{"vd_pct": 1.885}'),
    ("a.csv", b"circuit,vd\nB-01,1.885\n"),
    ("a.md", "Résumé — 電圧降下 1.885 %".encode()),
    ("a.pdf", b"%PDF-1.7\n1 0 obj\n%%EOF\n"),
    ("a.py", b"print(1)\n"),
    ("a.ifc", b"ISO-10303-21;\nHEADER;\n"),
])
def test_valid_content_passes(tmp_path, name, data):
  assert observe(tmp_path, D(name), {name: data}).ok


def test_xlsx_shared_strings_and_sheet_names(tmp_path):
  data = make_xlsx({"Cable & Schedule": [["B-01", "1.885"]], "Empty": []}, shared=True)
  assert observe(tmp_path, D("a.xlsx", sheet="Cable & Schedule"), {"a.xlsx": data}).ok
  assert not observe(tmp_path, D("a.xlsx", sheet="Empty"), {"a.xlsx": data}).ok
  assert not observe(tmp_path, D("a.xlsx", sheet="cable & schedule"), {"a.xlsx": data}).ok  # exact name


def test_xlsx_only_empty_cells_fails(tmp_path):
  assert not observe(tmp_path, D("a.xlsx"), {"a.xlsx": make_xlsx({"S": [[None, None]]})}).ok


def test_unicode_paths(tmp_path):
  for rel in ("résumé.md", "電圧/報告.md", "o'brien report.md"):
    assert observe(tmp_path, D(rel), {rel: b"# ok\nthe body"}).ok, rel


def test_unicode_and_quote_folder(tmp_path):
  o = observe(tmp_path, D("o'brien 図/", "folder"), {"o'brien 図/a.txt": b"x"})
  assert o.ok, o.detail


def test_folder_empty_files_only_fails(tmp_path):
  o = observe(tmp_path, D("dwg/", "folder"), {"dwg/a.dxf": b"", "dwg/b.dxf": b""})
  assert o.ok is False
  assert (o.detail, o.size) == ("folder missing or empty", 0)


def test_folder_missing_fails(tmp_path):
  o = observe(tmp_path, D("dwg/", "folder"))
  assert o.ok is False
  assert (o.detail, o.size) == ("folder missing or empty", 0)


def test_gate_folder_member_count_cap(tmp_path):
  folder = tmp_path / "drawings"
  folder.mkdir()
  for i in range(998):
    (folder / f"{i}.dxf").write_bytes(b"0\nSECTION\n")
  _, gate = gate_for(tmp_path, D("drawings/", "folder"))
  for count, reported in [(999, 999), (1000, 1000), (1001, 1000)]:
    (folder / f"{count - 1}.dxf").write_bytes(b"0\nSECTION\n")
    report = asyncio.run(gate.check())
    [o] = report.observations
    assert report.passed is True
    assert o.ok is True
    assert (o.detail, o.size) == (f"folder with {reported} non-empty files", 0)


@pytest.mark.parametrize("size,ok,detail", [
    (9_999_999, False, "only headings, no body text"),
    (10_000_000, False, "only headings, no body text"),
    (10_000_001, True, "10000001 bytes (too large to inspect fully)"),
])
def test_gate_at_evaluator_read_cap(tmp_path, size, ok, detail):
  heading = b"# report\n"
  _, gate = gate_for(tmp_path, D("big.md"), files={"big.md": heading + b" " * (size - len(heading))})
  report = asyncio.run(gate.check())
  [o] = report.observations
  assert report.passed is ok
  assert o.ok is ok
  assert (o.path, o.detail, o.size) == (str(tmp_path / "big.md"), detail, size)


def test_must_contain_is_case_insensitive(tmp_path):
  assert observe(tmp_path, D("r.md", must_contain=("VOLTAGE DROP",)), {"r.md": b"voltage drop 1.9%"}).ok
  assert not observe(tmp_path, D("r.md", must_contain=("voltage drop",)), {"r.md": b"PASS PASS PASS"}).ok


def test_action_requires_exact_evidence(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket", evidence="TCK-42"))
  assert not asyncio.run(g.check()).observations[0].ok
  g.note_tool_output("created TCK-42")
  assert asyncio.run(g.check()).observations[0].ok


@pytest.mark.parametrize("new_outputs,ok", [(49, True), (50, False), (51, False)])
def test_action_evidence_ring_buffer_drops_old(tmp_path, new_outputs, ok):
  _, g = gate_for(tmp_path, D("", "action", action="a", evidence="ID-OLD"))
  g.note_tool_output("ID-OLD")
  for i in range(new_outputs):
    g.note_tool_output(f"other {i}")
  report = asyncio.run(g.check())
  [o] = report.observations
  assert report.passed is ok
  assert o.ok is ok
  if ok:
    assert o.detail == "action 'a' confirmed by a tool result"
  else:
    assert o.detail == "action 'a': evidence not found in any successful tool result"


@pytest.mark.parametrize("evidence_distance,ok", [(19_999, True), (20_000, True), (20_001, False)])
def test_action_evidence_must_fit_in_tool_output_tail(tmp_path, evidence_distance, ok):
  _, g = gate_for(tmp_path, D("", "action", action="a", evidence="ID-OLD"))
  g.note_tool_output("created ID-OLD" + " " * (evidence_distance - len("ID-OLD")))
  [o] = asyncio.run(g.check()).observations
  assert o.ok is ok
  if ok:
    assert o.detail == "action 'a' confirmed by a tool result"
  else:
    assert o.detail == "action 'a': evidence not found in any successful tool result"


def test_gate_report_keeps_history_and_text(tmp_path):
  s, g = gate_for(tmp_path, D("a.json"))
  asyncio.run(g.check())
  with open(s.p("a.json"), "w") as fh:
    fh.write('{"x": 1}')
  r = asyncio.run(g.check())
  assert len(g.history) == 2 and not g.history[0].passed and r.passed
  assert "OK" in r.text()


@given(st.text(max_size=400))
def test_extractor_never_raises_and_paths_are_absolute(text):
  for d in harness.extract_deliverables(text, "/app"):
    assert d.path.startswith("/")
    assert posixpath.normpath(d.path.rstrip("/")) == d.path.rstrip("/")


@given(st.from_regex(r"(Write|Save|Export) (the )?(result|report) to /app/[a-z]{1,8}/[a-z]{1,8}\.(json|csv|xlsx|md)\.", fullmatch=True))
def test_extractor_finds_simple_output_sentences(text):
  paths = [d.path for d in harness.extract_deliverables(text, "/app")]
  assert len(paths) == 1 and not paths[0].endswith(".")


# ------------------------------------------------------ findings (strict xfail)

def test_symlink_deliverable_flagged(tmp_path):
  (tmp_path / "real.json").write_bytes(b'{"a": 1}')
  os.symlink(tmp_path / "real.json", tmp_path / "a.json")
  assert not observe(tmp_path, D("a.json")).ok


def test_huge_garbage_xlsx_fails(tmp_path):
  with open(tmp_path / "a.xlsx", "wb") as fh:
    fh.truncate(11_000_000)  # sparse zeros, not a zip
  assert not observe(tmp_path, D("a.xlsx")).ok


@pytest.mark.parametrize("name,data", [
    ("r.md", b"TODO"), ("r.md", b"TBD"), ("r.md", b"Lorem ipsum dolor sit amet"),
    ("r.txt", b"[placeholder]"), ("a.json", b'{"result": null}'), ("a.csv", b"circuit,vd\nTBD,TBD\n"),
])
def test_placeholder_only_fails(tmp_path, name, data):
  assert not observe(tmp_path, D(name), {name: data}).ok


def test_nul_bytes_fail(tmp_path):
  assert not observe(tmp_path, D("r.md"), {"r.md": b"\x00" * 64}).ok


def test_header_only_pdf_fails(tmp_path):
  assert not observe(tmp_path, D("a.pdf"), {"a.pdf": b"%PDF-"}).ok


def test_stale_file_flagged(tmp_path):
  s = FsSession(tmp_path)
  path = s.p("out/a.json")
  os.makedirs(os.path.dirname(path))
  with open(path, "w") as fh:
    fh.write('{"template": true}')
  old = time.time() - 86400
  os.utime(path, (old, old))
  h = harness.Harness(s, harness.budget_level("L0"))
  h.gate.deliverables = [D(path)]
  assert not asyncio.run(h.run_gate()).passed


def test_folder_kind_on_a_file_fails(tmp_path):
  assert not observe(tmp_path, D("dwg.txt/", "folder"), {"dwg.txt": b"x"}).ok


def test_header_only_sheet_fails(tmp_path):
  data = make_xlsx({"Schedule": [["circuit", "vd_pct"]]})
  assert not observe(tmp_path, D("a.xlsx", sheet="Schedule"), {"a.xlsx": data}).ok


def test_trivial_action_evidence_rejected(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket", evidence="1"))
  g.note_tool_output('{"error": "permission denied", "code": 401}')
  assert not asyncio.run(g.check()).observations[0].ok


def test_action_with_no_recorded_evidence(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket"))
  report = asyncio.run(g.check())
  [o] = report.observations
  assert report.passed is False
  assert o.ok is False
  assert (o.path, o.detail, o.size) == ("", "action 'create ticket' has no recorded evidence", 0)


def test_extract_ignores_negated_path():
  paths = [d.path for d in harness.extract_deliverables(
      "Do not write to /app/input.csv; write results to /app/out.json.")]
  assert paths == ["/app/out.json"]


def test_extract_backticked_path_with_space():
  paths = [d.path for d in harness.extract_deliverables("Save the report as `my report.md`.")]
  assert paths == ["/app/my report.md"]


def test_extract_dot_relative_path():
  paths = [d.path for d in harness.extract_deliverables("Write output to ./out/a.json.")]
  assert paths == ["/app/out/a.json"]


# ------------------------------------------------ fixed findings (were strict xfail)

class RaisingSession(FsSession):
  """read_result raises like taskbridge does for an invalid request."""

  async def read_result(self, path):
    import taskbridge  # pylint: disable=import-outside-toplevel
    if "bad" in path:
      raise taskbridge.TaskError("read_file: the path holds a NUL byte")
    return await super().read_result(path)


def test_gate_survives_taskerror_per_deliverable(tmp_path):  # F-24
  s = RaisingSession(tmp_path)
  good = s.p("good.txt")
  with open(good, "w") as fh:
    fh.write("real content")
  h = harness.Harness(s, harness.budget_level("L0"))
  h.gate.deliverables = [D(s.p("bad.txt")), D(good)]
  report = asyncio.run(h.run_gate())
  assert [o.ok for o in report.observations] == [False, True]
  assert "cannot reopen: TaskError" in report.observations[0].detail


def test_gate_survives_valueerror_from_nul_path(tmp_path):  # F-24
  s = FsSession(tmp_path)
  g = harness.CompletionGate(s, harness.ConstraintRegister())
  o = asyncio.run(g.observe(D(s.p("a\x00b.json"))))
  assert not o.ok and "cannot reopen" in o.detail


@pytest.mark.parametrize("path", ["a\x00b", "/app/a\x00b", "bad\nname", "\ud800.txt", "", "  ", "/", ".",
                                  "../x.txt", "sub/../../x.txt", "/app/../etc/passwd", None, 7])
def test_declare_rejects_bad_paths(tmp_path, path):  # F-24
  s = FsSession(tmp_path)
  h = harness.Harness(s, harness.budget_level("L0"))
  before = list(h.gate.deliverables)
  out = h.declare({"deliverables": [{"path": path}]})
  assert out.startswith("error")
  assert h.gate.deliverables == before


@pytest.mark.parametrize("path", ["out/a.json", "a.json", "/app/out/a.json", "/tmp/x.txt", "sub/../a.txt",
                                  "folder/"])
def test_declare_accepts_clean_paths(tmp_path, path):  # F-24
  s = FsSession(tmp_path)
  h = harness.Harness(s, harness.budget_level("L0"))
  if ".." in path:
    path = "sub/./a.txt"
  assert h.declare({"deliverables": [{"path": path}]}).startswith("declared:")


def test_declare_one_bad_path_declares_nothing(tmp_path):  # F-24
  s = FsSession(tmp_path)
  h = harness.Harness(s, harness.budget_level("L0"))
  assert h.declare({"deliverables": [{"path": "a.txt"}, {"path": "x\x00y"}]}).startswith("error")
  assert h.gate.deliverables == []


def test_cancel_is_not_swallowed_by_the_gate(tmp_path):  # F-24 guard
  import taskbridge  # pylint: disable=import-outside-toplevel

  class Cancelling(FsSession):
    async def read_result(self, path):
      raise taskbridge.Cancelled()

  s = Cancelling(tmp_path)
  g = harness.CompletionGate(s, harness.ConstraintRegister())
  with pytest.raises(taskbridge.Cancelled):
    asyncio.run(g.observe(D(s.p("a.txt"))))


# ------------------------------------------------ guard tests for the Dec 5 gate fixes
@pytest.mark.parametrize("name,data,detail", [
    ("r.md", b"N/A", "content is only placeholder text or empty"),
    ("r.md", b"# Report\n", "only headings, no body text"),
    ("r.md", b"# Report\n## Results\n\n## Notes\n", "only headings, no body text"),
    ("r.md", b"# Report\nTODO\nTBD\n", "the body is only placeholder lines"),
    ("r.md", b"---\n", "content is only placeholder text or empty"),
    ("r.txt", b"...", "content is only placeholder text or empty"),
    ("r.txt", b"???", "content is only placeholder text or empty"),
    ("r.md", b"Intro.\n\nLorem ipsum dolor sit amet, consectetur.\n\nOutro.", "contains lorem ipsum filler"),
    ("r.md", b"Dear {{ client_name }}, the schedule is attached.",
     "contains an unfilled template marker '{{ client_name }}'"),
    ("r.md", b"The voltage drop is [INSERT VALUE] percent.",
     "contains an unfilled template marker '[INSERT VALUE]'"),
    ("r.md", b"<placeholder> and more words here", "contains an unfilled template marker '<placeholder>'"),
    ("a.json", b'{"a": null, "b": [], "c": ""}', "JSON holds only null, empty or placeholder values"),
    ("a.json", b'{"a": {"b": {}}}', "JSON holds only null, empty or placeholder values"),
    ("a.json", b'["TBD", null]', "JSON holds only null, empty or placeholder values"),
    ("a.csv", b"a,b\n,\n-,N/A\n", "every CSV data cell is a placeholder"),
    ("a.csv", b"a,b\nTODO,TODO\n", "every CSV data cell is a placeholder"),
])
def test_more_stub_shapes_fail(tmp_path, name, data, detail):  # F-03
  o = observe(tmp_path, D(name), {name: data})
  assert o.ok is False
  assert (o.detail, o.size) == (detail, len(data))


@pytest.mark.parametrize("name,data", [
    ("r.md", b"42"), ("r.txt", b"yes"), ("r.md", b"# Report\nVoltage drop 1.885 %."),
    ("r.md", b"The task list is done. A TODO for later: nothing."),
    ("a.json", b'{"a": 0}'), ("a.json", b'{"ok": false}'), ("a.json", b'[0]'),
    ("a.csv", b"a,b\n0,none\n"), ("a.csv", b"a,b\nB-01,1.885\n,\n"),
    ("r.md", b"Notes on the lorem of the grid"),  # one word of the stub is not the stub
])
def test_real_small_outputs_still_pass(tmp_path, name, data):  # F-03 guard against false fails
  o = observe(tmp_path, D(name), {name: data})
  assert o.ok is True
  assert (o.detail, o.size) == (f"{name.split('.')[-1]}, {len(data)} bytes", len(data))


def test_placeholder_docx_and_xlsx_fail(tmp_path):  # F-03
  import io, zipfile  # pylint: disable=import-outside-toplevel
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("word/document.xml", "<w:document><w:p><w:t>Lorem ipsum dolor</w:t></w:p></w:document>")
  doc = buf.getvalue()
  o = observe(tmp_path, D("a.docx"), {"a.docx": doc})
  assert o.ok is False
  assert (o.detail, o.size) == ("content is only placeholder text or empty", len(doc))
  sheet = make_xlsx({"S": [["circuit", "vd_pct"], ["TBD", "TBD"], [None, "-"]]})
  o = observe(tmp_path, D("a.xlsx", sheet="S"), {"a.xlsx": sheet})
  assert o.ok is False
  assert (o.detail, o.size) == ("sheet 'S': every data cell is a placeholder", len(sheet))


def test_xlsx_header_only_variants_and_good_sheets(tmp_path):  # F-08
  good = [make_xlsx({"S": [["circuit", "vd_pct"], ["B-01", "1.885"]]}),
          make_xlsx({"S": [["B-01", "1.885"]]}),  # one data row with a number
          make_xlsx({"S": [["circuit", "vd"], ["B-01", "ok"]]}, shared=True),
          make_xlsx({"S": [["total", "4.63"]]})]
  for i, data in enumerate(good):
    o = observe(tmp_path, D("a.xlsx", sheet="S"), {"a.xlsx": data})
    assert o.ok is True, i
    assert (o.detail, o.size) == ("xlsx, populated sheets: ['S']", len(data))
  bad = make_xlsx({"S": [["circuit", "vd_pct"]]}, shared=True)  # shared strings are read too
  o = observe(tmp_path, D("a.xlsx"), {"a.xlsx": bad})
  assert o.ok is False
  assert (o.detail, o.size) == ("sheet 'S': only a header row, no data row", len(bad))
  two = make_xlsx({"Empty": [["h1", "h2"]], "Data": [["h1", "h2"], ["1", "2"]]})
  o = observe(tmp_path, D("a.xlsx"), {"a.xlsx": two})
  assert o.ok is True
  assert (o.detail, o.size) == ("xlsx, populated sheets: ['Empty', 'Data']", len(two))


@pytest.mark.parametrize("name,data", [("r.md", b"# Title\nbody\x00more"), ("a.csv", b"a,b\n1,2\x00\n")])
def test_nul_inside_real_text_fails(tmp_path, name, data):  # F-04
  o = observe(tmp_path, D(name), {name: data})
  assert o.ok is False
  assert (o.detail, o.size) == ("contains NUL bytes (not text)", len(data))


@pytest.mark.parametrize("data,ok", [
    (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n%%EOF\n", True),
    (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n", False),  # no EOF
    (b"%PDF-1.4\n%%EOF\n", False),  # no object
    (b"%PDF-1.4\n1 0 obj\n" + b"x" * 5000 + b"\n%%EOF", True),
    (b"%PDF-1.4\n%%EOF\n" + b"x" * 5000 + b"1 0 obj", False),  # EOF not in the last 1 KB
])
def test_pdf_trailer_and_objects(tmp_path, data, ok):  # F-05
  o = observe(tmp_path, D("a.pdf"), {"a.pdf": data})
  assert o.ok is ok
  detail = "pdf" if ok else "pdf is cut short (no %%EOF trailer or no objects)"
  assert (o.detail, o.size) == (detail, len(data))


def test_symlink_message_and_regular_file_pass(tmp_path):  # F-01
  (tmp_path / "real.json").write_bytes(b'{"a": 1}')
  os.symlink(tmp_path / "real.json", tmp_path / "a.json")
  o = observe(tmp_path, D("a.json"))
  assert not o.ok and "symlink" in o.detail
  assert observe(tmp_path, D("real.json")).ok


def test_symlinked_folder_member_not_flagged_only_deliverable_files(tmp_path):  # F-01 scope
  os.makedirs(tmp_path / "d")
  (tmp_path / "d" / "x.txt").write_bytes(b"x")
  os.symlink(tmp_path / "d" / "x.txt", tmp_path / "d" / "y.txt")
  assert observe(tmp_path, D("d/", "folder")).ok


class NoExec(FsSession):
  async def exec(self, command, timeout_sec=120):
    raise RuntimeError("no shell")


class OddExec(FsSession):
  async def exec(self, command, timeout_sec=120):
    return {"exit_code": 0, "output": "garbage\n|||\n"}


@pytest.mark.parametrize("cls", [NoExec, OddExec])
def test_file_checks_never_fail_a_good_file_when_exec_is_unusable(tmp_path, cls):  # F-01/F-06 are hints
  s = cls(tmp_path)
  (tmp_path / "a.json").write_bytes(b'{"a": 1}')
  h = harness.Harness(s, harness.budget_level("L0"))
  h.gate.deliverables = [D(s.p("a.json"))]
  assert asyncio.run(h.run_gate()).passed


def test_fresh_file_passes_and_stale_check_needs_the_clock(tmp_path):  # F-06
  s = FsSession(tmp_path)
  path = s.p("a.json")
  with open(path, "w") as fh:
    fh.write('{"a": 1}')
  old = time.time() - 86400
  os.utime(path, (old, old))
  # direct gate with no elapsed clock: stale check is off
  g = harness.CompletionGate(s, harness.ConstraintRegister())
  g.deliverables = [D(path)]
  assert asyncio.run(g.check()).passed
  # with a clock the same file fails, and a file written during the task passes
  g = harness.CompletionGate(s, harness.ConstraintRegister(), elapsed=lambda: 30.0)
  g.deliverables = [D(path)]
  o = asyncio.run(g.check()).observations[0]
  assert not o.ok and "before this task started" in o.detail
  now = time.time() - 10
  os.utime(path, (now, now))
  assert asyncio.run(g.check()).passed
  # a task that has run 2 days long accepts a 1-day-old file
  g = harness.CompletionGate(s, harness.ConstraintRegister(), elapsed=lambda: 2 * 86400.0)
  g.deliverables = [D(path)]
  os.utime(path, (old, old))
  assert asyncio.run(g.check()).passed


def test_gate_costs_one_extra_exec_per_check(tmp_path):  # the stat call is batched
  s = FsSession(tmp_path)
  for n in ("a.json", "b.json"):
    with open(s.p(n), "w") as fh:
      fh.write('{"a": 1}')
  g = harness.CompletionGate(s, harness.ConstraintRegister(), elapsed=lambda: 5.0)
  g.deliverables = [D(s.p("a.json")), D(s.p("b.json"))]
  asyncio.run(g.check())
  assert len(s.execs) == 1 and s.execs[0].count("a.json") == 1


def _evidence_gate(tmp_path, evidence):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket", evidence=evidence))
  return g


@pytest.mark.parametrize("evidence,output,ok", [
    ("TICKET-1234", '{"id": "TICKET-1234", "status": "created"}', True),
    ("1234", '{"id": 1234}', True),
    ("1234", '{"id": 12345}', False),  # not a whole token
    ("1234", '{"id": "x-1234"}', False),
    ("id 1234", 'created: id 1234 ok', True),
    ("TICKET-1234", '{"error": "TICKET-1234 not found"}', False),  # errors prove nothing
    ("TICKET-1234", '{"isError": true, "content": "TICKET-1234"}', False),
    ("TICKET-1234", "Error: TICKET-1234 failed", False),
    ("TICKET-1234", "HTTP 500 TICKET-1234", False),
    ("1", '{"id": 1}', False),  # too short
    ("ab", "ab", False),
    (" abc ", '{"id": "abc"}', True),
    ("abcd", '{"id": "abcd"}', True),
    ("   ", "anything", False),
    ("TICKET-1234", '{"error": null, "id": "TICKET-1234"}', True),  # a null error is not an error
])
def test_action_evidence_rules(tmp_path, evidence, output, ok):  # F-09
  g = _evidence_gate(tmp_path, evidence)
  g.note_tool_output(output)
  report = asyncio.run(g.check())
  [o] = report.observations
  assert report.passed is ok
  assert o.ok is ok
  assert (o.path, o.size) == ("", 0)
  if ok:
    assert o.detail == "action 'create ticket' confirmed by a tool result"
  elif len(evidence.strip()) < 3:
    assert o.detail == ("action 'create ticket': evidence is too short to prove anything"
                        " (quote at least 3 characters of a tool result)")
  else:
    assert o.detail == "action 'create ticket': evidence not found in any successful tool result"


def test_action_evidence_any_one_good_output_is_enough(tmp_path):  # F-09
  g = _evidence_gate(tmp_path, "TICKET-9")
  g.note_tool_output('{"error": "TICKET-9 denied"}')
  assert not asyncio.run(g.check()).observations[0].ok
  g.note_tool_output('{"id": "TICKET-9"}')
  assert asyncio.run(g.check()).observations[0].ok


# ------------------------------------------------ F-10, F-11, F-12 (drafted by Codex, reviewed)
@pytest.mark.parametrize("negation", ["Do not", "Don't", "Don’t", "Never", "Must not", "Without",
                                      "Cannot", "Can't", "Should not", "Shouldn't"])
def test_negation_ends_at_next_clause(negation):
  text = f"{negation} overwrite 'old copy.md', but save ./new.md."
  assert [d.path for d in harness.extract_deliverables(text)] == ["/app/new.md"]


@pytest.mark.parametrize("quote", ["'", '"', "`"])
def test_mixed_relative_and_quoted_paths_preserve_order(quote):
  text = f"Save ./a.csv, {quote}../draft files/my report.md{quote} and ../b.json."
  paths = [d.path for d in harness.extract_deliverables(text, "/work/task")]
  assert paths == ["/work/task/a.csv", "/work/draft files/my report.md", "/work/b.json"]


def test_negation_is_clause_local_not_sentence_wide():  # F-10, tighter than Codex
  # "and write" starts a new clause, so the second path is kept
  assert [d.path for d in harness.extract_deliverables(
      "Do not write to /app/a.csv and write to /app/b.csv.")] == ["/app/b.csv"]
  # "and /app/b.csv" stays in the negated clause (no new output verb)
  assert [d.path for d in harness.extract_deliverables(
      "Do not write to /app/a.csv and /app/b.csv.")] == []
  # a later positive clause after a semicolon is kept
  assert [d.path for d in harness.extract_deliverables(
      "Do not write to /app/input.csv; write results to /app/out.json.")] == ["/app/out.json"]
  # negation after the first path does not un-write the first path
  assert [d.path for d in harness.extract_deliverables(
      "Write to /app/a.json and don't write to /app/b.json.")] == ["/app/a.json"]


def test_apostrophe_in_dont_does_not_steal_a_quoted_path():  # F-11 review
  assert [d.path for d in harness.extract_deliverables(
      "Don't overwrite 'old copy.md', but save ./new.md.")] == ["/app/new.md"]
  assert [d.path for d in harness.extract_deliverables(
      "Save as `o'brien report.md`.")] == ["/app/o'brien report.md"]


def test_dotdot_resolves_against_workdir_and_respects_path_problem():  # F-12 review
  # legal walk-up is resolved, then kept
  assert [d.path for d in harness.extract_deliverables(
      "Write output to ../b.json.", "/work/task")] == ["/work/b.json"]
  # the same walk-up into a forbidden eval path is dropped after resolve
  assert [d.path for d in harness.extract_deliverables(
      "Write results to ./../../eval/secret.json and to ./ok.json.", "/app")] == ["/app/ok.json"]
  # ./ still resolves inside the workdir
  assert [d.path for d in harness.extract_deliverables(
      "Write output to ./out/a.json.", "/app")] == ["/app/out/a.json"]
