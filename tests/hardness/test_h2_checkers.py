"""Area 2: the eight engineering checkers under boundary and malformed inputs."""

import asyncio
import json
import math

import pytest
from hypothesis import example, given, strategies as st

import harness
from _hard import FsSession

pytestmark = pytest.mark.area2

# B-01, public lv-cable-sizing artifact (second-hand inputs, recomputed by
# /workspace/pele-evidence/tools/lv_b01_check.py): 193 ft, 13.4 A VD load,
# 20 A design current, R 0.764 ohm/kft, X 0.0477 ohm/kft, pf 0.98, 208 V,
# upstream 2.748 %, limit 5 % cumulative.
B01 = dict(length=193.0, i_vd=13.4, i_design=20.0, r=0.764, x=0.0477, pf=0.98, v=208.0,
           upstream=2.748, limit=5.0)


def run(name, **a):
  out = harness.run_checker(name, a)
  return out if out.startswith("error") else json.loads(out)


def strict_json(text):
  def bad(c):
    raise ValueError(f"non-finite JSON constant {c}")
  return json.loads(text, parse_constant=bad)


# ------------------------------------------------------------ B-01 known values

def b01_drop(current):
  """Single-phase two-way drop with pf and reactance, ft/kft units (same ratio as m/km)."""
  sin = math.sqrt(1 - B01["pf"] ** 2)
  return 2 * (B01["length"] / 1000) * current * (B01["r"] * B01["pf"] + B01["x"] * sin)


def test_b01_reference_formula_reproduces_public_values():
  assert round(b01_drop(B01["i_vd"]), 4) == 3.9218
  assert round(100 * b01_drop(B01["i_vd"]) / B01["v"], 3) == 1.885
  assert round(100 * b01_drop(B01["i_design"]) / B01["v"] + B01["upstream"], 3) == 5.562


def test_b01_cumulative_compare_via_checkers():
  branch = 100 * b01_drop(B01["i_vd"]) / B01["v"]
  total = run("sum", values=[branch, B01["upstream"]], limit=B01["limit"], comparator="<=")
  assert round(total["sum"], 3) == 4.634 or round(total["sum"], 3) == 4.633
  assert total["ok"] is True and round(total["margin"], 3) in (0.366, 0.367)
  at20 = run("sum", values=[100 * b01_drop(20.0) / B01["v"], B01["upstream"]], limit=5.0)
  assert round(at20["sum"], 3) == 5.562 and at20["ok"] is False


def test_b01_drop_with_1ph_checker():
  r = run("voltage_drop_1ph", current_a=13.4, length_m=193.0, r_ohm_per_km=0.764,
          x_ohm_per_km=0.0477, power_factor=0.98, voltage_v=208.0)
  assert round(r["drop_v"], 4) == 3.9218


# -------------------------------------------------------------- exact limits

@pytest.mark.parametrize("value,limit,op,ok", [
    (5.000, 5.0, "<=", True), (5.0 + 1e-9, 5.0, "<=", False), (5.0 - 1e-9, 5.0, "<", True),
    (5.0, 5.0, "<", False), (5.0, 5.0, ">=", True), (5.0, 5.0, ">", False),
    (5.0, 5.0, "==", True), (0.1 + 0.2, 0.3, "==", False), (0.0, 0.0, "<=", True),
    (-0.0, 0.0, ">=", True), (-1e-300, 0.0, "<", True),
])
def test_compare_boundaries(value, limit, op, ok):
  assert run("compare", value=value, limit=limit, comparator=op)["ok"] is ok


def test_compare_tolerance_window():
  assert run("compare", value=0.1 + 0.2, limit=0.3, comparator="==", tolerance=1e-12)["ok"]
  assert run("compare", value=5.0 + 1e-9, limit=5.0, comparator="<=", tolerance=1e-9)["ok"]


@pytest.mark.parametrize("args", [
    {"value": 1}, {"limit": 1}, {}, {"value": "abc", "limit": 1}, {"value": None, "limit": 1},
    {"value": float("nan"), "limit": 1}, {"value": 1, "limit": float("inf")},
    {"value": 1, "limit": 2, "comparator": "=<"}, {"value": [1], "limit": 2},
])
def test_compare_rejects_malformed(args):
  assert str(harness.run_checker("compare", args)).startswith("error")


# --------------------------------------------------------------- formulas

