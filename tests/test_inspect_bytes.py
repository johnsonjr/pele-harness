"""Boundary tests for the verdicts and diagnostics returned by inspect_bytes."""

import io
import zipfile

import pytest

from harness import Deliverable, inspect_bytes


def assert_inspection(path, data, ok, detail, *, size=None, truncated=False):
  observed = inspect_bytes(Deliverable(path), data, size=size, truncated=truncated)
  assert observed.ok is ok
  assert observed.detail == detail
  assert observed.path == path
  assert observed.size == (len(data) if size is None else size)


@pytest.mark.parametrize("data,size,ok,detail", [
    (b"", None, False, "file is empty"),
    (b"x", None, True, "text, 1 bytes"),
    (b"x", 0, False, "file is empty"),
    (b"", 1, False, "file is empty"),
    (b" \t\n", 3, False, "file is empty"),
])
def test_empty_file_and_reported_size(data, size, ok, detail):
  assert_inspection("/report", data, ok, detail, size=size)


@pytest.mark.parametrize("ext,magic", [
    ("xlsx", b"PK\x03\x04"), ("xlsm", b"PK\x03\x04"), ("docx", b"PK\x03\x04"),
    ("pptx", b"PK\x03\x04"), ("zip", b"PK\x03\x04"), ("pdf", b"%PDF-"),
    ("png", b"\x89PNG\r\n\x1a\n"), ("jpg", b"\xff\xd8"), ("jpeg", b"\xff\xd8"),
])
def test_truncated_header_must_start_with_complete_magic(ext, magic):
  path = f"/artifact.{ext.upper()}"
  size = 10_000_001
  header_error = f"not a valid .{ext} file (bad header)"
  size_detail = "10000001 bytes (too large to inspect fully)"
  for head in (magic[:-1], magic[:-1] + b"x", b"x" + magic):
    assert_inspection(path, head, False, header_error, size=size, truncated=True)
  for head in (magic, magic + b"\x00"):
    assert_inspection(path, head, True, size_detail, size=size, truncated=True)


@pytest.mark.parametrize("ext", ["md", "txt", "csv", "json", "py", "tex", "html"])
@pytest.mark.parametrize("offset,ok", [(4094, False), (4095, False), (4096, True)])
def test_truncated_text_nul_scan_boundary(ext, offset, ok):
  data = b"x" * offset + b"\x00"
  detail = "10000001 bytes (too large to inspect fully)" if ok else "contains NUL bytes (not text)"
  assert_inspection(f"/report.{ext}", data, ok, detail, size=10_000_001, truncated=True)


def test_full_text_checks_for_nul_past_the_truncated_scan_window():
  data = b"x" * 4096 + b"\x00"
  assert_inspection("/report.txt", data, False, "contains NUL bytes (not text)")


@pytest.mark.parametrize("ext,header,error", [
    ("png", b"\x89PNG\r\n\x1a\n", "not a PNG file"),
    ("jpg", b"\xff\xd8", "not a JPEG file"),
    ("jpeg", b"\xff\xd8", "not a JPEG file"),
])
def test_full_image_header_length_and_position(ext, header, error):
  for data in (header[:-1], header[:-1] + b"x", b"x" + header):
    assert_inspection(f"/image.{ext}", data, False, error)
  for data in (header, header + b"\x00"):
    assert_inspection(f"/image.{ext}", data, True, f"{ext}, {len(data)} bytes")


@pytest.mark.parametrize("ext", ["stl", "dat"])
def test_binary_file_types_accept_nul_and_non_utf8(ext):
  assert_inspection(f"/artifact.{ext}", b"\xff\x00", True, f"{ext}, 2 bytes")


@pytest.mark.parametrize("trailer_distance,ok", [(1023, True), (1024, True), (1025, False)])
def test_pdf_trailer_must_fit_entirely_in_last_1024_bytes(trailer_distance, ok):
  trailer = b"%%EOF"
  data = b"%PDF-1.7\n1 0 obj\nendobj\n" + trailer + b" " * (trailer_distance - len(trailer))
  detail = "pdf" if ok else "pdf is cut short (no %%EOF trailer or no objects)"
  assert_inspection("/report.pdf", data, ok, detail)


