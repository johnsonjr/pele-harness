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
    assert observe(tmp_path, D(rel), {rel: b"# ok"}).ok, rel


def test_unicode_and_quote_folder(tmp_path):
  o = observe(tmp_path, D("o'brien 図/", "folder"), {"o'brien 図/a.txt": b"x"})
  assert o.ok, o.detail


def test_folder_empty_files_only_fails(tmp_path):
  o = observe(tmp_path, D("dwg/", "folder"), {"dwg/a.dxf": b"", "dwg/b.dxf": b""})
  assert not o.ok


def test_folder_missing_fails(tmp_path):
  assert not observe(tmp_path, D("dwg/", "folder")).ok


def test_huge_text_file_passes_on_size(tmp_path):
  path = tmp_path / "big.md"
  with open(path, "wb") as fh:
    fh.write(b"# report\n" * 1_200_000)  # ~10.8 MB > 10 MB read cap
  o = observe(tmp_path, D("big.md"))
  assert o.ok and "too large" in o.detail


def test_must_contain_is_case_insensitive(tmp_path):
  assert observe(tmp_path, D("r.md", must_contain=("VOLTAGE DROP",)), {"r.md": b"voltage drop 1.9%"}).ok
  assert not observe(tmp_path, D("r.md", must_contain=("voltage drop",)), {"r.md": b"PASS PASS PASS"}).ok


def test_action_requires_exact_evidence(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket", evidence="TCK-42"))
  assert not asyncio.run(g.check()).observations[0].ok
  g.note_tool_output("created TCK-42")
  assert asyncio.run(g.check()).observations[0].ok


def test_action_evidence_ring_buffer_drops_old(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="a", evidence="ID-OLD"))
  g.note_tool_output("ID-OLD")
  for i in range(60):
    g.note_tool_output(f"other {i}")
  assert not asyncio.run(g.check()).observations[0].ok  # only the last 50 are kept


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

@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-01: a deliverable that is a symlink passes the gate")
def test_symlink_deliverable_flagged(tmp_path):
  (tmp_path / "real.json").write_bytes(b'{"a": 1}')
  os.symlink(tmp_path / "real.json", tmp_path / "a.json")
  assert not observe(tmp_path, D("a.json")).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-02: a file over 10 MB passes on size alone, whatever its format")
def test_huge_garbage_xlsx_fails(tmp_path):
  with open(tmp_path / "a.xlsx", "wb") as fh:
    fh.truncate(11_000_000)  # sparse zeros, not a zip
  assert not observe(tmp_path, D("a.xlsx")).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-03: placeholder-only content passes the gate")
@pytest.mark.parametrize("name,data", [
    ("r.md", b"TODO"), ("r.md", b"TBD"), ("r.md", b"Lorem ipsum dolor sit amet"),
    ("r.txt", b"[placeholder]"), ("a.json", b'{"result": null}'), ("a.csv", b"circuit,vd\nTBD,TBD\n"),
])
def test_placeholder_only_fails(tmp_path, name, data):
  assert not observe(tmp_path, D(name), {name: data}).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-04: NUL-only text content passes")
def test_nul_bytes_fail(tmp_path):
  assert not observe(tmp_path, D("r.md"), {"r.md": b"\x00" * 64}).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-05: a PDF with only the %PDF- header passes (no %%EOF / object check)")
def test_header_only_pdf_fails(tmp_path):
  assert not observe(tmp_path, D("a.pdf"), {"a.pdf": b"%PDF-"}).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-06: a file older than the task start (stale mtime) passes")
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


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-08: a header-only sheet counts as a populated row")
def test_header_only_sheet_fails(tmp_path):
  data = make_xlsx({"Schedule": [["circuit", "vd_pct"]]})
  assert not observe(tmp_path, D("a.xlsx", sheet="Schedule"), {"a.xlsx": data}).ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-09: action evidence is a bare substring; 1-char evidence matches anything")
def test_trivial_action_evidence_rejected(tmp_path):
  _, g = gate_for(tmp_path, D("", "action", action="create ticket", evidence="1"))
  g.note_tool_output('{"error": "permission denied", "code": 401}')
  assert not asyncio.run(g.check()).observations[0].ok


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-10: extractor treats a negated instruction as a deliverable")
def test_extract_ignores_negated_path():
  paths = [d.path for d in harness.extract_deliverables(
      "Do not write to /app/input.csv; write results to /app/out.json.")]
  assert paths == ["/app/out.json"]


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-11: extractor truncates a backticked path with a space")
def test_extract_backticked_path_with_space():
  paths = [d.path for d in harness.extract_deliverables("Save the report as `my report.md`.")]
  assert paths == ["/app/my report.md"]


@pytest.mark.finding
@pytest.mark.xfail(strict=True, reason="F-12: extractor misses ./relative paths")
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