def test_voltage_drop_zero_and_division():
  assert run("voltage_drop_1ph", current_a=0, length_m=50, r_ohm_per_km=1, voltage_v=230)["drop_v"] == 0
  assert run("voltage_drop_1ph", current_a=1, length_m=50, r_ohm_per_km=1, voltage_v=0).startswith("error")
  assert run("voltage_drop_3ph", current_a=1, length_m=1, r_ohm_per_km=1, voltage_v=400,
             power_factor=0).startswith("error")
  assert run("voltage_drop_3ph", current_a=1, length_m=1, r_ohm_per_km=1, voltage_v=400,
             power_factor=1.0000001).startswith("error")


def test_voltage_drop_3ph_pf1_equals_sqrt3_ilr():
  r = run("voltage_drop_3ph", current_a=100, length_m=100, r_ohm_per_km=0.2, x_ohm_per_km=5, voltage_v=400)
  assert math.isclose(r["drop_v"], math.sqrt(3) * 100 * 0.1 * 0.2)


@given(i=st.floats(0.01, 1e4), l=st.floats(0.1, 1e4), r=st.floats(1e-3, 50), k=st.floats(0.1, 10))
def test_voltage_drop_linear_in_current(i, l, r, k):
  a = run("voltage_drop_1ph", current_a=i, length_m=l, r_ohm_per_km=r, voltage_v=230)
  b = run("voltage_drop_1ph", current_a=k * i, length_m=l, r_ohm_per_km=r, voltage_v=230)
  assert math.isclose(b["drop_v"], k * a["drop_v"], rel_tol=1e-9)


@given(n1=st.floats(1, 1e4), n2=st.floats(1, 1e4), q=st.floats(0, 1e3), h=st.floats(0, 1e3), p=st.floats(0, 1e3))
def test_affinity_laws(n1, n2, q, h, p):
  r = run("pump_affinity", speed_old=n1, speed_new=n2, flow=q, head=h, power=p)
  k = n2 / n1
  assert math.isclose(r["flow"], q * k, rel_tol=1e-9, abs_tol=1e-12)
  assert math.isclose(r["head"], h * k * k, rel_tol=1e-9, abs_tol=1e-12)
  assert math.isclose(r["power"], p * k ** 3, rel_tol=1e-9, abs_tol=1e-12)


def test_affinity_zero_speed_is_error():
  assert run("pump_affinity", speed_old=0, speed_new=1450, head=1).startswith("error")


def test_beam_known_values_and_zero_stiffness():
  r = run("beam_ss_udl", w=12.0, span=8.0, e=200e9, i=8e-5)
  assert math.isclose(r["m_max"], 96.0) and math.isclose(r["v_max"], 48.0)
  assert math.isclose(r["deflection_max"], 5 * 12 * 8 ** 4 / (384 * 200e9 * 8e-5))
  assert run("beam_ss_udl", w=1, span=1, e=0, i=1).startswith("error")
  assert "deflection_max" not in run("beam_ss_udl", w=1, span=1)


def test_present_worth_cases():
  assert math.isclose(run("present_worth", rate=0, cash_flows=[1, 2, 3])["present_worth"], 6)
  assert run("present_worth", rate=0.05, cash_flows=[]).startswith("error")
  assert run("present_worth", rate=-1, cash_flows=[1, 1]).startswith("error")
  assert math.isclose(run("present_worth", rate=0.08, cash_flows=[-1000] + [300] * 5)["present_worth"],
                      -1000 + sum(300 / 1.08 ** t for t in range(1, 6)))


def test_sum_overflow_is_error():
  assert run("sum", values=[1e308, 1e308]).startswith("error")


@pytest.mark.parametrize("src,dst,value,expected", [
    ("in", "mm", 1, 25.4), ("ft", "m", 1, 0.3048), ("psi", "kpa", 1, 6.894757293168361),
    ("bar", "psi", 1, 14.503773773020923), ("hp", "kw", 1, 0.7456998715822702),
    ("lbf", "n", 1, 4.4482216152605), ("gal_us", "l", 1, 3.785411784),
    ("c", "f", -40, -40), ("f", "k", 32, 273.15), ("k", "c", 0, -273.15), ("C", "F", 100, 212),
])
def test_unit_known_values(src, dst, value, expected):
  assert math.isclose(run("unit_convert", value=value, **{"from": src, "to": dst})["value"], expected,
                      rel_tol=1e-12, abs_tol=1e-9)


@pytest.mark.parametrize("src,dst", [("m", "kw"), ("psi", "n"), ("c", "m"), ("furlong", "m"), ("", "")])
def test_unit_mismatch_is_error(src, dst):
  assert run("unit_convert", value=1, **{"from": src, "to": dst}).startswith("error")


@given(v=st.floats(-1e9, 1e9), pair=st.sampled_from(
    [("m", "ft"), ("kpa", "psi"), ("kw", "hp"), ("kg", "lb"), ("l", "gal_us"), ("c", "f"), ("k", "f")]))
