"""Reopen a small pump sizing package through the same gate used at finish."""

import io
import json
import shlex
import zipfile
from xml.sax.saxutils import escape

import pytest

import harness
from conftest import FakeSession


ROOT = "/work/pump"
CALC = ROOT + "/Pump sizing.xlsx"
REPORT = ROOT + "/Sizing memo.docx"
PDF = ROOT + "/Sizing memo.pdf"
SCHEDULE = ROOT + "/out/pump_schedule.csv"
RESULTS = ROOT + "/out/results.json"
RESULTS_SHEET = "Results & Checks"
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006"
CONTENT_TYPE = "application/vnd.openxmlformats-officedocument."
RESULT_HEADER = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
RESULT_ROWS = RESULT_HEADER + (
    '<row r="2"><c r="A2" t="inlineStr"><is><r><t>Pump </t></r>\n<r><t>P-101</t></r></is></c>'
    "<c r=\"B2\">\n<f>Inputs!B2*Inputs!C2</f><v>18.5</v></c></row>"
)


def office_parts(main, xml, content_types):
  overrides = "".join(f'<Override PartName="/{name}" ContentType="{CONTENT_TYPE}{mime}+xml"/>'
                      for name, mime in content_types.items())
  return {
      "[Content_Types].xml": (
          f'<Types xmlns="{PACKAGE_NS}/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          f'<Default Extension="xml" ContentType="application/xml"/>{overrides}</Types>'
      ),
      "_rels/.rels": (
          f'<Relationships xmlns="{PACKAGE_NS}/relationships">'
          f'<Relationship Id="rId1" Type="{OFFICE_REL}/officeDocument" Target="{main}"/>'
          "</Relationships>"
      ),
      main: xml,
  }


def archive(parts):
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as package:
    for name, xml in parts.items():
      package.writestr(name, xml)
  return buf.getvalue()


def worksheet(rows):
  return f'<worksheet xmlns="{SHEET_NS}"><sheetData>{rows}</sheetData></worksheet>'


def workbook_parts(rows=RESULT_ROWS, *, name=RESULTS_SHEET):
  main = "xl/workbook.xml"
  inputs = "xl/worksheets/inputs.xml"
  results = "xl/worksheets/results.xml"
  strings = "xl/sharedStrings.xml"
  rels = f"""<Relationships xmlns="{PACKAGE_NS}/relationships">
    <Relationship Id="rResults" Type="{OFFICE_REL}/worksheet" Target="/{results}"/>
    <Relationship Id="rInputs" Type="{OFFICE_REL}/worksheet" Target="worksheets/inputs.xml"/>
    <Relationship Id="rStrings" Type="{OFFICE_REL}/sharedStrings" Target="sharedStrings.xml"/>
  </Relationships>"""
  workbook = f"""<workbook xmlns="{SHEET_NS}" xmlns:r="{OFFICE_REL}"><sheets>
    <sheet name="Inputs" sheetId="3" r:id="rInputs"/>
    <sheet name="{escape(name)}" sheetId="9" r:id="rResults"/>
  </sheets></workbook>"""
  return office_parts(main, workbook, {
      main: "spreadsheetml.sheet.main",
      inputs: "spreadsheetml.worksheet",
      results: "spreadsheetml.worksheet",
      strings: "spreadsheetml.sharedStrings",
  }) | {
      "xl/_rels/workbook.xml.rels": rels,
      inputs: worksheet(
          '<row r="1"><c r="A1" t="inlineStr"><is><t>Design point</t></is></c>'
          '<c r="B1" t="inlineStr"><is><t>Flow (L/s)</t></is></c>'
          '<c r="C1" t="inlineStr"><is><t>Specific head (m per L/s)</t></is></c></row>'
          '<row r="2"><c r="B2"><v>5</v></c><c r="C2"><v>3.7</v></c></row>'
      ),
      results: worksheet(rows),
      strings: (f'<sst xmlns="{SHEET_NS}"><si><t>Equipment</t></si>'
                '<si><r><t>Total head </t></r><r><t>(m)</t></r></si>'
                '<si><t>TBD</t></si><si><t>N/A</t></si></sst>'),
  }