@pytest.mark.parametrize("header_end,ok", [(199, True), (200, True), (201, False)])
def test_ifc_header_must_fit_entirely_in_first_200_characters(header_end, ok):
  header = "ISO-10303-21"
  # Multibyte padding distinguishes decoded characters from bytes.
  data = ("é" * (header_end - len(header)) + header + ";\nHEADER;").encode()
  detail = f"ifc, {len(data)} bytes" if ok else "IFC lacks the ISO-10303-21 header"
  assert_inspection("/model.ifc", data, ok, detail)


@pytest.mark.parametrize("data,ok,detail", [
    (b",;\n", False, "CSV has a header but no data row"),
    (b"load,unit\n\n,,,\n;;;\n", False, "CSV has a header but no data row"),
    (b"load,unit\n0,kN\n", True, "csv, 15 bytes"),
    (b"load,unit\n0,kN\n1,kN\n", True, "csv, 20 bytes"),
    (b"label\nX\n", True, "csv, 8 bytes"),
    (b'load,unit\n"TODO","N/A"\n', False, "every CSV data cell is a placeholder"),
    (b'load,unit\n"TODO","1,000"\n', True, "csv, 25 bytes"),
])
def test_csv_row_count_and_parsed_data_cells(data, ok, detail):
  assert_inspection("/schedule.csv", data, ok, detail)


@pytest.mark.parametrize("data,detail", [
    (b"null", "JSON is empty"),
    (b'""', "JSON is empty"),
    (b"[]", "JSON is empty"),
    (b'{"result": ["tBd", {"other": null}, []]}', "JSON holds only null, empty or placeholder values"),
])
def test_empty_and_placeholder_notebooks(data, detail):
  assert_inspection("/calc.ipynb", data, False, detail)


def test_valid_notebook_and_dxf_are_inspected():
  assert_inspection("/calc.ipynb", b'{"cells":[0]}', True, "ipynb, 13 bytes")
  assert_inspection("/drawing.dxf", b"0\nSECTION\n2\nENTITIES\n", True, "dxf, 21 bytes")


@pytest.mark.parametrize("data", [
    b"\t**tOdO**\n", b"TBA", b"TBC", b"NA", b"N/A", b"None", b"Null", b"Nil", b"Undefined",
    b"?", b"????", "…".encode(), b"Fill in", b"Fill me in", b"To be determined", b"To be done",
    b"To be completed", b"To be filled in", b"To be decided", b"Coming soon",
    b"Lorem ipsum\ncontinues.", b"INSERT\nvalue", b"Your result here", b"Replace me", b"Replace this",
])
def test_standalone_placeholder_spellings(data):
  assert_inspection("/report.txt", data, False, "content is only placeholder text or empty")


@pytest.mark.parametrize("data,ok", [
    (b"xx", True), (b"xXx", False), (b"xXxx", False), (b"xxxy", True),
    (b"inserted", True), (b"insert " + b"x" * 38, False), (b"insert " + b"x" * 39, False),
    (b"insert " + b"x" * 40, True),
    (b"your " + b"x" * 29 + b" here", False), (b"your " + b"x" * 30 + b" here", False),
    (b"your " + b"x" * 31 + b" here", True),
    (b"replace this " + b"x" * 28, False), (b"replace this " + b"x" * 29, False),
    (b"replace this " + b"x" * 30, True),
])
def test_placeholder_regex_length_boundaries(data, ok):
  detail = f"txt, {len(data)} bytes" if ok else "content is only placeholder text or empty"
  assert_inspection("/report.txt", data, ok, detail)