def test_unit_round_trip(v, pair):
  a, b = pair
  if a in ("c", "k"):
    v = abs(v)  # below absolute zero is an error now (F-16)
  there = run("unit_convert", value=v, **{"from": a, "to": b})["value"]
  back = run("unit_convert", value=there, **{"from": b, "to": a})["value"]
  assert math.isclose(back, v, rel_tol=1e-9, abs_tol=1e-6)


@pytest.mark.parametrize("name", sorted(harness.CHECKERS))
def test_every_checker_rejects_empty_args(name):
  assert harness.run_checker(name, {}).startswith("error")


def test_sum_empty_values_is_error():
  assert harness.run_checker("sum", {"limit": 5}).startswith("error")


def test_unknown_checker():
  assert harness.run_checker("ampacity", {}).startswith("error: no checker")


NUMS = st.one_of(st.floats(allow_nan=True, allow_infinity=True), st.integers(-10**6, 10**6),
                 st.text(max_size=5), st.none(), st.lists(st.floats(), max_size=3))


@given(name=st.sampled_from(sorted(harness.CHECKERS)),
       args=st.dictionaries(st.sampled_from(
           ["value", "limit", "comparator", "tolerance", "current_a", "length_m", "r_ohm_per_km",
            "x_ohm_per_km", "voltage_v", "power_factor", "speed_old", "speed_new", "flow", "head",
            "power", "w", "span", "e", "i", "rate", "cash_flows", "values", "from", "to"]), NUMS, max_size=8))
def test_dict_args_never_raise(name, args):
  assert isinstance(harness.run_checker(name, args), str)


# ------------------------------------------------------ findings (strict xfail)

# ------------------------------------------------ fixed findings (were strict xfail)

@pytest.mark.parametrize("bad", [[1, 2], "text", 3, 1.5, True, [], ()])
@pytest.mark.parametrize("name", sorted(harness.CHECKERS))
def test_non_dict_args_return_error(name, bad):  # F-13
  assert harness.run_checker(name, bad).startswith("error: args must be an object")


def test_none_args_is_empty_object():  # F-13
  assert harness.run_checker("sum", None) == harness.run_checker("sum", {})


def test_unhashable_checker_name_is_error():  # F-13
  assert harness.run_checker(["sum"], {}).startswith("error: no checker")


@pytest.mark.parametrize("args", [[1, 2], "x", None, 7])
def test_pele_check_bad_args_does_not_crash_agent(tmp_path, args):  # F-13
  agent = harness.build_agent(FsSession(tmp_path, "x"), harness.budget_level("L0"))
  out = asyncio.run(agent.run_tool("pele_check", {"name": "sum", "args": args}))
  assert out.startswith("error") or out.startswith("{")


def test_run_tool_survives_any_tool_exception(tmp_path):  # F-13
  agent = harness.build_agent(FsSession(tmp_path, "x"), harness.budget_level("L0"))

  async def boom(name, args):
    raise AttributeError("boom")
  agent.harness.handle_tool = boom
  out = asyncio.run(agent.run_tool("pele_check", {"name": "sum", "args": {}}))
  assert out.startswith("error: AttributeError")


@pytest.mark.parametrize("name,args", [
    ("voltage_drop_3ph", dict(current_a=1, length_m=1, r_ohm_per_km=1, voltage_v=400, x_ohm_per_km="inf",
                              power_factor=0.9)),
    ("present_worth", dict(rate=0.1, cash_flows=["nan"])),
    ("sum", dict(values=[float("inf")])),
    ("beam_ss_udl", dict(w=1e300, span=1e10)),
])
def test_non_finite_outputs_are_errors(name, args):
  out = harness.run_checker(name, args)
  assert out.startswith("error") or strict_json(out) is not None


def test_compare_nan_tolerance_is_error():
  assert harness.run_checker("compare", {"value": 1, "limit": 2, "tolerance": "nan"}).startswith("error")


def test_milliwatt_not_megawatt():  # F-15
  assert math.isclose(run("unit_convert", value=1, **{"from": "mW", "to": "W"})["value"], 1e-3)
  assert math.isclose(run("unit_convert", value=1, **{"from": "MW", "to": "W"})["value"], 1e6)
  assert math.isclose(run("unit_convert", value=1, **{"from": "MW", "to": "mW"})["value"], 1e9)