def memo(*paragraphs):
  main = "word/document.xml"
  body = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
  xml = f'<w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>'
  return archive(office_parts(main, xml, {main: "wordprocessingml.document.main"}))


def pdf_memo():
  stream = b"BT /F1 12 Tf 60 750 Td (P-101 design head: 18.5 m at 5 L/s) Tj ET\n"
  objects = [
      b"<< /Type /Catalog /Pages 2 0 R >>",
      b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
      b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
      b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
      b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
      b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream",
  ]
  pdf = io.BytesIO()
  pdf.write(b"%PDF-1.4\n")
  offsets = []
  for n, obj in enumerate(objects, 1):
    offsets.append(pdf.tell())
    pdf.write(b"%d 0 obj\n" % n + obj + b"\nendobj\n")
  xref = pdf.tell()
  pdf.write(b"xref\n0 6\n0000000000 65535 f \n")
  for offset in offsets:
    pdf.write(b"%010d 00000 n \n" % offset)
  pdf.write(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
  return pdf.getvalue()


HEADER = b"equipment,area,flow_l_s,head_m,notes\r\n"
SCHEDULE_DATA = HEADER + (b'P-101,"Plant room, north",5.0,18.5,"Duty pump\r\nInclude isolation valves"\r\n'
                          b"P-102,Plant room south,5.0,18.5,Standby pump\r\n")
RESULTS_DATA = json.dumps({
    "design": {"flow_l_s": 5, "head_m": 18.5, "equipment": ["P-101", "P-102"]},
    "checks": {"unserved_load_kw": 0, "requires_larger_pump": False},
}, indent=2).encode()
STALE_REASON = ("was last modified 60 min ago, before this task started: it looks like an"
                " untouched template or input; write the real result to it")
POPULATED = "xlsx, populated sheets: ['Inputs', 'Results & Checks']"


@pytest.fixture
def deliverables(monkeypatch):
  files = {
      CALC: archive(workbook_parts()),
      REPORT: memo("Pump sizing memo", "Duty point: 5 L/s at 18.5 m.",
                   "Select P-101, with P-102 as standby."),
      PDF: pdf_memo(),
      SCHEDULE: SCHEDULE_DATA,
      RESULTS: RESULTS_DATA,
  }
  session = FakeSession(workdir=ROOT, files=files)
  ages = {}

  async def stat(command, timeout_sec):
    words = shlex.split(command)
    assert words[:6] == ["date", "+%s;", "stat", "-c", "%Y|%F|%n", "--"]
    assert timeout_sec == 30
    now = 100_000
    lines = [str(now)] + [f"{now - ages.get(p, 15)}|regular file|{p}" for p in words[6:-2]]
    return {"exit_code": 0, "output": "\n".join(lines)}

  monkeypatch.setattr(session, "exec", stat)
  gate = harness.CompletionGate(session, harness.ConstraintRegister(), elapsed=lambda: 300)
  return session, gate, ages


def assert_gate(report, expected):
  assert report.passed is all(ok for _, ok, _, _ in expected)
  assert report.blocking_constraints == []
  assert [(o.path, o.ok, o.detail, o.size) for o in report.observations] == expected
  for observed, (_, ok, _, _) in zip(report.observations, expected, strict=True):
    assert observed.ok is ok
  assert report.text() == "\n".join(
      f"- {'OK  ' if ok else 'FAIL'} {path}: {reason}" for path, ok, reason, _ in expected)


async def test_pump_package_passes_in_extracted_order(deliverables):
  session, gate, _ = deliverables
  gate.deliverables = harness.extract_deliverables(
      "Read the design point from /work/inputs/duty.csv. "
      "Save `Pump sizing.xlsx`, 'Sizing memo.docx', and \"Sizing memo.pdf\". "
      "Export ./out/pump_schedule.csv and ./out/results.json.", ROOT)
  assert gate.deliverables == [harness.Deliverable(p) for p in session.files]
  assert_gate(await gate.check(), [
      (p, True, detail, len(session.files[p]))
      for p, detail in [
          (CALC, POPULATED), (REPORT, f"docx, {len(session.files[REPORT])} bytes"), (PDF, "pdf"),
          (SCHEDULE, f"csv, {len(SCHEDULE_DATA)} bytes"), (RESULTS, f"json, {len(RESULTS_DATA)} bytes"),
      ]
  ])


@pytest.mark.parametrize("variant,reason", [
    ("wrong-sheet", "sheet 'Results & Checks' is missing (sheets: ['Inputs', 'Result & Checks'])"),
    ("header-only", "sheet 'Results & Checks': only a header row, no data row"),
    ("blank-cells", "sheet 'Results & Checks' has no populated cell"),
    ("placeholder-cells", "sheet 'Results & Checks': every data cell is a placeholder"),
    ("unresolved-part", "sheet 'Results & Checks' has no populated cell"),
    ("external-part", "sheet 'Results & Checks' is missing (sheets: ['Inputs'])"),
    ("missing-relationships", "sheet 'Results & Checks' is missing (sheets: [])"),
    ("missing-sheet-id", "sheet 'Results & Checks' is missing (sheets: ['Inputs'])"),
    ("dangling-shared-string", "sheet 'Results & Checks': only a header row, no data row"),
    ("invalid-shared-string", "sheet 'Results & Checks': only a header row, no data row"),
    ("formula-error", "sheet 'Results & Checks': only a header row, no data row"),
    ("malformed-xml", "cannot parse as .xlsx: ParseError: no element found: line 1, column 11"),
    ("truncated-zip", "not a valid .xlsx (zip) file"),
])
async def test_required_results_sheet_has_usable_data(deliverables, variant, reason):
  session, gate, _ = deliverables
  rows = {
      "header-only": RESULT_HEADER,
      "blank-cells": '<row r="2"><c r="A2" s="0"/><c r="B2" t="inlineStr"><is><t> </t></is></c></row>',
      "placeholder-cells": RESULT_HEADER + '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" t="s"><v>3</v></c></row>',
      "dangling-shared-string": RESULT_HEADER + '<row r="2"><c r="A2" t="s"><v>4</v></c></row>',
      "invalid-shared-string": RESULT_HEADER + '<row r="2"><c r="A2" t="s"><v>-1</v></c></row>',
      "formula-error": RESULT_HEADER + '<row r="2"><c r="B2" t="e"><f>Inputs!B2/0</f><v>#DIV/0!</v></c></row>',
  }
  parts = workbook_parts(rows.get(variant, RESULT_ROWS),
                         name="Result & Checks" if variant == "wrong-sheet" else RESULTS_SHEET)
  results_part = "xl/worksheets/results.xml"
  rels_part = "xl/_rels/workbook.xml.rels"
  if variant == "unresolved-part":
    del parts[results_part]
  if variant == "external-part":
    parts[rels_part] = parts[rels_part].replace('Id="rResults"', 'Id="rResults" TargetMode="External"')
  if variant == "missing-relationships":
    del parts[rels_part]
  if variant == "missing-sheet-id":
    main = "xl/workbook.xml"
    parts[main] = parts[main].replace(' r:id="rResults"', "")
  if variant == "malformed-xml":
    parts[results_part] = "<worksheet>"
  data = archive(parts)
  if variant == "truncated-zip":
    data = data[:-22]  # remove the end of central directory, leaving the ZIP magic and parts
  session.files[CALC] = data
  gate.deliverables = [harness.Deliverable(CALC, sheet=RESULTS_SHEET)]
  assert_gate(await gate.check(), [(CALC, False, reason, len(data))])


@pytest.mark.parametrize("variant", ["alternate-xml", "uncached-formula", "boolean-result", "text-number",
                                     "text-number-lowercase", "sparse-row"])
async def test_calculation_workbook_accepts_normal_writer_variants(deliverables, variant):
  session, gate, _ = deliverables
  row = {
      "alternate-xml": RESULT_ROWS,
      "uncached-formula": '<row r="2"><c r="B2"><f>Inputs!B2*Inputs!C2</f><v></v></c></row>',
      "boolean-result": '<row r="2"><c r="B2" t="b"><v>0</v></c></row>',
      "text-number": '<row r="2"><c r="B2" t="inlineStr"><is><t>+1.85E+1</t></is></c></row>',
      "text-number-lowercase": '<row r="2"><c r="B2" t="inlineStr"><is><t>5e-3</t></is></c></row>',
      "sparse-row": ('<row r="2"><c r="A2" s="0"/><c r="B2" t="inlineStr"/>'
                     '<c r="C2" t="s"><v>9</v></c><c r="D2" t="e"><v>#N/A</v></c>'
                     '<c r="E2"><v>.005</v></c></row>'),
  }[variant]
  parts = workbook_parts(row)
  if variant == "alternate-xml":
    rels = "xl/_rels/workbook.xml.rels"
    parts[rels] = (parts[rels].replace("xmlns=", "xmlns:p=")
                   .replace("<Relationship", "<p:Relationship").replace("</Relationships", "</p:Relationships")
                   .replace('"', "'"))
    main = "xl/workbook.xml"
    parts[main] = parts[main].replace("xmlns:r=", "xmlns:links=").replace("r:id=", "links:id=").replace('"', "'")
    results = "xl/worksheets/results.xml"
    parts[results] = parts[results].replace('"', "'")
  session.files[CALC] = archive(parts)
  gate.deliverables = [harness.Deliverable(CALC, sheet=RESULTS_SHEET)]
  assert_gate(await gate.check(), [(CALC, True, POPULATED, len(session.files[CALC]))])


def test_xlsx_part_mapping_and_decoded_cell_values():
  data = archive(workbook_parts())
  with zipfile.ZipFile(io.BytesIO(data)) as package:
    assert harness._xlsx_sheets(package) == {
        "Inputs": "xl/worksheets/inputs.xml",
        "Results & Checks": "xl/worksheets/results.xml",
    }
    assert harness._xlsx_rows(package.read("xl/worksheets/results.xml"),
                              harness._shared_strings(package)) == [
        [("Equipment", False), ("Total head (m)", False)],
        [("Pump P-101", False), ("18.5", True)],
    ]


@pytest.mark.parametrize("path,variant,reason", [
    (REPORT, "placeholder", "contains an unfilled template marker '[INSERT head]'"),
    (REPORT, "empty-body", "docx has no text"),
    (REPORT, "truncated", "not a valid .docx (zip) file"),
    (PDF, "truncated", "pdf is cut short (no %%EOF trailer or no objects)"),
    (PDF, "header-only", "pdf is cut short (no %%EOF trailer or no objects)"),
    (SCHEDULE, "header-only", "CSV has a header but no data row"),
    (SCHEDULE, "multiline-header", "CSV has a header but no data row"),
    (SCHEDULE, "placeholder", "every CSV data cell is a placeholder"),
    (SCHEDULE, "unclosed-quote", "cannot parse as .csv: Error: unexpected end of data"),
    (RESULTS, "placeholder", "JSON holds only null, empty or placeholder values"),
    (RESULTS, "truncated", "cannot parse as .json: JSONDecodeError: Expecting value: line 1 column 23 (char 22)"),
])
async def test_incomplete_reports_and_data_have_exact_diagnostics(deliverables, path, variant, reason):
  session, gate, _ = deliverables
  variants = {
      (REPORT, "placeholder"): memo("Pump sizing memo", "For P-101, use [INSERT head] at 5 L/s."),
      (REPORT, "empty-body"): memo("", " "),
      (REPORT, "truncated"): session.files[REPORT][:-22],
      (PDF, "truncated"): session.files[PDF].rsplit(b"%%EOF", 1)[0],
      (PDF, "header-only"): b"%PDF-1.4\n",
      (SCHEDULE, "header-only"): HEADER,
      (SCHEDULE, "multiline-header"): b'equipment,"head\r\n(m)",notes\r\n',
      (SCHEDULE, "placeholder"): b"\r\n" + HEADER + b'"TBD","N/A",,"[placeholder]","-"\r\n',
      (SCHEDULE, "unclosed-quote"): HEADER + b'P-101,North,5.0,18.5,"Duty pump\r\n',
      (RESULTS, "placeholder"): b'{"design":{"flow_l_s":null,"head_m":"TBD"},"checks":[]}',
      (RESULTS, "truncated"): b'{"design": {"head_m": ',
  }
  session.files[path] = data = variants[path, variant]
  gate.deliverables = [harness.Deliverable(path)]
  assert_gate(await gate.check(), [(path, False, reason, len(data))])


async def test_memo_required_text_uses_visible_entities(deliverables):
  session, gate, _ = deliverables
  session.files[REPORT] = data = memo("Pump duty & selection", "At 5 L/s use P-101.")
  gate.deliverables = [harness.Deliverable(REPORT, must_contain=("duty & selection", "p-101"))]
  assert_gate(await gate.check(), [(REPORT, True, f"docx, {len(data)} bytes", len(data))])


@pytest.mark.parametrize("path", [CALC, REPORT, PDF, SCHEDULE, RESULTS])
async def test_stale_engineering_outputs_fail_even_when_content_is_good(deliverables, path):
  session, gate, ages = deliverables
  ages[path] = 3600
  gate.deliverables = [harness.Deliverable(path)]
  assert_gate(await gate.check(), [(path, False, STALE_REASON, len(session.files[path]))])


@pytest.mark.parametrize("instruction,expected", [
    ("Save to /work/pump and deliver /work/pump/ plus /work/pump/drawings/.",
     [harness.Deliverable(ROOT + "/drawings/", kind="folder")]),
    ("Export ./out/results.json, ../pump/out/results.json, and \"Sizing memo.pdf\"; "
     "do not write /work/inputs/duty.csv. Save `./out/curves.v2/` and ignore /eval/results.json.",
     [harness.Deliverable(RESULTS), harness.Deliverable(PDF),
      harness.Deliverable(ROOT + "/out/curves.v2/", kind="folder")]),
    ("See /work/inputs/duty.csv. The baseline is pump_reference.xlsx.", []),
    ("Export: /work/pump/out/results.json and \"Sizing memo.pdf\".",
     [harness.Deliverable(RESULTS), harness.Deliverable(PDF)]),
    ("Save the memo using /work/inputs/curve.csv and save it as "
     "\"Sizing memo.docx\".", [harness.Deliverable(REPORT)]),
    ("Do not write the calculated duties alongside the supplied plant design files maintained in "
     "/work/inputs/duty.csv; save updated values in ./out/results.json.", [harness.Deliverable(RESULTS)]),
    ("Do not write to: /work/inputs/duty.csv. Export: ./out/results.json.", [harness.Deliverable(RESULTS)]),
    ("Save a copy as `existing-pump-curve.csv` and ./out/results.json.",
     [harness.Deliverable(ROOT + "/existing-pump-curve.csv"), harness.Deliverable(RESULTS)]),
    ("The template /work/inputs/report.docx is supplied.", []),
    ("Save /work/pump/archive.XLSX and use the source /work/inputs/measurements.csv, "
     "then export ./out/results.json.",
     [harness.Deliverable(ROOT + "/archive.XLSX"), harness.Deliverable(RESULTS)]),
])
def test_pump_task_extracts_exact_deliverable_records(instruction, expected):
  assert harness.extract_deliverables(instruction, ROOT + "/") == expected
