"""Offline regressions for the model-facing PELE tool arguments."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import agent_core
import harness
from conftest import FakeSession

DEEP_JSON = '{"deliverables":' + "[" * 20_000 + "0" + "]" * 20_000 + "}"


@pytest.fixture
def state():
  return harness.Harness(FakeSession("Save the report to /app/initial.md."),
                         harness.budget_level("L0"))


@pytest.mark.parametrize("as_json", [False, True], ids=["object", "json"])
def test_declare_replaces_guess_and_preserves_unicode(state, as_json):
  path = "résultats/設計図 📐.xlsx"
  args = {"deliverables": [
      {"path": path, "sheet": "荷重", "must_contain": ["荷重", "kN"]},
      {"path": "./図面/"},
      {"path": "/tmp/result.md", "kind": "file"},
      {"kind": "action", "action": "Créer un dossier", "evidence": "ID-42"},
  ]}
  assert state.gate.deliverables[0].path == "/app/initial.md"
  assert state.declare(json.dumps(args) if as_json else args) == (
      f"declared:\n- file /app/{path} sheet=荷重\n- folder /app/図面/"
      "\n- file /tmp/result.md\n- action Créer un dossier")
  assert state.gate.deliverables == [
      harness.Deliverable(f"/app/{path}", sheet="荷重", must_contain=("荷重", "kN"), source="declared"),
      harness.Deliverable("/app/図面/", "folder", source="declared"),
      harness.Deliverable("/tmp/result.md", source="declared"),
      harness.Deliverable("", "action", action="Créer un dossier", evidence="ID-42", source="declared"),
  ]


@pytest.mark.parametrize("args", [
    None, [], 3, "", '{"deliverables":', "[]", "null", '{"deliverables":NaN}',
    DEEP_JSON,
], ids=["null-object", "list-object", "number-object", "empty-json", "invalid-json",
        "json-list", "json-null", "json-nan", "deep-json"])
async def test_bad_argument_envelopes_return_a_retry_instruction(state, args):
  expected = "error: the arguments are not a valid JSON object; resend the call with an object"
  before = state.gate.deliverables
  assert state.declare(args) == expected
  assert await state.handle_tool("pele_record_action", args) == expected
  assert state.gate.deliverables is before


@pytest.mark.parametrize("args,error", [
    ({}, "deliverables must be a non-empty list"),
    ({"deliverables": []}, "deliverables must be a non-empty list"),
    ({"deliverables": "report.md"}, "deliverables must be a non-empty list"),
    ({"deliverables": None}, "deliverables must be a non-empty list"),
    ({"deliverables": [{"path": "a.md"}], "extra": True}, "remove unknown argument 'extra'"),
])
def test_declare_rejects_bad_lists_and_top_level_fields(state, args, error):
  before = state.gate.deliverables
  assert state.declare(args) == f"error: {error}"
  assert state.gate.deliverables is before


@pytest.mark.parametrize("item,error", [
    ("b.md", "must be an object"),
    (None, "must be an object"),
    ({}, ".path must be a non-empty string"),
    ({"path": ["b.md"]}, ".path must be a non-empty string"),
    ({"path": None}, ".path must be a non-empty string"),
    ({"path": 123}, ".path must be a non-empty string"),
    ({"path": "b.md", "kind": "pdf"}, ".kind must be 'file', 'folder' or 'action' (or omit it)"),
    ({"path": "b.md", "kind": ["file"]}, ".kind must be 'file', 'folder' or 'action' (or omit it)"),
    ({"path": "b.md", "kind": None}, ".kind must be 'file', 'folder' or 'action' (or omit it)"),
    ({"path": "b.xlsx", "sheet": ["Summary"]}, ".sheet must be a string"),
    ({"path": "b.xlsx", "sheet": "\ud800"}, ".sheet must be valid UTF-8 text"),
    ({"path": "b.md", "must_contain": "load"}, ".must_contain must be a list of strings"),
    ({"path": "b.md", "must_contain": 4}, ".must_contain must be a list of strings"),
    ({"path": "b.md", "must_contain": ["load", None]}, ".must_contain must be a list of strings"),
    ({"path": "b.md", "must_contain": ["load", "\ud800"]}, ".must_contain[1] must be valid UTF-8 text"),
    ({"path": "b.md", "sheets": ["Summary"]}, ": remove unknown argument 'sheets'"),
    ({"kind": "action"}, ".action must be a non-empty string"),
    ({"kind": "action", "action": ["create record"]}, ".action must be a non-empty string"),
    ({"kind": "action", "action": "create record", "evidence": 123}, ".evidence must be a string"),
    ({"kind": "action", "action": "create record", "path": "output.md"}, ": remove unknown argument 'path'"),
])
def test_bad_deliverable_reports_the_field_without_partial_replacement(state, item, error):
  before = state.gate.deliverables
  result = state.declare({"deliverables": [{"path": "a.md"}, item]})
  assert result == f"error: deliverables[1]{' ' if error.startswith('must') else ''}{error}"
  assert state.gate.deliverables is before


@pytest.mark.parametrize("first,second", [
    ("a.md", "a.md"),
    ("résultats/図.md", "/app/./résultats//図.md"),
    ("results/", "/app/results"),
    ("/app/a.md", "//app/a.md"),
])
def test_duplicate_deliverable_paths_are_rejected_atomically(state, first, second):
  before = state.gate.deliverables
  assert state.declare({"deliverables": [{"path": first}, {"path": second}]}) == (
      "error: deliverables[1].path duplicates deliverables[0].path; declare each path once")
  assert state.gate.deliverables is before


@pytest.mark.parametrize("path,reason", [
    ("bad\x00name.md", "the path holds a NUL or control character"),
    ("\ud800.md", "the path is not valid text (unpaired surrogate)"),
    ("./", "the path is empty or the root"),
    ("設" * 86, "keep each path component within 255 UTF-8 bytes"),
    ("a/" * 2100 + "file.md", "keep the absolute path within 4095 UTF-8 bytes"),
    ("x" * 10000 + "\x00.txt", "the path holds a NUL or control character"),
], ids=["nul", "surrogate", "current-directory", "component-size", "path-size", "long-with-nul"])
def test_bad_paths_give_short_repair_guidance(state, path, reason):
  result = state.declare({"deliverables": [{"path": path}]})
  assert result == f"error: deliverables[0].path: {reason}; use a valid output path"
  assert state.gate.deliverables[0].path == "/app/initial.md"


def test_unicode_component_at_byte_limit_is_accepted(state):
  filename = "設" * 84 + ".md"
  assert len(filename.encode("utf-8")) == 255
  assert state.declare({"deliverables": [{"path": filename}]}) == f"declared:\n- file /app/{filename}"


@pytest.mark.parametrize("name,args,error", [
    ("pele_check", {"args": {}}, "name must be a non-empty string"),
    ("pele_check", {"name": ["sum"], "args": {}}, "name must be a non-empty string"),
    ("pele_check", {"name": "sum"}, "args must be an object"),
    ("pele_check", {"name": "sum", "args": None}, "args must be an object"),
    ("pele_check", {"name": "sum", "args": []}, "args must be an object"),
    ("pele_check", {"name": "sum", "args": '{"values":[1]}'}, "args must be an object"),
    ("pele_check", {"name": "sum", "args": {"values": "123"}}, "values must be a non-empty list"),
    ("pele_check", {"name": "sum", "args": {"values": [1, None]}}, "values[1] must be a finite number"),
    ("pele_check", {"name": "compare", "args": {"value": 2, "limit": 1, "comparater": ">="}},
     "remove unknown checker argument 'comparater'"),
    ("pele_check", {"name": "compare", "args": {"value": 2, "limit": 1, "comparator": []}},
     "comparator must be one of"),
    ("pele_check", {"name": "unit_convert", "args": {"value": 1, "to": "m"}}, "from must be a unit string"),
    ("pele_check", {"name": "beam_ss_udl", "args": {"w": 1, "span": 2, "e": 3}},
     "supply both e and i"),
    ("pele_check", {"name": "sum", "args": {"values": [2], "comparator": ">="}},
     "supply limit"),
    ("pele_constraint", {"id": 7}, "id must be a non-empty string"),
    ("pele_constraint", {"id": None}, "id must be a non-empty string"),
    ("pele_constraint", {"id": "drop", "quantity": ["voltage drop"], "limit": 3}, "quantity must be a string"),
    ("pele_constraint", {"id": "drop", "quantity": "voltage drop", "limit": "many", "comparator": "<="},
     "limit must be a finite number"),
    ("pele_constraint", {"id": "drop", "quantity": "voltage drop", "limit": 10**1000, "comparator": "<="},
     "limit must be a finite number"),
    ("pele_constraint", {"id": "drop", "quantity": "voltage drop", "comparator": "<="},
     "quantity and limit are required the first time"),
    ("pele_constraint", {"id": "drop", "quantity": "voltage drop", "limit": 3, "comparater": "<="},
     "remove unknown argument 'comparater'"),
    ("pele_gate_status", {"path": "a.md"}, "remove unknown argument 'path'"),
    ("pele_record_action", {"evidence": "ID-42"}, "action must be a non-empty string"),
    ("pele_record_action", {"action": "create record"}, "evidence must be a non-empty string"),
    ("pele_record_action", {"action": "create record", "evidence": None}, "evidence must be a non-empty string"),
    ("pele_record_action", {"action": "create record", "evidence": ["ID-42"]},
     "evidence must be a non-empty string"),
])
async def test_handle_tool_bad_fields_return_short_errors_without_mutation(state, name, args, error):
  before = state.gate.deliverables
  result = await state.handle_tool(name, args)
  assert result.startswith("error: ")
  assert error in result
  assert len(result) < 300
  assert state.gate.deliverables is before and len(before) == 1
  assert state.constraints.items == {}
  assert state.gate.history == []


@pytest.mark.parametrize("name,args,expected", [
    ("pele_check", {"name": "bad" * 3000, "args": {}}, "available:"),
    ("pele_check", {"name": "compare", "args": {"value": "x" * 10000, "limit": 1}},
     "value must be a finite number"),
    ("pele_check", {"name": "unit_convert", "args": {"value": 1, "from": "m", "to": "x" * 10000}},
     "to: unknown unit"),
    ("pele_record_action", {"action": "create record", "evidence": "x" * 20001},
     "evidence must be at most 20000 characters"),
    ("pele_constraint", {"id": "drop", "quantity": "voltage drop", "limit": 3, "comparator": "<=",
                         "hard": "x" * 10000}, "hard must be true or false"),
    ("pele_declare_deliverables", {"x" * 10000: 1}, "remove unknown argument"),
])
async def test_long_bad_values_do_not_bloat_tool_results(state, name, args, expected):
  result = await state.handle_tool(name, args)
  assert result.startswith("error: ")
  assert expected in result
  assert len(result) < 500


async def test_handle_tool_records_valid_calls_and_routes_base_tools(state, monkeypatch):
  monkeypatch.setattr(state, "gate_enabled", True)
  assert await state.handle_tool("bash", {}) is None
  assert await state.handle_tool("app__tool", {}) is None
  assert await state.handle_tool("pele_declare_deliverables", '{"deliverables":[{"kind":"action","action":"book"}]}') == (
      "declared:\n- action book")
  assert await state.handle_tool("pele_record_action", {"action": "book", "evidence": "ID-42"}) == "recorded"
  assert await state.handle_tool("pele_record_action", {"action": "send", "evidence": "ID-43"}) == (
      "recorded (new action deliverable)")
  state.gate.note_tool_output("Booked ID-42 and sent ID-43")
  quote = "Keep the design under the limit. " * 500
  constraint = {"id": "drop", "quantity": "voltage drop", "comparator": "<=", "limit": "3", "source_quote": quote}
  assert json.loads(await state.handle_tool("pele_constraint", json.dumps(constraint))) == (
      {"id": "drop", "registered": 1, "verdict": "unknown"})
  assert state.constraints.items["drop"].source_quote == quote
  assert json.loads(await state.handle_tool("pele_constraint", {"id": "drop", "value": "2.5"})) == (
      {"id": "drop", "registered": 1, "verdict": "met"})
  assert json.loads(await state.handle_tool("pele_check", {"name": "sum", "args": {"values": ["1", 2]}})) == (
      {"sum": 3.0, "count": 2})
  report = await state.handle_tool("pele_gate_status", {})
  assert report.startswith("PASS\n")
  assert "action 'book' confirmed" in report and "action 'send' confirmed" in report


@pytest.mark.parametrize("name,inputs,key,value", [
    ("compare", {"value": "3", "limit": 2, "comparator": ">=", "tolerance": None}, "ok", True),
    ("sum", {"values": [1, 2], "limit": 3, "comparator": "=="}, "ok", True),
    ("voltage_drop_1ph", {"current_a": 1, "length_m": 1000, "r_ohm_per_km": 2, "voltage_v": 240,
                          "x_ohm_per_km": 2, "power_factor": 1}, "drop_v", 4),
    ("voltage_drop_3ph", {"current_a": 1, "length_m": 1000, "r_ohm_per_km": 2, "voltage_v": 240,
                          "x_ohm_per_km": 2, "power_factor": 1}, "drop_v", 2 * 3**0.5),
    ("pump_affinity", {"speed_old": 2, "speed_new": 4, "flow": 3, "head": 4, "power": 5}, "power", 40),
    ("beam_ss_udl", {"w": 4, "span": 2, "e": 2, "i": 2}, "deflection_max", 5 / 24),
    ("present_worth", {"rate": 0.1, "cash_flows": [0, 110]}, "present_worth", 100),
    ("unit_convert", {"value": 200, "from": "cm", "to": "m"}, "value", 2),
])
async def test_checker_accepts_supported_fields(state, name, inputs, key, value):
  result = json.loads(await state.handle_tool("pele_check", {"name": name, "args": inputs}))
  if isinstance(value, bool):
    assert result[key] is value
  else:
    assert result[key] == pytest.approx(value)


@pytest.mark.parametrize("name", ["pele_declare", "unknown_tool", "pele_" + "x" * 10000, "x" * 10000])
async def test_unknown_tool_names_are_short_and_actionable(name):
  agent = harness.build_agent(FakeSession(), harness.budget_level("L0"))
  result = await agent.run_tool(name, {})
  assert result.startswith("error: ")
  assert "use" in result
  assert len(result) < 250


async def test_pele_prefix_does_not_intercept_a_registered_mcp_tool():
  agent = harness.build_agent(FakeSession(), harness.budget_level("L0"))
  server = SimpleNamespace(call=AsyncMock(return_value="MCP result"))
  agent.mcp["pele_app__lookup"] = (server, {"name": "lookup"})
  assert await agent.run_tool("pele_app__lookup", {"id": "R1"}) == "MCP result"
  server.call.assert_awaited_once_with("lookup", {"id": "R1"})


async def test_invalid_field_error_survives_agent_logging():
  agent = harness.build_agent(FakeSession(), harness.budget_level("L0"))
  args = {"name": "compare", "args": {"value": 10**5000, "limit": 1}}
  result = await agent.run_tool("pele_check", args)
  assert result == "error: ValueError: value must be a finite number"
  assert agent.session.logs == ["pele: rejected tool call: ValueError: value must be a finite number"]


async def test_agent_loop_repairs_invalid_json_and_accepts_object_arguments(monkeypatch):
  agent = harness.build_agent(FakeSession(), harness.budget_level("L0"))
  monkeypatch.setattr(agent.harness, "gate_enabled", False)

  def tool_reply(i, args, tail=None):
    reply = agent_core.Reply()
    reply.add_call(SimpleNamespace(index=0, id=f"c{i}", function=SimpleNamespace(
        name="pele_declare_deliverables", arguments=args)))
    if tail:
      reply.add_call(SimpleNamespace(index=0, id=None, function=SimpleNamespace(
          name="pele_declare_deliverables", arguments=tail)))
    return reply

  final = agent_core.Reply()
  final.text = "Done."
  replies = iter([
      tool_reply(1, '{"deliverables":'),
      tool_reply(2, DEEP_JSON[:-1], tail="}"),
      tool_reply(3, {"deliverables": [{"path": "設計.md"}]}),
      tool_reply(4, '{"deliverables":1e999}'),
      tool_reply(5, {"deliverables": float("nan")}),
      final,
  ])

  async def complete(**kwargs):
    return next(replies)

  monkeypatch.setattr(agent, "complete", complete)
  assert await agent.run() == "Done."
  assistant_calls = [m["tool_calls"][0]["function"]["arguments"] for m in agent.messages
                     if m.get("tool_calls")]
  assert [json.loads(args) for args in assistant_calls] == [{}, {}, {"deliverables": [{"path": "設計.md"}]}, {}, {}]
  results = {m["tool_call_id"]: m["content"].splitlines()[0] for m in agent.messages if m["role"] == "tool"}
  assert results == {
      "c1": "error: the arguments are not a valid JSON object; resend the call with an object",
      "c2": "error: the arguments are not a valid JSON object; resend the call with an object",
      "c3": "declared:",
      "c4": "error: the arguments are not a valid JSON object; resend the call with an object",
      "c5": "error: the arguments are not a valid JSON object; resend the call with an object",
  }
  assert agent.harness.gate.deliverables[0].path == "/app/設計.md"