@pytest.mark.parametrize("src,dst,expected", [
    ("mW", "W", 1e-3), ("MW", "kW", 1e3), ("kW", "W", 1e3), ("W", "mW", 1e3),
    ("mV", "V", 1e-3), ("kV", "V", 1e3), ("mA", "A", 1e-3), ("kA", "A", 1e3),
    ("Mohm", "ohm", 1e6), ("mohm", "ohm", 1e-3), ("M\u03a9", "\u03a9", 1e6),
    ("m\u03a9", "\u03a9", 1e-3), ("MPa", "kPa", 1e3), ("kPa", "Pa", 1e3), ("L", "m3", 1e-3),
    ("kw", "W", 1e3), ("kpa", "Pa", 1e3), ("w", "mW", 1e3),  # explicit aliases
])
def test_case_sensitive_units(src, dst, expected):  # F-15
  assert math.isclose(run("unit_convert", value=1, **{"from": src, "to": dst})["value"], expected)


@pytest.mark.parametrize("unit", ["mw", "mpa", "mv", "ma"])
def test_ambiguous_lowercase_units_are_errors(unit):  # F-15
  r = run("unit_convert", value=1, **{"from": unit, "to": "W"})
  assert r.startswith("error") and "ambiguous" in r


@pytest.mark.parametrize("unit", ["KW", "Kw", "MPA", "MOhm", "wattz", "", "  ", None, 5, ["W"]])
def test_unknown_units_are_clear_errors(unit):  # F-15
  r = run("unit_convert", value=1, **{"from": unit, "to": "W"})
  assert r.startswith("error") and "unit" in r


def test_temperature_to_non_temperature_is_error():  # F-15
  assert run("unit_convert", value=1, **{"from": "c", "to": "W"}).startswith("error")
  assert run("unit_convert", value=1, **{"from": "W", "to": "K"}).startswith("error")


@pytest.mark.parametrize("name,args", [
    ("voltage_drop_1ph", dict(current_a=-10, length_m=50, r_ohm_per_km=1, voltage_v=230)),
    ("voltage_drop_1ph", dict(current_a=10, length_m=-50, r_ohm_per_km=1, voltage_v=230)),
    ("unit_convert", {"value": -500, "from": "c", "to": "k"}),
    ("pump_affinity", dict(speed_old=-1450, speed_new=1450, head=10)),
    ("voltage_drop_1ph", dict(current_a=True, length_m=50, r_ohm_per_km=1, voltage_v=230)),
])
def test_impossible_inputs_rejected(name, args):
  assert harness.run_checker(name, args).startswith("error")


@pytest.mark.parametrize("name,args", [
    ("present_worth", dict(rate=0.1, cash_flows="123")), ("sum", dict(values="12")),
])
def test_string_sequences_rejected(name, args):
  assert harness.run_checker(name, args).startswith("error")


def test_constraint_hard_string_false():
  reg = harness.ConstraintRegister()
  c = reg.upsert({"id": "a", "quantity": "q", "comparator": "<=", "limit": 1, "hard": "false"})
  assert c.hard is False


def test_run_tool_does_not_swallow_cancel(tmp_path):  # F-13 guard
  import taskbridge  # pylint: disable=import-outside-toplevel
  agent = harness.build_agent(FsSession(tmp_path, "x"), harness.budget_level("L0"))

  async def cancelled(name, args):
    raise taskbridge.Cancelled()
  agent.harness.handle_tool = cancelled
  with pytest.raises(taskbridge.Cancelled):
    asyncio.run(agent.run_tool("pele_check", {"name": "sum", "args": {}}))


# ------------------------------------------------ guard tests for the Dec 5 fixes
def test_1ph_defaults_keep_the_plain_formula():  # F-07
  r = run("voltage_drop_1ph", current_a=10, length_m=100, r_ohm_per_km=2.0, voltage_v=230)
  assert r["drop_v"] == 2 * 10 * 0.1 * 2.0


def test_1ph_b01_percent_and_unity_pf():  # F-07
  r = run("voltage_drop_1ph", current_a=13.4, length_m=193.0, r_ohm_per_km=0.764,
          x_ohm_per_km=0.0477, power_factor=0.98, voltage_v=208.0)
  assert round(r["drop_pct"], 4) == round(100 * 3.9218 / 208.0, 4)
  # pf 1: reactance drops out, so X does not matter
  a = run("voltage_drop_1ph", current_a=5, length_m=50, r_ohm_per_km=1, x_ohm_per_km=9, power_factor=1.0, voltage_v=100)
  b = run("voltage_drop_1ph", current_a=5, length_m=50, r_ohm_per_km=1, voltage_v=100)
  assert a["drop_v"] == b["drop_v"]