@pytest.mark.parametrize("marker", [
    "{{source}}", "{{}}", "[INSERT value]", "[PlaceHolder]", "[TODO value]", "[TBD value]",
    "[FILL value]", "<placeholder>", "<INSERT value>",
    "[TODO " + "x" * 32 + "]", "[TODO " + "x" * 33 + "]", "[TODO " + "x" * 34 + "]",
])
def test_template_markers_inside_prose(marker):
  data = f"The measured drop was {marker} volts.".encode()
  shown = marker if len(marker) <= 40 else "[TODO " + "x" * 34
  assert_inspection("/report.md", data, False, f"contains an unfilled template marker {shown!r}")


@pytest.mark.parametrize("line,ok", [
    (b"No heading here", True), (b"# Heading", False), (b"## Heading", False),
    (b"     text", True), (b"  # Heading", False), (b"   # Heading", False),
    (b"    # Heading", True), (b"##### Heading", False), (b"###### Heading", False),
    (b"####### Heading", True), (b"#Heading", True),
])
def test_markdown_heading_boundaries(line, ok):
  data = b"# Schedule\n" + line + b"\n"
  detail = f"md, {len(data)} bytes" if ok else "only headings, no body text"
  assert_inspection("/report.md", data, ok, detail)


@pytest.mark.parametrize("ext,ok", [("tex", False), ("html", False), ("", False), ("log", True)])
def test_prose_extensions_scan_inside_real_body(ext, ok):
  data = b"Results: LOREM\tIPSUM continues."
  path = f"/report.{ext}" if ext else "/report"
  detail = "log, 31 bytes" if ok else "contains lorem ipsum filler"
  assert_inspection(path, data, ok, detail)


def archive(parts):
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as package:
    for name, content in parts.items():
      package.writestr(name, content)
  return buf.getvalue()


@pytest.mark.parametrize("ext", ["xlsx", "xlsm", "docx", "pptx", "zip"])
def test_full_archive_requires_a_readable_zip(ext):
  assert_inspection(f"/artifact.{ext}", b"PK\x03\x04", False, f"not a valid .{ext} (zip) file")


@pytest.mark.parametrize("ext,detail", [
    ("xlsx", "xlsx has no xl/workbook.xml"),
    ("xlsm", "xlsx has no xl/workbook.xml"),
    ("docx", "docx has no word/document.xml"),
    ("pptx", "pptx has no slides"),
])
def test_archive_requires_the_expected_format_parts(ext, detail):
  data = archive({"notes.txt": "some content", "ppt/slides/slide1.xml.rels": ""})
  assert_inspection(f"/artifact.{ext}", data, False, detail)


def test_docx_requires_visible_text():
  data = archive({"word/document.xml": "<document> <p>  </p> </document>"})
  assert_inspection("/report.docx", data, False, "docx has no text")


def test_docx_still_checks_for_template_markers_after_replacing_invalid_utf8():
  data = archive({"word/document.xml": b"<w:t>Load \xff kN: &lt;placeholder&gt;</w:t>"})
  assert_inspection("/report.docx", data, False, "contains an unfilled template marker '<placeholder>'")


def test_zip_entry_count_and_pptx_slide_count():
  data = archive({
      "ppt/slides/slide1.xml": "<slide/>",
      "ppt/slides/slide23.xml": "<slide/>",
      "ppt/slides/_rels/slide1.xml.rels": "",
      "notes/ppt/slides/slide3.xml": "<slide/>",
      "ppt/slides/slide4Xxml": "",
  })
  assert_inspection("/archive.zip", data, True, "zip, 5 entries")
  assert_inspection("/brief.pptx", data, True, "pptx, 2 slides")


@pytest.mark.parametrize("message_length", [199, 200, 201])
def test_parse_error_message_stops_after_200_characters(message_length):
  basename = "x" * (message_length - len("invalid syntax (.py, line 1)")) + ".py"
  error = f"invalid syntax ({basename}, line 1)"
  expected = error if message_length <= 200 else f"invalid syntax ({basename}, line 1"
  assert_inspection(f"/{basename}", b"def (:", False, f"cannot parse as .py: SyntaxError: {expected}")