@pytest.mark.parametrize("pf", [0, -0.5, 1.5, "nan", True])
def test_1ph_bad_power_factor(pf):  # F-07
  out = harness.run_checker("voltage_drop_1ph", dict(current_a=1, length_m=1, r_ohm_per_km=1,
                                                     voltage_v=100, power_factor=pf))
  assert out.startswith("error")


@pytest.mark.parametrize("name,args", [
    ("compare", dict(value="inf", limit=1)), ("compare", dict(value=1, limit="-inf")),
    ("compare", dict(value=1, limit=2, tolerance="inf")), ("compare", dict(value=1, limit=2, tolerance=-1)),
    ("voltage_drop_1ph", dict(current_a=1, length_m=1, r_ohm_per_km=1, voltage_v=100, x_ohm_per_km="nan")),
    ("voltage_drop_3ph", dict(current_a=1, length_m=1, r_ohm_per_km=1, voltage_v=100, power_factor="inf")),
    ("pump_affinity", dict(speed_old=1, speed_new=1, flow="nan")),
    ("beam_ss_udl", dict(w=1, span=1, e="inf", i=1)),
    ("present_worth", dict(rate="inf", cash_flows=[1])), ("present_worth", dict(rate=-1, cash_flows=[1])),
    ("present_worth", dict(rate=0.1, cash_flows=[1, "inf"])), ("sum", dict(values=[1, "nan"])),
    ("unit_convert", dict(value="inf", **{"from": "m", "to": "ft"})),
])
def test_non_finite_and_out_of_domain_everywhere(name, args):  # F-14, F-16
  assert harness.run_checker(name, args).startswith("error")


@given(name=st.sampled_from(sorted(harness.CHECKERS)),
       args=st.dictionaries(st.sampled_from(
           ["value", "limit", "tolerance", "current_a", "length_m", "r_ohm_per_km", "x_ohm_per_km",
            "voltage_v", "power_factor", "speed_old", "speed_new", "flow", "head", "power", "w", "span",
            "e", "i", "rate", "cash_flows", "values", "from", "to"]),
           st.one_of(st.floats(allow_nan=True, allow_infinity=True), st.lists(st.floats(), max_size=3)),
           max_size=10))
def test_checker_output_is_always_strict_json_or_error(name, args):  # F-14
  out = harness.run_checker(name, args)
  assert out.startswith("error") or strict_json(out) is not None


def test_checker_result_overflow_is_a_clear_error():  # F-14
  out = harness.run_checker("beam_ss_udl", dict(w=1e300, span=1e10))
  assert out.startswith("error") and "not a finite number" in out


def test_booleans_are_not_numbers_in_any_checker_input():  # F-16
  assert harness.run_checker("compare", dict(value=True, limit=1)).startswith("error")
  assert harness.run_checker("sum", dict(values=[True, 1])).startswith("error")


def test_below_absolute_zero_is_error_but_zero_kelvin_is_fine():  # F-16
  assert harness.run_checker("unit_convert", {"value": -300, "from": "c", "to": "k"}).startswith("error")
  assert run("unit_convert", value=-273.15, **{"from": "c", "to": "k"})["value"] == pytest.approx(0, abs=1e-9)


@pytest.mark.parametrize("values", [[], (), "", {}, None, 5])
def test_sum_needs_a_non_empty_list(values):  # F-18, F-19
  assert harness.run_checker("sum", {"values": values, "limit": 5}).startswith("error")


def test_sum_still_works_with_numeric_strings_and_tuples():  # guard
  assert run("sum", values=("1", 2, 3.5))["sum"] == 6.5


@pytest.mark.parametrize("hard,expected", [(True, True), (False, False), ("true", True), ("False", False),
                                           (" TRUE ", True)])
def test_constraint_hard_parsing(hard, expected):  # F-17
  reg = harness.ConstraintRegister()
  c = reg.upsert({"id": "a", "quantity": "q", "comparator": "<=", "limit": 1, "hard": hard})
  assert c.hard is expected


@pytest.mark.parametrize("hard", ["yes", "0", 1, 0, [], "maybe"])
def test_constraint_hard_garbage_is_an_error(hard):  # F-17
  reg = harness.ConstraintRegister()
  with pytest.raises(ValueError):
    reg.upsert({"id": "a", "quantity": "q", "comparator": "<=", "limit": 1, "hard": hard})
  assert reg.items == {}


def test_constraint_numbers_reject_bool_and_non_finite():  # F-14/F-16 on the register
  reg = harness.ConstraintRegister()
  for bad in (True, "nan", "inf"):
    with pytest.raises(ValueError):
      reg.upsert({"id": "a", "quantity": "q", "comparator": "<=", "limit": bad})
